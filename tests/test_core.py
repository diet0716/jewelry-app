import random
import sqlite3

import openpyxl
import pytest

from app.core import pricing as P
from app.core.db import Database
from app.core.excel_export import export_rows


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "data" / "jewelry.db")
    yield d
    d.close()


def make_order(db, items, price=500_000, paid=0, name="김철수", phone="010-1234-5678", day="2026-11-11"):
    """items: [(구분, 순도종류, {필드: 값})]  — 화면에서 한 칸씩 입력하는 것과 같은 순서로 저장."""
    cid = db.create_customer(name, phone)
    oid = db.create_order(cid, day)
    db.update_order(oid, "gold_price_per_don", price)
    for t, code, fields in items:
        iid = db.add_item(oid, t, code)
        for k, v in fields.items():
            db.update_item(iid, k, v)
    db.update_order(oid, "paid_amount", paid)
    return oid


SAMPLE = [
    (P.SALE, "18K", {"product_name": "18K 반지", "gold_weight_mg": 3750, "stone_price": 50_000, "labor_price": 30_000}),
    (P.SALE, "14K", {"product_name": "14K 목걸이", "gold_weight_mg": 7500, "labor_price": 40_000, "other_price": 10_000}),
    (P.BUYBACK, "14K", {"product_name": "헌 금반지", "gold_weight_mg": 3750}),
]


# ---------- 계산 규칙 ----------

def test_formula_and_rounding():
    assert P.gold_value(500_000, 3750, 8300) == 415_000          # 18K 판매 0.83
    assert P.gold_value(500_000, 1000, 10000) == 133_333          # 133,333.33 → 반올림
    assert P.gold_value(500_000, 3750, 10000, 20_000) == 480_000  # 순금 제품 매입 해리
    assert P.gold_value(500_000, 100, 10000, 20_000) == 0         # 해리 > 금 값 → 0
    c = P.calc_item(P.BUYBACK, 500_000, 100, 10000, 0, 0, 0, 20_000)
    assert P.W_DEDUCTION in c.warnings


def test_buyback_has_no_labor_in_calc():
    assert P.calc_item(P.BUYBACK, 0, 0, 10000, 0, 0, 99_999).product == 0


def test_parsers():
    assert P.parse_weight_g("3.75") == 3750 and P.parse_weight_g("") == 0
    assert P.parse_purity("0.6435") == 6435
    assert P.parse_won("1,234,000") == 1_234_000 and P.parse_won("") == 0
    assert P.parse_won("-50,000", allow_negative=True) == -50_000
    with pytest.raises(ValueError):
        P.parse_won("-50,000")
    for bad in ("abc", "-1", "1.0001"):
        with pytest.raises(ValueError):
            P.parse_weight_g(bad)


# ---------- 입력 즉시 저장 ----------

def test_example_order_totals(db):
    oid = make_order(db, SAMPLE, paid=300_000)
    d = db.load_order(oid)
    # 판매: 18K 3.75g×0.83=415,000+80,000 / 14K 7.5g×0.65=650,000+50,000 ; 매입 14K 3.75g×0.52=260,000
    assert [i["gold_value"] for i in d["items"]] == [415_000, 650_000, 260_000]
    assert [i["product_value"] for i in d["items"]] == [495_000, 700_000, 260_000]
    t = d["totals"]
    assert (t["sale_total"], t["buyback_total"], t["total"], t["remaining"]) == (1_195_000, 260_000, 935_000, 635_000)
    assert t["status"] == "미완불" and t["warning_count"] == 0
    assert d["order"]["order_no"] == "20261111-001"


def test_each_field_saved_immediately_and_visible_everywhere(db):
    oid = make_order(db, SAMPLE)
    iid = db.load_order(oid)["items"][0]["item_id"]
    v0 = db.order_version(oid)
    db.update_item(iid, "stone_price", 60_000)          # 영수증 화면에서 한 칸 수정
    assert db.order_version(oid) == v0 + 1
    rows = [r for r in db.list_rows() if r["item_id"] == iid]   # 목록 화면에서 바로 보임
    assert rows[0]["stone_price"] == 60_000 and rows[0]["product_value"] == 505_000
    db.update_order(oid, "gold_price_per_don", 600_000)  # 목록 화면에서 시세 수정
    assert db.load_order(oid)["items"][0]["gold_value"] == 498_000
    # 같은 값을 다시 넣으면 아무것도 바뀌지 않음
    v1 = db.order_version(oid)
    assert db.update_item(iid, "stone_price", 60_000) == {}
    assert db.order_version(oid) == v1


