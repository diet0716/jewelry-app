"""제품별 보석 세부 목록: 보석명·가격·수량·합산 규칙과 보석 값 연동."""
import sqlite3
from pathlib import Path

import pytest

from app.core import pricing as P
from app.core.db import Database
from app.core.draft import OrderDraft
from app.core.stones import (DraftStone, apply_item_stone_value, set_stone_field, stones_detail,
                             stones_summary, stones_total)

V3_SCHEMA = Path(__file__).parent / "fixtures" / "schema_v3.sql"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "data" / "jewelry.db")
    yield d
    d.close()


# ---------- 한 줄 규칙 ----------

def test_price_times_qty():
    s = DraftStone(stone_name="다이아")
    set_stone_field(s, "unit_price", 50_000)
    assert s.total == 0                       # 수량 빈칸 → 0으로 계산
    set_stone_field(s, "quantity", 10)
    assert s.total == 500_000
    set_stone_field(s, "unit_price", 40_000)
    assert s.total == 400_000


def test_total_divided_by_qty():
    s = DraftStone(stone_name="큐빅", quantity=4)
    set_stone_field(s, "total", 10_000)
    assert (s.unit_price, s.total) == (2_500, 10_000)
    set_stone_field(s, "total", 10_001)       # 나누어떨어지지 않으면 가격은 원 단위 반올림, 합산은 입력값 그대로
    assert (s.unit_price, s.total) == (2_500, 10_001)


def test_total_with_zero_or_empty_qty_leaves_price_blank():
    s = DraftStone(stone_name="루비", unit_price=7_000)
    set_stone_field(s, "total", 30_000)       # 수량 빈칸 → 가격 빈칸
    assert (s.unit_price, s.quantity, s.total) == (None, None, 30_000)
    s2 = DraftStone(stone_name="루비", unit_price=7_000, quantity=0)
    set_stone_field(s2, "total", 30_000)      # 수량 0 → 가격 빈칸
    assert (s2.unit_price, s2.total) == (None, 30_000)
    set_stone_field(s2, "quantity", 3)        # 가격 빈칸에 수량을 넣으면 합산 ÷ 수량
    assert (s2.unit_price, s2.total) == (10_000, 30_000)


def test_invalid_values():
    s = DraftStone()
    for f, v in (("unit_price", -1), ("quantity", -2), ("total", -3), ("quantity", 1.5)):
        with pytest.raises(ValueError):
            set_stone_field(s, f, v)


def test_summary_and_detail():
    st = [DraftStone(None, "다이아", 50_000, 10, 500_000), DraftStone(None, "", None, None, 20_000)]
    assert stones_total(st) == 520_000
    assert stones_summary(st) == "다이아×10, 보석"
    assert stones_detail(st) == "다이아 50,000×10=500,000 / 보석=20,000"


# ---------- 제품 보석 값 직접 수정 ----------

def test_item_stone_value_edit():
    assert apply_item_stone_value([], 0) == []
    one = apply_item_stone_value([], 30_000)                    # 보석 없음 → '보석' 한 줄
    assert [(s.stone_name, s.unit_price, s.quantity, s.total) for s in one] == [("보석", None, None, 30_000)]
    st = [DraftStone(None, "큐빅", 2_000, 5, 10_000)]
    apply_item_stone_value(st, 12_000)                           # 1개 → 그 보석 합산, 가격 = 합산 ÷ 수량
    assert (st[0].unit_price, st[0].total) == (2_400, 12_000)
    with pytest.raises(ValueError):
        apply_item_stone_value([DraftStone(total=1), DraftStone(total=2)], 5)


# ---------- 작업본(영수증) ----------

