"""1돈당 조정(제품별 시세 +/−)과 기존 DB(v1) 자동 업그레이드."""
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.core import pricing as P
from app.core.db import Database
from app.core.draft import OrderDraft

V1_SCHEMA = Path(__file__).parent / "fixtures" / "schema_v1.sql"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "data" / "jewelry.db")
    yield d
    d.close()


def test_formula():
    # 시세 500,000, 1돈당 -5,000 → 495,000 적용, 18K(0.83) 3.75g
    assert P.gold_value(500_000, 3750, 8300, 0, -5_000) == 410_850
    assert P.gold_value(500_000, 3750, 8300, 0, 3_000) == 417_490
    # 해리(제품당)와 함께: 순금 제품 1돈, 1돈당 -10,000 + 해리 20,000
    assert P.gold_value(500_000, 3750, 10000, 20_000, -10_000) == 470_000
    c = P.calc_item(P.SALE, 500_000, 3750, 10000, 0, 0, 0, 0, -600_000)
    assert c.gold == 0 and P.W_UNIT_PRICE in c.warnings


def test_draft_and_db_agree(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-17", 500_000)
    d.customer_name = "김철수"
    a = d.add_item(P.SALE, pr, "18K")
    d.set_item(a, "gold_weight_mg", 3750, pr)
    d.set_item(a, "don_adjust", -5_000, pr)
    assert d.calc_item(a).gold == 410_850
    b = d.add_item(P.BUYBACK, pr, "14K")
    d.set_item(b, "gold_weight_mg", 7500, pr)
    d.set_item(b, "don_adjust", -10_000, pr)          # 매입 1돈당 1만원 덜 쳐줌: 490,000 × 2돈 × 0.52
    assert d.calc_item(b).gold == 509_600
    oid = db.save_draft(d)
    items = db.load_order(oid)["items"]
    assert [i["gold_value"] for i in items] == [410_850, 509_600]
    assert [i["unit_price"] for i in items] == [495_000, 490_000]
    assert db.load_order(oid)["totals"]["total"] == 410_850 - 509_600


def test_preset_default_and_not_remembered_from_items(db):
    db.set_preset(P.BUYBACK, "14K", 5200, 0, -5_000)          # 설정: 14K 매입 1돈당 -5,000
    assert db.purity_presets()[(P.BUYBACK, "14K")] == (5200, 0, -5_000)
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-17", 500_000)
    d.customer_name = "a"
    it = d.add_item(P.BUYBACK, pr, "14K")
    assert it.don_adjust == -5_000                             # 기본값 자동
    d.set_item(it, "don_adjust", -7_000, pr)                    # 이 제품만 다르게
    d.set_item(it, "gold_weight_mg", 3750, pr)
    db.save_draft(d)
    assert db.purity_presets()[(P.BUYBACK, "14K")] == (5200, 0, -5_000)   # 기본값은 그대로
    # 순도 종류를 바꾸면 그 종류의 기본값으로
    it2 = d.add_item(P.SALE, pr, "18K")
    d.set_item(it2, "don_adjust", 1_000, pr)
    d.set_item(it2, "purity_code", "14K", pr)
    assert it2.don_adjust == 0
    # 거래 목록(칸 단위 저장)에서도 같은 규칙
    iid = db.load_order(d.order_id)["items"][0]["item_id"]
    db.update_item(iid, "don_adjust", 2_000)
    assert db.load_order(d.order_id)["items"][0]["don_adjust"] == 2_000
    assert db.purity_presets()[(P.BUYBACK, "14K")] == (5200, 0, -5_000)


def _make_v1_db(path: Path):
    con = sqlite3.connect(path)
    con.executescript(V1_SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO schema_meta VALUES ('schema_version','1')")
    con.execute("INSERT INTO customers(customer_name, phone, memo) VALUES ('기존고객','010-1','메모')")
    con.execute("INSERT INTO orders(order_no, customer_id, order_date, gold_price_per_don, paid_amount, adjustment) "
                "VALUES ('20261112-001', 1, '2026-11-12', 500000, 100000, -5000)")
    con.execute("INSERT INTO order_items(order_id, line_no, item_type, product_name, purity_code, purity_e4, "
                "deduction, gold_weight_mg, labor_price) VALUES (1,1,'SALE','18K 반지','18K',8300,0,3750,30000)")
    con.execute("INSERT INTO order_items(order_id, line_no, item_type, product_name, purity_code, purity_e4, "
                "deduction, gold_weight_mg) VALUES (1,2,'BUYBACK','돌반지','24K_PRODUCT',10000,20000,3750)")
    con.execute("UPDATE purity_presets SET purity_e4=6435 WHERE item_type='SALE' AND purity_code='14K'")
    con.commit()
    con.close()


def test_upgrade_from_v1_keeps_everything(tmp_path):
    path = tmp_path / "data" / "jewelry.db"
    path.parent.mkdir()
    _make_v1_db(path)
    before = shutil.copy(path, tmp_path / "copy_v1.db")
    db = Database(path)
    assert db.migrated_backup is not None and db.migrated_backup.exists()
    assert db.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == "4"
    d = db.load_order(1)
    assert d["order"]["customer_name"] == "기존고객" and d["order"]["customer_memo"] == "메모"
    assert [i["gold_value"] for i in d["items"]] == [415_000, 480_000]
    assert [i["don_adjust"] for i in d["items"]] == [0, 0]
    t = d["totals"]
    assert (t["subtotal"], t["adjustment"], t["total"], t["remaining"]) == (-35_000, -5_000, -40_000, -140_000)
    assert db.purity_presets()[(P.SALE, "14K")] == (6435, 0, 0)       # 고쳐 둔 기본값 유지
    assert db.integrity_ok()
    # 업그레이드 후 새 기능 사용 가능
    db.update_item(1, "don_adjust", -5_000)
    assert db.load_order(1)["items"][0]["gold_value"] == 410_850
    db.close()
    # 업그레이드 전 백업은 v1 그대로
    con = sqlite3.connect(next(path.parent.glob("jewelry_before_v4_*.db")))
    cols = {r[1] for r in con.execute("PRAGMA table_info(order_items)")}
    assert "don_adjust" not in cols and con.execute("SELECT COUNT(*) FROM order_items").fetchone()[0] == 2
    con.close()
    # 두 번째 열 때는 다시 업그레이드하지 않음
    db2 = Database(path)
    assert db2.migrated_backup is None
    db2.close()
    assert Path(before).exists()


def test_upgrade_failure_leaves_v1_untouched(tmp_path, monkeypatch):
    path = tmp_path / "data" / "jewelry.db"
    path.parent.mkdir()
    _make_v1_db(path)
    real = Database._columns

    def boom(self, table):
        if table == "purity_presets":
            raise RuntimeError("중간 실패 흉내")
        return real(self, table)
    monkeypatch.setattr(Database, "_columns", boom)
    with pytest.raises(RuntimeError):
        Database(path)
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(order_items)")}
    assert "don_adjust" not in cols                                    # 롤백되어 원래대로
    assert con.execute("SELECT value FROM schema_meta").fetchone()[0] == "1"
    con.close()