def test_python_and_sql_calculation_agree(db):
    rnd = random.Random(7)
    cid = db.create_customer("a")
    oid = db.create_order(cid, "2026-11-11", 537_777)
    for _ in range(150):
        t = rnd.choice([P.SALE, P.BUYBACK])
        code = rnd.choice(P.PURITY_CHOICES[t])
        iid = db.add_item(oid, t, code)
        db.update_item(iid, "gold_weight_mg", rnd.randint(0, 50_000))
        db.update_item(iid, "purity_e4", rnd.randint(1, 15000))
        db.update_item(iid, "deduction", rnd.choice([0, 10_000, 20_000, 10**7]))
        db.update_item(iid, "other_price", rnd.randint(-10**6, 10**6))
        db.update_item(iid, "don_adjust", rnd.choice([0, -5_000, 3_000, -600_000, rnd.randint(-50_000, 50_000)]))
        if t == P.SALE:
            db.update_item(iid, "stone_price", rnd.randint(0, 10**6))
            db.update_item(iid, "labor_price", rnd.randint(0, 10**6))
    db.update_order(oid, "adjustment", -12_345)
    d = db.load_order(oid)
    calcs = []
    for r in d["items"]:
        c = P.calc_item(r["item_type"], 537_777, r["gold_weight_mg"], r["purity_e4"], r["stone_price"],
                        r["other_price"], r["labor_price"], r["deduction"], r["don_adjust"])
        calcs.append(c)
        assert (r["gold_value"], r["product_value"]) == (c.gold, c.product)
        assert bool(r["warn_deduction"]) == (P.W_DEDUCTION in c.warnings)
    t = P.calc_order(calcs, 0, -12_345)
    assert (d["totals"]["subtotal"], d["totals"]["total"], d["totals"]["warning_count"]) == \
        (t.subtotal, t.total, t.warning_count)


def test_same_customer_same_day_orders_are_separate(db):
    cid = db.create_customer("김철수")
    a, b = db.create_order(cid, "2026-11-11"), db.create_order(cid, "2026-11-11")
    assert a != b
    assert [db.load_order(x)["order"]["order_no"] for x in (a, b)] == ["20261111-001", "20261111-002"]


def test_order_without_items_shows_in_list(db):
    cid = db.create_customer("빈주문")
    oid = db.create_order(cid, "2026-11-11")
    rows = db.list_rows("빈주문")
    assert len(rows) == 1 and rows[0]["order_id"] == oid and rows[0]["item_id"] is None


# ---------- 매입 규칙 ----------

