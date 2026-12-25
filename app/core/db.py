"""SQLite 저장소.

- 거래 목록 화면: 칸 하나를 고치면 그 칸만 바로 저장한다(update_* 함수).
- 주문 영수증 화면: 화면의 작업본(OrderDraft)을 [저장]할 때 한 번에 저장한다(save_draft).
모든 쓰기는 트랜잭션 안에서 처리하고, 실패하면 롤백되어 DB는 이전 상태 그대로 남는다.
쓰기가 일어날 때마다 해당 주문의 version이 1 올라가며 변경 기록(change_logs)이 남는다.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

from . import pricing as P
from .draft import BUYBACK_FORBIDDEN, ITEM_FIELDS, ITEM_TEXT_FIELDS, OrderDraft, item_field_changes
from .stones import STONE_FIELDS, DraftStone, apply_item_stone_value, stones_summary, stones_total

SCHEMA_VERSION = "4"
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
VIEWS_PATH = Path(__file__).with_name("views.sql")

CUSTOMER_FIELDS = {"customer_name", "phone", "memo"}
ORDER_FIELDS = {"customer_id", "order_date", "completion_date", "gold_price_per_don", "paid_amount", "paid_before_full",
                "order_note",
                "adjustment"}
# 제품 칸을 저장하는 순서: 구분·순도 종류가 먼저 바뀌어야 그 기본값 위에 직접 고친 순도·해리가 덮인다
# (보석 요약·보석 값은 보석 세부 목록을 저장할 때 자동으로 맞춘다)
ITEM_SAVE_ORDER = ["item_type", "purity_code", "purity_e4", "deduction", "don_adjust", "product_name", "gold_weight_mg",
                   "color", "size", "labor_price", "other_price", "note"]
# paid_before_full은 paid_amount 다음에 저장(입금 금액을 저장하면 기록이 지워지므로)
ORDER_SAVE_FIELDS = ["order_date", "completion_date", "gold_price_per_don", "paid_amount", "paid_before_full",
                     "order_note", "adjustment"]


class ConcurrencyError(Exception):
    """저장하려는 주문이 그사이 다른 화면에서 바뀌었을 때."""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _check_date(s, label: str, required: bool) -> str | None:
    if s in (None, ""):
        if required:
            raise ValueError(f"{label}을(를) 입력하세요.")
        return None
    try:
        return date.fromisoformat(str(s)).isoformat()
    except ValueError:
        raise ValueError(f"{label} 형식이 올바르지 않습니다(YYYY-MM-DD): {s}") from None


def _int(v, label: str, minimum: int | None = 0) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{label} 값이 정수가 아닙니다: {v!r}")
    if minimum is not None and v < minimum:
        raise ValueError(f"{label}은(는) {minimum} 이상이어야 합니다.")
    return v


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None)  # 트랜잭션은 직접 관리
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = FULL")
        self._depth = 0
        self.migrated_backup: Path | None = None     # 업그레이드했다면 업그레이드 전 백업 파일
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.conn.execute("INSERT OR IGNORE INTO schema_meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        stored = int(self.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
        if stored > int(SCHEMA_VERSION):
            self.conn.close()
            raise RuntimeError("이 데이터는 더 새로운 버전의 프로그램으로 만들어졌습니다. 최신 프로그램을 사용하세요.")
        if stored < int(SCHEMA_VERSION):
            self._migrate(stored)
        self.conn.executescript(VIEWS_PATH.read_text(encoding="utf-8"))

    def _columns(self, table: str) -> set[str]:
        return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def _migrate(self, stored: int) -> None:
        """예전 버전 DB를 지금 구조로 올린다. 먼저 data 폴더에 업그레이드 전 백업을 만들고,
        모든 변경은 한 트랜잭션으로 처리한다(실패하면 원래대로)."""
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bk = self.path.with_name(f"jewelry_before_v{SCHEMA_VERSION}_{stamp}.db")
        self.backup_to(bk)
        self.migrated_backup = bk
        with self._tx() as c:
            if stored < 2:      # v2: 1돈당 조정
                if "don_adjust" not in self._columns("order_items"):
                    c.execute("ALTER TABLE order_items ADD COLUMN don_adjust INTEGER NOT NULL DEFAULT 0")
                if "don_adjust" not in self._columns("purity_presets"):
                    c.execute("ALTER TABLE purity_presets ADD COLUMN don_adjust INTEGER NOT NULL DEFAULT 0")
            if stored < 3:      # v3: 완불 전 입금 금액
                if "paid_before_full" not in self._columns("orders"):
                    c.execute("ALTER TABLE orders ADD COLUMN paid_before_full INTEGER "
                              "CHECK (paid_before_full IS NULL OR paid_before_full >= 0)")
            if stored < 4:      # v4: 보석 세부 목록 — 기존 보석·보석 비고·보석 값을 보석 한 줄로 옮긴다
                rows = c.execute("SELECT item_id, gemstone, gemstone_note, stone_price FROM order_items "
                                 "WHERE item_type='SALE' AND (gemstone<>'' OR gemstone_note<>'' OR stone_price<>0)"
                                 ).fetchall()
                for r in rows:
                    if c.execute("SELECT 1 FROM item_stones WHERE item_id=?", (r["item_id"],)).fetchone():
                        continue
                    name = " ".join(x for x in (r["gemstone"], r["gemstone_note"]) if x) or "보석"
                    c.execute("INSERT INTO item_stones(item_id, line_no, stone_name, total) VALUES (?,1,?,?)",
                              (r["item_id"], name, r["stone_price"]))
                    self._sync_stone_cache(c, r["item_id"])
                c.execute("UPDATE order_items SET gemstone_note='' WHERE gemstone_note<>''")
            c.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))

    def close(self) -> None:
        self.conn.close()

    # ---------- 트랜잭션 / 기록 ----------
    def _tx(self):
        """트랜잭션. 중첩되면 바깥 트랜잭션에 합류하고, 어디서든 실패하면 전체 롤백."""
        db = self

        class _T:
            def __enter__(self):
                if db._depth == 0:
                    db.conn.execute("BEGIN IMMEDIATE")
                db._depth += 1
                return db.conn

            def __exit__(self, et, ev, tb):
                db._depth -= 1
                if db._depth == 0:
                    db.conn.execute("ROLLBACK" if et else "COMMIT")
                return False
        return _T()

    def _log(self, c, entity, eid, action, prev, new):
        c.execute("INSERT INTO change_logs(entity_type, entity_id, action, previous_value, new_value)"
                  " VALUES (?,?,?,?,?)", (entity, eid, action,
                                          json.dumps(prev, ensure_ascii=False) if prev is not None else None,
                                          json.dumps(new, ensure_ascii=False) if new is not None else None))

    def _touch_order(self, c, order_id: int) -> None:
        c.execute("UPDATE orders SET version = version + 1, updated_at=? WHERE order_id=?", (_now(), order_id))

    # ---------- 순도 기본값 ----------
    def purity_presets(self) -> dict[tuple[str, str], tuple[int, int, int]]:
        """{(구분, 순도종류): (순도e4, 제품당 해리, 1돈당 조정)}"""
        rows = self.conn.execute("SELECT * FROM purity_presets").fetchall()
        return {(r["item_type"], r["purity_code"]): (r["purity_e4"], r["deduction"], r["don_adjust"]) for r in rows}

    def _remember_preset(self, c, item_type: str, code: str, e4: int, deduction: int) -> None:
        prev = c.execute("SELECT purity_e4, deduction FROM purity_presets WHERE item_type=? AND purity_code=?",
                         (item_type, code)).fetchone()
        if prev is not None and (prev["purity_e4"], prev["deduction"]) == (e4, deduction):
            return
        c.execute("INSERT INTO purity_presets(item_type, purity_code, purity_e4, deduction, updated_at) "
                  "VALUES (?,?,?,?,?) ON CONFLICT(item_type, purity_code) DO UPDATE SET "
                  "purity_e4=excluded.purity_e4, deduction=excluded.deduction, updated_at=excluded.updated_at",
                  (item_type, code, e4, deduction, _now()))
        key = {"item_type": item_type, "purity_code": code}
        self._log(c, "preset", 0, "update",
                  {**key, "purity_e4": prev["purity_e4"], "deduction": prev["deduction"]} if prev else None,
                  {**key, "purity_e4": e4, "deduction": deduction})

    def set_preset(self, item_type: str, code: str, purity_e4: int, deduction: int,
                   don_adjust: int | None = None) -> None:
        """순도 기본값 직접 설정(설정 화면용). 1돈당 조정 기본값은 여기서만 바뀐다."""
        presets = self.purity_presets()
        if (item_type, code) not in presets:
            raise ValueError("순도 종류가 올바르지 않습니다.")
        _int(purity_e4, "순도", 1)
        if purity_e4 > 15000:
            raise ValueError("순도는 1.5 이하여야 합니다.")
        _int(deduction, "해리")
        with self._tx() as c:
            self._remember_preset(c, item_type, code, purity_e4, deduction)
            prev_adj = presets[(item_type, code)][2]
            if don_adjust is not None and _int(don_adjust, "1돈당 조정", None) != prev_adj:
                c.execute("UPDATE purity_presets SET don_adjust=?, updated_at=? WHERE item_type=? AND purity_code=?",
                          (don_adjust, _now(), item_type, code))
                key = {"item_type": item_type, "purity_code": code}
                self._log(c, "preset", 0, "update", {**key, "don_adjust": prev_adj}, {**key, "don_adjust": don_adjust})

    def latest_gold_price(self, on_date: str) -> int:
        """그 날짜에 마지막으로 입력한 금 시세(없으면 0). 같은 날 새 주문의 시세 기본값으로 쓴다."""
        r = self.conn.execute("SELECT gold_price_per_don FROM orders WHERE order_date=? AND gold_price_per_don>0 "
                              "ORDER BY updated_at DESC, order_id DESC LIMIT 1", (on_date,)).fetchone()
        return r[0] if r else 0

    def is_item_empty(self, item_id: int) -> bool:
        r = self.conn.execute("SELECT * FROM order_items WHERE item_id=?", (item_id,)).fetchone()
        if r is None:
            return False
        return not any(r[k] for k in ("product_name", "color", "size", "gemstone", "gemstone_note", "note",
                                      "gold_weight_mg", "stone_price", "labor_price", "other_price"))

    # ---------- 고객 ----------
    def create_customer(self, name: str, phone: str = "", memo: str = "") -> int:
        name = (name or "").strip()
        if not name:
            raise ValueError("고객명을 입력하세요.")
        with self._tx() as c:
            cid = c.execute("INSERT INTO customers(customer_name, phone, memo) VALUES (?,?,?)",
                            (name, (phone or "").strip(), memo or "")).lastrowid
            self._log(c, "customer", cid, "insert", None, {"customer_name": name, "phone": phone, "memo": memo})
        return cid

    def update_customer(self, customer_id: int, field: str, value) -> None:
        if field not in CUSTOMER_FIELDS:
            raise ValueError(f"고객 항목이 아닙니다: {field}")
        value = (value or "").strip() if field != "memo" else (value or "")
        if field == "customer_name" and not value:
            raise ValueError("고객명은 비워 둘 수 없습니다.")
        with self._tx() as c:
            prev = c.execute(f"SELECT {field} FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
            if prev is None:
                raise ValueError("고객을 찾을 수 없습니다.")
            if prev[0] == value:
                return
            c.execute(f"UPDATE customers SET {field}=?, updated_at=? WHERE customer_id=?", (value, _now(), customer_id))
            self._log(c, "customer", customer_id, "update", {field: prev[0]}, {field: value})
            for (oid,) in c.execute("SELECT order_id FROM orders WHERE customer_id=?", (customer_id,)).fetchall():
                self._touch_order(c, oid)

    def get_customer(self, customer_id: int) -> dict:
        r = self.conn.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        if r is None:
            raise ValueError("고객을 찾을 수 없습니다.")
        return dict(r)

    def search_customers(self, text: str, limit: int = 20) -> list[dict]:
        """이름 또는 연락처(일부, 하이픈 무시)로 고객 찾기. 최근 주문 고객 먼저."""
        t = (text or "").strip()
        digits = t.replace("-", "")
        rows = self.conn.execute(
            "SELECT c.*, MAX(o.order_date) AS last_order_date, COUNT(o.order_id) AS order_count "
            "FROM customers c LEFT JOIN orders o USING(customer_id) "
            "WHERE c.customer_name LIKE ? OR (? <> '' AND replace(c.phone,'-','') LIKE ?) "
            "GROUP BY c.customer_id ORDER BY last_order_date IS NULL, last_order_date DESC, c.customer_name LIMIT ?",
            (f"%{t}%", digits, f"%{digits}%", limit)).fetchall()
        return [dict(r) for r in rows]

    # ---------- 주문 ----------
    def create_order(self, customer_id: int, order_date: str | None = None, gold_price_per_don: int = 0) -> int:
        od = _check_date(order_date or date.today().isoformat(), "주문일", True)
        _int(gold_price_per_don, "금 시세")
        with self._tx() as c:
            if c.execute("SELECT 1 FROM customers WHERE customer_id=?", (customer_id,)).fetchone() is None:
                raise ValueError("고객을 찾을 수 없습니다.")
            prefix = od.replace("-", "")
            last = c.execute("SELECT MAX(CAST(substr(order_no, 10) AS INTEGER)) FROM orders WHERE order_no LIKE ?",
                             (prefix + "-%",)).fetchone()[0] or 0
            order_no = f"{prefix}-{last + 1:03d}"
            oid = c.execute("INSERT INTO orders(order_no, customer_id, order_date, gold_price_per_don) VALUES (?,?,?,?)",
                            (order_no, customer_id, od, gold_price_per_don)).lastrowid
            self._log(c, "order", oid, "insert", None,
                      {"order_no": order_no, "customer_id": customer_id, "order_date": od,
                       "gold_price_per_don": gold_price_per_don})
        return oid

    def update_order(self, order_id: int, field: str, value) -> None:
        if field not in ORDER_FIELDS:
            raise ValueError(f"주문 항목이 아닙니다: {field}")
        if field == "order_date":
            value = _check_date(value, "주문일", True)
        elif field == "completion_date":
            value = _check_date(value, "완성일", False)
        elif field == "gold_price_per_don":
            value = _int(value, "금 시세")
        elif field == "paid_amount":
            value = _int(value, "입금 금액")
        elif field == "paid_before_full":
            value = None if value is None else _int(value, "완불 전 입금 금액")
        elif field == "customer_id":
            value = _int(value, "고객", 1)
        elif field == "adjustment":
            value = _int(value, "주문서 최종 기타 값", None)
        else:
            value = value or ""
        with self._tx() as c:
            prev = c.execute(f"SELECT {field} FROM orders WHERE order_id=?", (order_id,)).fetchone()
            if prev is None:
                raise ValueError("주문을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            if prev[0] == value:
                return
            c.execute(f"UPDATE orders SET {field}=? WHERE order_id=?", (value, order_id))
            self._touch_order(c, order_id)
            self._log(c, "order", order_id, "update", {field: prev[0]}, {field: value})
            if field == "paid_amount":
                # 입금 금액을 직접 바꾸면 그 값이 우선 → 완불 전 입금 기록은 지운다
                pbf = c.execute("SELECT paid_before_full FROM orders WHERE order_id=?", (order_id,)).fetchone()[0]
                if pbf is not None:
                    c.execute("UPDATE orders SET paid_before_full=NULL WHERE order_id=?", (order_id,))
                    self._log(c, "order", order_id, "update", {"paid_before_full": pbf}, {"paid_before_full": None})

    def set_full_paid(self, order_id: int, on: bool) -> int:
        """[완불] 체크(on=True: 입금 = 합계금액, 전 입금 기록) / 해제(on=False: 기록한 입금으로 복원).
        새 입금 금액을 돌려준다."""
        with self._tx() as c:
            r = c.execute("SELECT o.paid_amount, o.paid_before_full, t.total FROM orders o "
                          "JOIN v_order_totals t ON t.order_id = o.order_id WHERE o.order_id=?", (order_id,)).fetchone()
            if r is None:
                raise ValueError("주문을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            paid, before = P.full_paid_change(r["paid_amount"], r["paid_before_full"], r["total"], on)
            self.update_order(order_id, "paid_amount", paid)
            self.update_order(order_id, "paid_before_full", before)
            return paid

    def delete_order(self, order_id: int) -> None:
        with self._tx() as c:
            prev = c.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
            if prev is None:
                raise ValueError("주문을 찾을 수 없습니다.")
            items = [dict(r) for r in c.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY line_no",
                                                (order_id,))]
            c.execute("DELETE FROM orders WHERE order_id=?", (order_id,))
            self._log(c, "order", order_id, "delete", {**dict(prev), "items": items}, None)

    # ---------- 제품 행 ----------
    def add_item(self, order_id: int, item_type: str = P.SALE, purity_code: str = "14K") -> int:
        if item_type not in P.PURITY_CHOICES:
            raise ValueError("구분이 올바르지 않습니다.")
        if purity_code not in P.PURITY_CHOICES[item_type]:
            raise ValueError("이 구분에서 쓸 수 없는 순도 종류입니다.")
        e4, ded, adj = self.purity_presets()[(item_type, purity_code)]
        with self._tx() as c:
            if c.execute("SELECT 1 FROM orders WHERE order_id=?", (order_id,)).fetchone() is None:
                raise ValueError("주문을 찾을 수 없습니다.")
            line = (c.execute("SELECT MAX(line_no) FROM order_items WHERE order_id=?", (order_id,)).fetchone()[0]
                    or 0) + 1
            iid = c.execute("INSERT INTO order_items(order_id, line_no, item_type, purity_code, purity_e4, deduction, "
                            "don_adjust) VALUES (?,?,?,?,?,?,?)",
                            (order_id, line, item_type, purity_code, e4, ded, adj)).lastrowid
            self._touch_order(c, order_id)
            self._log(c, "item", iid, "insert", None,
                      {"order_id": order_id, "item_type": item_type, "purity_code": purity_code,
                       "purity_e4": e4, "deduction": ded, "don_adjust": adj})
        return iid

    # ---------- 보석 세부 목록 ----------
    def list_stones(self, item_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM item_stones WHERE item_id=? ORDER BY line_no", (item_id,))]

    def _sync_stone_cache(self, c, item_id: int) -> None:
        """제품의 보석 값(합산 합계)과 보석 요약을 보석 목록에 맞춘다."""
        rows = c.execute("SELECT * FROM item_stones WHERE item_id=? ORDER BY line_no", (item_id,)).fetchall()
        stones = [DraftStone(r["stone_id"], r["stone_name"], r["unit_price"], r["quantity"], r["total"]) for r in rows]
        c.execute("UPDATE order_items SET stone_price=?, gemstone=? WHERE item_id=?",
                  (stones_total(stones), stones_summary(stones), item_id))

    def set_item_stones(self, item_id: int, stones: list) -> None:
        """제품의 보석 목록 전체를 바꾼다(DraftStone 목록). 보석 값·보석 요약도 함께 맞춘다."""
        with self._tx() as c:
            row = c.execute("SELECT order_id, item_type FROM order_items WHERE item_id=?", (item_id,)).fetchone()
            if row is None:
                raise ValueError("제품 행을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            if row["item_type"] != P.SALE and stones:
                raise ValueError("매입에는 보석을 넣을 수 없습니다.")
            before = [{k: r[k] for k in STONE_FIELDS} for r in self.list_stones(item_id)]
            after = [s.as_dict() for s in stones]
            if before == after:
                return
            c.execute("DELETE FROM item_stones WHERE item_id=?", (item_id,))
            for n, s in enumerate(stones, start=1):
                c.execute("INSERT INTO item_stones(item_id, line_no, stone_name, unit_price, quantity, total) "
                          "VALUES (?,?,?,?,?,?)", (item_id, n, s.stone_name, s.unit_price, s.quantity, s.total))
            self._sync_stone_cache(c, item_id)
            self._touch_order(c, row["order_id"])
            self._log(c, "item", item_id, "update", {"stones": before}, {"stones": after})

    def update_item(self, item_id: int, field: str, value) -> dict:
        """제품 행의 항목 하나를 저장. 함께 바뀐 항목(예: 순도 종류 → 순도·해리)을 dict로 돌려준다."""
        if field not in ITEM_FIELDS:
            raise ValueError(f"제품 항목이 아닙니다: {field}")
        if field == "gemstone":
            raise ValueError("보석은 보석 세부 목록에서 입력하세요.")
        if field == "stone_price":           # 보석 값 직접 수정 → 합산 수정과 같은 규칙
            with self._tx():
                row = self.conn.execute("SELECT item_type, stone_price FROM order_items WHERE item_id=?",
                                        (item_id,)).fetchone()
                if row is None:
                    raise ValueError("제품 행을 찾을 수 없습니다(삭제되었을 수 있습니다).")
                if row["item_type"] != P.SALE and value:
                    raise ValueError("매입에는 보석 값을 입력할 수 없습니다.")
                stones = [DraftStone(s["stone_id"], s["stone_name"], s["unit_price"], s["quantity"], s["total"])
                          for s in self.list_stones(item_id)]
                self.set_item_stones(item_id, apply_item_stone_value(stones, value))
                new = self.conn.execute("SELECT stone_price FROM order_items WHERE item_id=?", (item_id,)).fetchone()[0]
                return {"stone_price": new} if new != row["stone_price"] else {}
        with self._tx() as c:
            row = c.execute("SELECT * FROM order_items WHERE item_id=?", (item_id,)).fetchone()
            if row is None:
                raise ValueError("제품 행을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            cur = dict(row)
            changes = item_field_changes(cur, field, value, self.purity_presets())
            if not changes:
                return {}
            sets = ", ".join(f"{k}=?" for k in changes)
            c.execute(f"UPDATE order_items SET {sets}, updated_at=? WHERE item_id=?",
                      (*changes.values(), _now(), item_id))
            self._touch_order(c, cur["order_id"])
            self._log(c, "item", item_id, "update", {k: cur[k] for k in changes}, changes)
            if changes.get("item_type") == P.BUYBACK:      # 매입으로 바꾸면 보석 목록도 비운다
                self.set_item_stones(item_id, [])
            # 사용자가 순도나 해리를 직접 고쳤으면 다음 기본값으로 기억
            if field in ("purity_e4", "deduction"):
                new = {**cur, **changes}
                self._remember_preset(c, new["item_type"], new["purity_code"], new["purity_e4"], new["deduction"])
            return changes

    # ---------- 영수증 작업본 저장 ----------
    def save_draft(self, d: OrderDraft, force: bool = False) -> int:
        """영수증 작업본을 한 트랜잭션으로 저장하고 order_id를 돌려준다.
        - 불러온 뒤 바꾼 칸만 저장한다(그사이 거래 목록에서 고친 다른 칸은 그대로 남는다).
        - 그사이 다른 화면에서 이 주문이 바뀌었으면 force=False일 때 ConcurrencyError.
        - 내용이 하나도 없는 새 제품은 저장하지 않는다.
        - 실패하면 아무것도 저장되지 않는다."""
        name = (d.customer_name or "").strip()
        if not name:
            raise ValueError("고객명을 입력하세요.")
        _check_date(d.order_date, "주문일", True)
        _check_date(d.completion_date, "완성일", False)
        orig = d.original or OrderDraft()
        with self._tx():
            # 고객
            if d.customer_id is None:
                cid = self.create_customer(name, d.phone, d.memo)
            else:
                cid = d.customer_id
                base = orig if orig.customer_id == cid else None
                for f, v in (("customer_name", name), ("phone", d.phone), ("memo", d.memo)):
                    if base is None or getattr(base, f) != v:
                        self.update_customer(cid, f, v)
            # 주문
            if d.order_id is None:
                oid = self.create_order(cid, d.order_date, d.gold_price_per_don)
                for f in ORDER_SAVE_FIELDS:
                    self.update_order(oid, f, getattr(d, f))
            else:
                oid = d.order_id
                ver = self.order_version(oid)
                if ver is None:
                    raise ValueError("이 주문은 다른 화면에서 삭제되었습니다.")
                if not force and d.version is not None and ver != d.version:
                    raise ConcurrencyError("이 주문이 그사이 다른 화면(거래 목록)에서 바뀌었습니다.")
                if cid != orig.customer_id:
                    self.update_order(oid, "customer_id", cid)
                for f in ORDER_SAVE_FIELDS:
                    if getattr(d, f) != getattr(orig, f):
                        self.update_order(oid, f, getattr(d, f))
            # 제품
            orig_items = {i.item_id: i for i in orig.items if i.item_id is not None}
            keep = {i.item_id for i in d.items if i.item_id is not None}
            for iid in orig_items.keys() - keep:
                if self.conn.execute("SELECT 1 FROM order_items WHERE item_id=?", (iid,)).fetchone():
                    self.delete_item(iid)
            saved_ids = []
            new_ids = {}
            for it in d.items:
                if it.item_id is None:
                    if it.is_empty():
                        continue
                    iid = self.add_item(oid, it.item_type, it.purity_code)
                    new_ids[id(it)] = iid
                    for f in ITEM_SAVE_ORDER:
                        self.update_item(iid, f, getattr(it, f))
                    if it.stones:
                        self.set_item_stones(iid, it.stones)
                else:
                    iid = it.item_id
                    o = orig_items.get(iid)
                    for f in ITEM_SAVE_ORDER:
                        if o is None or getattr(o, f) != getattr(it, f):
                            self.update_item(iid, f, getattr(it, f))
                    if o is None or o.as_dict()["stones"] != it.as_dict()["stones"]:
                        self.set_item_stones(iid, it.stones)
                saved_ids.append(iid)
            all_ids = [r[0] for r in self.conn.execute(
                "SELECT item_id FROM order_items WHERE order_id=? ORDER BY line_no", (oid,))]
            # 화면 순서대로, 화면에 없는(다른 화면에서 추가된) 제품은 뒤에
            order_ids = saved_ids + [i for i in all_ids if i not in saved_ids]
            with self._tx() as c:
                self._renumber(c, oid, order_ids)
                self._touch_order(c, oid)
        # 저장 성공 → 작업본을 저장된 상태로
        for it in d.items:
            if id(it) in new_ids:
                it.item_id = new_ids[id(it)]
        d.items = [i for i in d.items if i.item_id is not None]
        for it in d.items:                       # 저장된 보석 번호로 맞춘다
            it.stones = [DraftStone(s["stone_id"], s["stone_name"], s["unit_price"], s["quantity"], s["total"])
                         for s in self.list_stones(it.item_id)]
            it.sync_stones()
        d.order_id, d.customer_id = oid, cid
        o = self.load_order(oid)["order"]
        d.order_no, d.version = o["order_no"], o["version"]
        d.mark_saved()
        return oid

    def set_item_final(self, item_id: int, target_value: int) -> dict:
        """제품 값(최종 값)을 직접 고친다. 계산 결과가 target이 되도록 기타 값을 자동으로 맞춘다.
        예: 계산된 제품 값 200,000 → 190,000 입력 → 기타 값에 −10,000이 더해진다."""
        _int(target_value, "제품 값", None)
        with self._tx():
            r = self.conn.execute("SELECT product_value, other_price FROM v_item_calc WHERE item_id=?",
                                  (item_id,)).fetchone()
            if r is None:
                raise ValueError("제품 행을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            return self.update_item(item_id, "other_price",
                                    P.other_for_target(target_value, r["product_value"], r["other_price"]))

    def set_order_total(self, order_id: int, target_total: int) -> int:
        """합계금액(주문서 최종 값)을 직접 고친다. 결과가 target이 되도록 주문서 최종 기타 값을 맞추고 그 값을 돌려준다."""
        _int(target_total, "합계금액", None)
        with self._tx():
            r = self.conn.execute("SELECT subtotal FROM v_order_totals WHERE order_id=?", (order_id,)).fetchone()
            if r is None:
                raise ValueError("주문을 찾을 수 없습니다(삭제되었을 수 있습니다).")
            adj = P.adjustment_for_target(target_total, r["subtotal"])
            self.update_order(order_id, "adjustment", adj)
            return adj

    def delete_item(self, item_id: int) -> None:
        with self._tx() as c:
            row = c.execute("SELECT * FROM order_items WHERE item_id=?", (item_id,)).fetchone()
            if row is None:
                raise ValueError("제품 행을 찾을 수 없습니다.")
            stones = self.list_stones(item_id)
            c.execute("DELETE FROM order_items WHERE item_id=?", (item_id,))
            self._renumber(c, row["order_id"])
            self._touch_order(c, row["order_id"])
            self._log(c, "item", item_id, "delete", {**dict(row), "stones": stones}, None)

    def move_item(self, item_id: int, delta: int) -> None:
        """제품 행 순서 이동(delta=-1 위로, +1 아래로)."""
        with self._tx() as c:
            row = c.execute("SELECT order_id, line_no FROM order_items WHERE item_id=?", (item_id,)).fetchone()
            if row is None:
                raise ValueError("제품 행을 찾을 수 없습니다.")
            ids = [r[0] for r in c.execute("SELECT item_id FROM order_items WHERE order_id=? ORDER BY line_no",
                                           (row["order_id"],))]
            i = ids.index(item_id)
            j = i + delta
            if not 0 <= j < len(ids):
                return
            ids[i], ids[j] = ids[j], ids[i]
            self._renumber(c, row["order_id"], ids)
            self._touch_order(c, row["order_id"])

    def _renumber(self, c, order_id: int, ids: list[int] | None = None) -> None:
        if ids is None:
            ids = [r[0] for r in c.execute("SELECT item_id FROM order_items WHERE order_id=? ORDER BY line_no",
                                           (order_id,))]
        c.execute("UPDATE order_items SET line_no = line_no + 100000 WHERE order_id=?", (order_id,))
        for n, iid in enumerate(ids, start=1):
            c.execute("UPDATE order_items SET line_no=? WHERE item_id=?", (n, iid))

    # ---------- 조회 ----------
    def order_version(self, order_id: int) -> int | None:
        r = self.conn.execute("SELECT version FROM orders WHERE order_id=?", (order_id,)).fetchone()
        return r[0] if r else None

    def load_order(self, order_id: int) -> dict:
        o = self.conn.execute("SELECT o.*, c.customer_name, c.phone, c.memo AS customer_memo FROM orders o "
                              "JOIN customers c USING(customer_id) WHERE order_id=?", (order_id,)).fetchone()
        if o is None:
            raise ValueError("주문을 찾을 수 없습니다.")
        items = self.conn.execute("SELECT * FROM v_item_calc WHERE order_id=? ORDER BY line_no", (order_id,)).fetchall()
        totals = dict(self.conn.execute("SELECT * FROM v_order_totals WHERE order_id=?", (order_id,)).fetchone())
        totals["status"] = P.status_of(totals["remaining"])
        items = [dict(i) for i in items]
        stones = self._stones_by_item([i["item_id"] for i in items])
        for i in items:
            i["stones"] = stones.get(i["item_id"], [])
        return {"order": dict(o), "items": items, "totals": totals}

    def _stones_by_item(self, item_ids: list[int]) -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        ids = [i for i in item_ids if i is not None]
        for k in range(0, len(ids), 500):
            chunk = ids[k:k + 500]
            q = ",".join("?" * len(chunk))
            for r in self.conn.execute(f"SELECT * FROM item_stones WHERE item_id IN ({q}) ORDER BY item_id, line_no",
                                       chunk):
                out.setdefault(r["item_id"], []).append(dict(r))
        return out

    def list_rows(self, keyword: str = "", date_from: str | None = None, date_to: str | None = None,
                  unpaid_only: bool = False) -> list[dict]:
        """전체 거래 목록(제품 1개 = 1행). 제품이 없는 주문도 빈 행 1개로 보여 준다."""
        sql = ("SELECT i.*, o.order_id AS oid, o.order_no, o.order_date, o.completion_date, "
               "o.gold_price_per_don AS order_gold_price, o.order_note, o.version, c.customer_id, c.customer_name, "
               "c.phone, c.memo AS customer_memo, t.sale_weight_mg, t.buyback_weight_mg, t.subtotal, t.adjustment, t.total, t.paid_amount, o.paid_before_full, "
               "t.remaining, t.warning_count "
               "FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
               "JOIN v_order_totals t ON t.order_id = o.order_id "
               "LEFT JOIN v_item_calc i ON i.order_id = o.order_id WHERE 1=1")
        args: list = []
        if keyword:
            k = keyword.strip()
            sql += (" AND (c.customer_name LIKE ? OR replace(c.phone,'-','') LIKE ? OR o.order_no LIKE ? "
                    "OR EXISTS (SELECT 1 FROM order_items x WHERE x.order_id=o.order_id AND x.product_name LIKE ?))")
            args += [f"%{k}%", f"%{k.replace('-', '')}%", f"%{k}%", f"%{k}%"]
        if date_from:
            sql += " AND o.order_date >= ?"
            args.append(date_from)
        if date_to:
            sql += " AND o.order_date <= ?"
            args.append(date_to)
        if unpaid_only:
            sql += " AND t.remaining <> 0"
        sql += " ORDER BY o.order_date DESC, o.order_id DESC, i.line_no"
        out = []
        for r in self.conn.execute(sql, args):
            d = dict(r)
            d["order_id"] = d.pop("oid")  # 제품이 없는 주문도 주문 ID 유지
            d["status"] = P.status_of(d["remaining"])
            out.append(d)
        stones = self._stones_by_item([d.get("item_id") for d in out])
        for d in out:
            d["stones"] = stones.get(d.get("item_id"), [])
        return out

    def list_orders(self, keyword: str = "", limit: int = 200) -> list[dict]:
        """주문 찾기용: 주문 1건 = 1행."""
        k = (keyword or "").strip()
        rows = self.conn.execute(
            "SELECT o.order_id, o.order_no, o.order_date, c.customer_name, c.phone, t.item_count, t.total, "
            "t.remaining FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
            "JOIN v_order_totals t ON t.order_id = o.order_id "
            "WHERE ? = '' OR c.customer_name LIKE ? OR replace(c.phone,'-','') LIKE ? OR o.order_no LIKE ? "
            "OR EXISTS (SELECT 1 FROM order_items x WHERE x.order_id=o.order_id AND x.product_name LIKE ?) "
            "ORDER BY o.order_date DESC, o.order_id DESC LIMIT ?",
            (k, f"%{k}%", f"%{k.replace('-', '')}%", f"%{k}%", f"%{k}%", limit)).fetchall()
        return [{**dict(r), "status": P.status_of(r["remaining"])} for r in rows]

    # ---------- 백업 ----------
    def backup_to(self, dest: str | Path) -> Path:
        """SQLite 온라인 백업 API로 복사 후 무결성 검사. 통과한 경우에만 파일을 확정한다."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.unlink(missing_ok=True)
        out = sqlite3.connect(tmp)
        try:
            self.conn.backup(out)
            ok = out.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            out.close()
        if ok != "ok":
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"백업 무결성 검사 실패: {ok}")
        tmp.replace(dest)
        return dest

    def integrity_ok(self) -> bool:
        return self.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and \
            not self.conn.execute("PRAGMA foreign_key_check").fetchall()
