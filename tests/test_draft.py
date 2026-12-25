"""영수증 작업본: 저장 전에는 DB에 아무것도 쓰지 않고, [저장] 때 한 번에 저장."""
import pytest

from app.core import pricing as P
from app.core.db import ConcurrencyError, Database
from app.core.draft import OrderDraft


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "j.db")
    yield d
    d.close()


def count(db, table):
    return db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def build(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-11", 500_000)
    d.customer_name, d.phone, d.memo = "김철수", "010-1234-5678", "반지 호수 13"
    a = d.add_item(P.SALE, pr, "18K")
    for k, v in (("product_name", "18K 반지"), ("gold_weight_mg", 3750), ("stone_price", 50_000), ("labor_price", 30_000)):
        d.set_item(a, k, v, pr)
    b = d.add_item(P.BUYBACK, pr, "24K_PRODUCT")
    d.set_item(b, "gold_weight_mg", 3750, pr)
    d.add_item(P.SALE, pr)                         # 빈 제품(저장 안 됨)
    d.paid_amount = 0
    return d, a, b


def test_nothing_written_until_save(db):
    d, a, b = build(db)
    assert count(db, "orders") == count(db, "customers") == count(db, "order_items") == 0
    t = d.totals()
    assert (t.sale_total, t.buyback_total, t.subtotal) == (495_000, 480_000, 15_000)
    assert d.is_dirty()
    oid = db.save_draft(d)
    assert count(db, "orders") == 1 and count(db, "order_items") == 2      # 빈 제품은 빠짐
    assert db.load_order(oid)["totals"]["total"] == 15_000
    assert not d.is_dirty() and d.order_no == "20261111-001" and len(d.items) == 2


def test_saving_twice_does_not_duplicate(db):
    d, a, b = build(db)
    db.save_draft(d)
    db.save_draft(d)
    d.set_item(a, "labor_price", 40_000, db.purity_presets())
    db.save_draft(d)
    assert count(db, "orders") == 1 and count(db, "customers") == 1 and count(db, "order_items") == 2
    assert db.load_order(d.order_id)["items"][0]["labor_price"] == 40_000


def test_final_and_total_editing_in_draft(db):
    d, a, b = build(db)
    d.set_item_final(a, 490_000)
    assert a.other_price == -5_000
    d.set_total(0)
    assert d.adjustment == -10_000 and d.totals().total == 0
    oid = db.save_draft(d)
    t = db.load_order(oid)["totals"]
    assert (t["adjustment"], t["total"]) == (-10_000, 0)


def test_edit_existing_order_and_delete_and_reorder(db):
    d, a, b = build(db)
    oid = db.save_draft(d)
    d2 = OrderDraft.from_loaded(db.load_order(oid))
    assert not d2.is_dirty()
    pr = db.purity_presets()
    x, y = d2.items
    d2.move(y, -1)
    c = d2.add_item(P.SALE, pr, "14K")
    d2.set_item(c, "product_name", "14K 귀걸이", pr)
    d2.items.remove(x)                              # 18K 반지 삭제
    db.save_draft(d2)
    names = [i["product_name"] for i in db.load_order(oid)["items"]]
    assert names == ["", "14K 귀걸이"]               # 돌반지(제품명 없음), 새 귀걸이
    log = db.conn.execute("SELECT previous_value FROM change_logs WHERE entity_type='item' AND action='delete'").fetchone()
    assert "18K 반지" in log[0]


def test_only_changed_fields_saved_and_conflict_detected(db):
    d, a, b = build(db)
    oid = db.save_draft(d)
    d2 = OrderDraft.from_loaded(db.load_order(oid))
    # 그사이 거래 목록에서 입금과 제품명을 수정
    db.update_order(oid, "paid_amount", 100_000)
    db.update_item(d2.items[0].item_id, "product_name", "목록에서 고침")
    d2.set_item(d2.items[0], "labor_price", 35_000, db.purity_presets())
    with pytest.raises(ConcurrencyError):
        db.save_draft(d2)
    assert db.load_order(oid)["items"][0]["labor_price"] == 30_000       # 아무것도 저장 안 됨
    db.save_draft(d2, force=True)                                         # 내가 고친 칸만 덮어쓰기
    o = db.load_order(oid)
    assert o["items"][0]["labor_price"] == 35_000
    assert o["items"][0]["product_name"] == "목록에서 고침" and o["totals"]["paid_amount"] == 100_000


def test_failed_save_writes_nothing(db):
    d, a, b = build(db)
    d.order_date = "2026-13-40"
    with pytest.raises(ValueError):
        db.save_draft(d)
    d.order_date = "2026-11-11"
    a.purity_e4 = 99999                              # DB 제약 위반 → 전체 롤백
    with pytest.raises(Exception):
        db.save_draft(d)
    assert count(db, "orders") == count(db, "customers") == count(db, "order_items") == 0
    assert d.order_id is None and a.item_id is None


def test_draft_rules_match_db_rules(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-11")
    it = d.add_item(P.SALE, pr, "24K")
    st = d.add_stone(it)
    d.set_stone(it, st, "stone_name", "큐빅")
    d.set_stone(it, st, "total", 5000)
    with pytest.raises(ValueError):
        d.set_item(it, "gemstone", "직접 입력", pr)      # 보석 요약은 목록에서만
    d.set_item(it, "labor_price", 50_000, pr)
    ch = d.set_item(it, "item_type", P.BUYBACK, pr)
    assert ch["purity_code"] == "24K_PRODUCT" and ch["deduction"] == 20_000 and it.gemstone == "" and it.labor_price == 0
    assert it.stones == [] and it.stone_price == 0
    with pytest.raises(ValueError):
        d.add_stone(it)
    with pytest.raises(ValueError):
        d.set_item(it, "stone_price", 1000, pr)
    with pytest.raises(ValueError):
        d.set_item(it, "purity_code", "24K", pr)


def test_manual_purity_in_draft_remembered_on_save_only(db):
    d, a, b = build(db)
    d.set_item(a, "purity_e4", 8400, db.purity_presets())
    assert db.purity_presets()[(P.SALE, "18K")] == (8300, 0, 0)    # 저장 전에는 그대로
    db.save_draft(d)
    assert db.purity_presets()[(P.SALE, "18K")] == (8400, 0, 0)


def test_existing_customer_reused(db):
    cid = db.create_customer("박영희", "010-5555-6666", "목걸이 선호")
    d = OrderDraft.new("2026-11-11")
    d.customer_id, d.customer_name, d.phone, d.memo = cid, "박영희", "010-5555-6666", "목걸이 선호"
    db.save_draft(d)
    assert count(db, "customers") == 1
    assert db.conn.execute("SELECT COUNT(*) FROM change_logs WHERE entity_type='customer' AND action='update'").fetchone()[0] == 0