def test_buyback_labor_rejected_and_other_can_be_negative(db):
    oid = make_order(db, [(P.BUYBACK, "18K", {"gold_weight_mg": 3750})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    with pytest.raises(ValueError):
        db.update_item(iid, "labor_price", 10_000)
    db.update_item(iid, "other_price", -30_000)     # 매입 감액
    assert db.load_order(oid)["items"][0]["product_value"] == 340_000 - 30_000
    db.update_item(iid, "other_price", 25_000)      # 매입 추가 금액
    assert db.load_order(oid)["items"][0]["product_value"] == 365_000


def test_buyback_has_no_gemstone(db):
    oid = make_order(db, [(P.BUYBACK, "14K", {"gold_weight_mg": 3750})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    for f, v in (("stone_price", 1000), ("gemstone", "큐빅"), ("gemstone_note", "1캐럿")):
        with pytest.raises(ValueError):
            db.update_item(iid, f, v)
    for col in ("stone_price=1", "gemstone='x'", "gemstone_note='x'"):
        with pytest.raises(sqlite3.IntegrityError):
            db.conn.execute(f"UPDATE order_items SET {col} WHERE item_id=?", (iid,))
    # 계산에서도 보석 값 무시
    assert P.calc_item(P.BUYBACK, 0, 0, 10000, 50_000, 0, 0).product == 0


def test_db_check_blocks_buyback_labor_even_with_raw_sql(db):
    oid = make_order(db, [(P.BUYBACK, "14K", {})])
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute("UPDATE order_items SET labor_price=1 WHERE order_id=?", (oid,))


def test_switch_type_sale_buyback(db):
    from app.core.stones import DraftStone
    oid = make_order(db, [(P.SALE, "24K", {"labor_price": 50_000, "gold_weight_mg": 3750})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    db.set_item_stones(iid, [DraftStone(None, "큐빅", 3000, 3, 9000)])
    assert db.load_order(oid)["items"][0]["stone_price"] == 9000
    ch = db.update_item(iid, "item_type", P.BUYBACK)
    assert ch == {"item_type": P.BUYBACK, "purity_code": "24K_PRODUCT", "deduction": 20_000, "labor_price": 0,
                  "stone_price": 0, "gemstone": ""}
    assert db.list_stones(iid) == []                      # 매입으로 바꾸면 보석 목록도 비움
    logs = " ".join(r[0] or "" for r in db.conn.execute("SELECT previous_value FROM change_logs WHERE entity_type='item'"))
    assert "큐빅" in logs                          # 지운 보석 정보는 변경 기록에 남음
    db.update_item(iid, "other_price", -1000)
    assert db.update_item(iid, "item_type", P.SALE) == {"item_type": P.SALE, "purity_code": "24K", "deduction": 0}


# ---------- 최종 값 직접 수정 ----------

def test_edit_item_final_value_sets_other(db):
    # 판매 18K 3.75g: 금 값 415,000 + 공임 30,000 = 445,000 → 사용자가 440,000으로 수정
    oid = make_order(db, [(P.SALE, "18K", {"gold_weight_mg": 3750, "labor_price": 30_000, "other_price": 5_000})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    assert db.load_order(oid)["items"][0]["product_value"] == 450_000
    assert db.set_item_final(iid, 440_000) == {"other_price": -5_000}
    it = db.load_order(oid)["items"][0]
    assert (it["other_price"], it["product_value"]) == (-5_000, 440_000)
    # 매입 행도 동일: 매입 금 값 260,000 → 250,000
    iid2 = db.add_item(oid, P.BUYBACK, "14K")
    db.update_item(iid2, "gold_weight_mg", 3750)
    db.set_item_final(iid2, 250_000)
    it2 = db.load_order(oid)["items"][1]
    assert (it2["other_price"], it2["product_value"]) == (-10_000, 250_000)


def test_spec_example_200k_to_190k(db):
    oid = make_order(db, [(P.SALE, "OTHER", {"stone_price": 200_000})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    db.set_item_final(iid, 190_000)
    assert db.load_order(oid)["items"][0]["other_price"] == -10_000


def test_edit_order_total_sets_adjustment(db):
    oid = make_order(db, SAMPLE, paid=300_000)          # 소계 935,000
    assert db.set_order_total(oid, 900_000) == -35_000
    t = db.load_order(oid)["totals"]
    assert (t["subtotal"], t["adjustment"], t["total"], t["remaining"]) == (935_000, -35_000, 900_000, 600_000)
    assert db.list_rows()[0]["total"] == 900_000       # 목록에도 바로 반영
    # 다시 고치면 최종 기타 값이 새로 맞춰짐(누적 아님)
    assert db.set_order_total(oid, 950_000) == 15_000
    db.update_order(oid, "adjustment", 0)
    assert db.load_order(oid)["totals"]["total"] == 935_000


def test_final_values_follow_later_changes(db):
    """최종 값을 고친 뒤 시세나 중량이 바뀌면, 기타 값은 그대로이고 최종 값이 함께 바뀐다."""
    oid = make_order(db, [(P.SALE, "18K", {"gold_weight_mg": 3750})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    db.set_item_final(iid, 400_000)                     # 415,000 → 400,000, 기타 −15,000
    db.update_order(oid, "gold_price_per_don", 510_000) # 금 값 423,300
    it = db.load_order(oid)["items"][0]
    assert (it["other_price"], it["product_value"]) == (-15_000, 408_300)


# ---------- 순도·해리 ----------

def test_store_purity_defaults(db):
    pr = db.purity_presets()
    assert pr[(P.SALE, "18K")] == (8300, 0, 0) and pr[(P.BUYBACK, "18K")] == (6800, 0, 0)
    assert pr[(P.SALE, "14K")] == (6500, 0, 0) and pr[(P.BUYBACK, "14K")] == (5200, 0, 0)
    assert pr[(P.SALE, "24K")] == (10000, 0, 0)
    assert pr[(P.BUYBACK, "24K_LUMP")] == (10000, 10_000, 0)
    assert pr[(P.BUYBACK, "24K_PRODUCT")] == (10000, 20_000, 0)
    assert pr[(P.BUYBACK, "24K_BAR")] == (10000, 0, 0)


def test_24k_buyback_deduction_per_item(db):
    items = [(P.BUYBACK, c, {"gold_weight_mg": 7500}) for c in ("24K_LUMP", "24K_PRODUCT", "24K_BAR")]
    oid = make_order(db, items)
    assert [i["gold_value"] for i in db.load_order(oid)["items"]] == [990_000, 980_000, 1_000_000]


def test_purity_code_choice_fills_preset_and_is_validated(db):
    oid = make_order(db, [(P.BUYBACK, "14K", {})])
    iid = db.load_order(oid)["items"][0]["item_id"]
    assert db.update_item(iid, "purity_code", "24K_LUMP") == {"purity_code": "24K_LUMP", "purity_e4": 10000,
                                                              "deduction": 10_000}
    with pytest.raises(ValueError):
        db.update_item(iid, "purity_code", "24K")       # 판매용 순도
    with pytest.raises(ValueError):
        db.add_item(oid, P.SALE, "24K_BAR")


def test_manual_purity_and_deduction_remembered(db):
    oid = make_order(db, [(P.SALE, "14K", {"purity_e4": 6435}),
                          (P.BUYBACK, "24K_LUMP", {"deduction": 15_000})])
    pr = db.purity_presets()
    assert pr[(P.SALE, "14K")] == (6435, 0, 0)
    assert pr[(P.BUYBACK, "24K_LUMP")] == (10000, 15_000, 0)
    assert pr[(P.BUYBACK, "14K")] == (5200, 0, 0)
    # 새 행은 최근값으로 시작, 예전 행은 그대로
    iid = db.add_item(oid, P.SALE, "14K")
    assert [i["purity_e4"] for i in db.load_order(oid)["items"] if i["purity_code"] == "14K"] == [6435, 6435]
    db.update_item(iid, "purity_e4", 7000)
    assert db.load_order(oid)["items"][0]["purity_e4"] == 6435


def test_incomplete_input_warns_not_blocks(db):
    cid = db.create_customer("a")
    oid = db.create_order(cid, "2026-11-11")              # 시세 아직 0
    iid = db.add_item(oid, P.BUYBACK, "24K_PRODUCT")      # 해리 20,000, 중량 0
    db.update_item(iid, "gold_weight_mg", 3750)
    t = db.load_order(oid)
    assert t["items"][0]["warn_no_gold_price"] and t["items"][0]["warn_deduction"]
    assert t["items"][0]["gold_value"] == 0 and t["totals"]["warning_count"] == 1
    db.update_order(oid, "gold_price_per_don", 500_000)
    t = db.load_order(oid)
    assert t["totals"]["warning_count"] == 0 and t["items"][0]["gold_value"] == 480_000


# ---------- 고객 ----------

def test_customer_memo_and_phone(db):
    oid = make_order(db, SAMPLE)
    cid = db.load_order(oid)["order"]["customer_id"]
    db.update_customer(cid, "memo", "반지 호수 13, 화이트골드 선호")
    db.update_customer(cid, "phone", "010-9999-0000")
    d = db.load_order(oid)["order"]
    assert d["customer_memo"] == "반지 호수 13, 화이트골드 선호" and d["phone"] == "010-9999-0000"
    assert db.list_rows()[0]["customer_memo"] == "반지 호수 13, 화이트골드 선호"
    assert db.search_customers("99990000")[0]["customer_id"] == cid   # 하이픈 없이 검색
    assert db.search_customers("김철")[0]["order_count"] == 1
    with pytest.raises(ValueError):
        db.update_customer(cid, "customer_name", "  ")


# ---------- 삭제·순서·검증 ----------

def test_delete_and_move_items(db):
    oid = make_order(db, SAMPLE)
    ids = [i["item_id"] for i in db.load_order(oid)["items"]]
    db.move_item(ids[2], -1)
    assert [i["item_id"] for i in db.load_order(oid)["items"]] == [ids[0], ids[2], ids[1]]
    db.delete_item(ids[0])
    items = db.load_order(oid)["items"]
    assert [i["item_id"] for i in items] == [ids[2], ids[1]] and [i["line_no"] for i in items] == [1, 2]
    log = db.conn.execute("SELECT * FROM change_logs WHERE entity_type='item' AND action='delete'").fetchone()
    assert "18K 반지" in log["previous_value"]


def test_delete_order_keeps_log(db):
    oid = make_order(db, SAMPLE)
    db.delete_order(oid)
    assert db.conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0] == 0
    log = db.conn.execute("SELECT * FROM change_logs WHERE entity_type='order' AND action='delete'").fetchone()
    assert "헌 금반지" in log["previous_value"]


def test_validation(db):
    cid = db.create_customer("a")
    with pytest.raises(ValueError):
        db.create_customer(" ")
    with pytest.raises(ValueError):
        db.create_order(cid, "2026-13-01")
    oid = db.create_order(cid, "2026-11-11")
    for f, v in (("order_date", "x"), ("order_date", ""), ("paid_amount", -1), ("gold_price_per_don", 1.5),
                 ("version", 3)):
        with pytest.raises(ValueError):
            db.update_order(oid, f, v)
    db.update_order(oid, "completion_date", "")      # 완성일은 비울 수 있음
    iid = db.add_item(oid)
    for f, v in (("gold_weight_mg", -1), ("purity_e4", 0), ("purity_e4", 15001), ("item_id", 1)):
        with pytest.raises(ValueError):
            db.update_item(iid, f, v)


def test_failed_write_rolls_back(db):
    oid = make_order(db, SAMPLE)
    v = db.order_version(oid)
    with pytest.raises(Exception):
        with db._tx() as c:
            db.update_order(oid, "paid_amount", 123)
            c.execute("INSERT INTO order_items(order_id, line_no, purity_code, purity_e4) VALUES (?,?,?,?)",
                      (oid, 1, "14K", 6500))   # line_no 중복 → 실패
    assert db.order_version(oid) == v and db.load_order(oid)["totals"]["paid_amount"] == 0


def test_status_values(db):
    oid = make_order(db, [(P.SALE, "OTHER", {"other_price": 100})])
    for paid, st in ((100, "완불"), (150, "초과입금"), (0, "미완불")):
        db.update_order(oid, "paid_amount", paid)
        assert db.load_order(oid)["totals"]["status"] == st
    assert [r["order_id"] for r in db.list_rows(unpaid_only=True)] == [oid]
    db.update_order(oid, "paid_amount", 100)
    assert db.list_rows(unpaid_only=True) == []


# ---------- 백업 / 내보내기 ----------

def test_backup_and_restore(db, tmp_path):
    oid = make_order(db, SAMPLE, paid=1)
    dest = db.backup_to(tmp_path / "backup" / "jewelry_20261111.db")
    restored = Database(dest)
    assert restored.integrity_ok()
    assert restored.load_order(oid)["totals"] == db.load_order(oid)["totals"]
    restored.close()


def test_export(db, tmp_path):
    oid = make_order(db, SAMPLE, paid=100_000)
    db.update_customer(db.load_order(oid)["order"]["customer_id"], "memo", "VIP")
    out = export_rows(db.list_rows(), tmp_path / "exports" / "a.xlsx")
    ws = openpyxl.load_workbook(out).active
    head = [c.value for c in ws[1]]
    rows = [dict(zip(head, [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    assert rows[0]["제품 값(원)"] == 495_000 and rows[0]["합계금액(원)"] == 935_000 and rows[0]["고객 비고"] == "VIP"
    assert rows[2]["구분"] == "매입" and rows[2]["제품 값(원)"] == -260_000 and rows[2]["공임(원)"] is None
    assert rows[1]["합계금액(원)"] is None