def test_draft_stones_and_save(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-25", 500_000)
    d.customer_name = "보석손님"
    it = d.add_item(P.SALE, pr, "18K")
    d.set_item(it, "gold_weight_mg", 3750, pr)                   # 금 값 415,000
    a = d.add_stone(it)
    d.set_stone(it, a, "stone_name", "다이아")
    d.set_stone(it, a, "unit_price", 50_000)
    d.set_stone(it, a, "quantity", 2)
    b = d.add_stone(it)
    d.set_stone(it, b, "stone_name", "큐빅")
    d.set_stone(it, b, "quantity", 10)
    d.set_stone(it, b, "total", 15_000)
    assert (it.stone_price, it.gemstone) == (115_000, "다이아×2, 큐빅×10")
    assert d.calc_item(it).product == 530_000
    oid = db.save_draft(d)
    o = db.load_order(oid)
    row = o["items"][0]
    assert row["stone_price"] == 115_000 and row["gemstone"] == "다이아×2, 큐빅×10"
    assert [(s["stone_name"], s["unit_price"], s["quantity"], s["total"]) for s in row["stones"]] == \
        [("다이아", 50_000, 2, 100_000), ("큐빅", 1_500, 10, 15_000)]
    assert o["totals"]["total"] == 530_000 and not d.is_dirty()
    # 다시 불러와 보석 삭제 → 저장
    d2 = OrderDraft.from_loaded(o)
    d2.remove_stone(d2.items[0], d2.items[0].stones[0])
    assert d2.is_dirty()
    db.save_draft(d2)
    row = db.load_order(oid)["items"][0]
    assert row["stone_price"] == 15_000 and row["gemstone"] == "큐빅×10" and len(row["stones"]) == 1
    # 보석 값 직접 수정(보석 1개) → 그 보석 합산, 가격 자동
    d3 = OrderDraft.from_loaded(db.load_order(oid))
    d3.set_item(d3.items[0], "stone_price", 20_000, pr)
    assert d3.items[0].stones[0].unit_price == 2_000
    db.save_draft(d3)
    assert db.load_order(oid)["items"][0]["stones"][0]["unit_price"] == 2_000


def test_list_edit_stone_value_and_stones(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-25", 500_000)
    d.customer_name = "a"
    it = d.add_item(P.SALE, pr, "14K")
    d.set_item(it, "product_name", "반지", pr)
    oid = db.save_draft(d)
    iid = d.items[0].item_id
    v = db.order_version(oid)
    assert db.update_item(iid, "stone_price", 30_000) == {"stone_price": 30_000}     # 목록에서 보석 값 입력
    assert db.order_version(oid) > v
    assert [(s["stone_name"], s["total"]) for s in db.list_stones(iid)] == [("보석", 30_000)]
    db.set_item_stones(iid, [DraftStone(None, "다이아", 10_000, 1, 10_000), DraftStone(None, "큐빅", 500, 4, 2_000)])
    assert db.load_order(oid)["items"][0]["stone_price"] == 12_000
    with pytest.raises(ValueError):
        db.update_item(iid, "stone_price", 5_000)                 # 보석 2개 → 세부 목록에서
    with pytest.raises(ValueError):
        db.update_item(iid, "gemstone", "직접")
    assert db.list_rows()[0]["stones"][1]["stone_name"] == "큐빅"
    db.delete_item(iid)                                           # 제품 삭제 → 보석도 삭제, 기록은 남음
    assert db.conn.execute("SELECT COUNT(*) FROM item_stones").fetchone()[0] == 0
    log = db.conn.execute("SELECT previous_value FROM change_logs WHERE action='delete'").fetchone()[0]
    assert "큐빅" in log


def test_buyback_cannot_have_stones(db):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-25", 500_000)
    d.customer_name = "a"
    it = d.add_item(P.BUYBACK, pr, "14K")
    d.set_item(it, "gold_weight_mg", 1000, pr)
    db.save_draft(d)
    with pytest.raises(ValueError):
        db.set_item_stones(d.items[0].item_id, [DraftStone(None, "x", None, None, 1)])
    with pytest.raises(ValueError):
        db.update_item(d.items[0].item_id, "stone_price", 100)


def test_upgrade_v3_moves_gemstones(tmp_path):
    path = tmp_path / "data" / "jewelry.db"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript(V3_SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO schema_meta VALUES ('schema_version','3')")
    con.execute("INSERT INTO customers(customer_name) VALUES ('기존고객')")
    con.execute("INSERT INTO orders(order_no, customer_id, order_date, gold_price_per_don, paid_amount, "
                "paid_before_full) VALUES ('20261120-001', 1, '2026-11-20', 500000, 500000, 100000)")
    con.execute("INSERT INTO order_items(order_id,line_no,item_type,purity_code,purity_e4,gold_weight_mg,gemstone,"
                "gemstone_note,stone_price) VALUES (1,1,'SALE','18K',8300,3750,'다이아','0.3ct 1개',300000)")
    con.execute("INSERT INTO order_items(order_id,line_no,item_type,purity_code,purity_e4,gold_weight_mg,stone_price) "
                "VALUES (1,2,'SALE','14K',6500,1000,0)")
    con.commit()
    con.close()
    db = Database(path)
    assert db.migrated_backup is not None and db.migrated_backup.name.startswith("jewelry_before_v4_")
    o = db.load_order(1)
    a, b = o["items"]
    assert [(s["stone_name"], s["unit_price"], s["quantity"], s["total"]) for s in a["stones"]] == \
        [("다이아 0.3ct 1개", None, None, 300_000)]
    assert a["stone_price"] == 300_000 and a["gemstone"] == "다이아 0.3ct 1개" and a["gemstone_note"] == ""
    assert b["stones"] == [] and b["stone_price"] == 0
    assert o["order"]["paid_before_full"] == 100_000
    assert o["totals"]["total"] == 415_000 + 300_000 + 86_667
    db.close()
