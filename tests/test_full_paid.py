"""완불 체크/해제: 체크하면 입금 = 합계금액, 해제하면 체크 전 입금 금액으로 복원."""
import sqlite3
from pathlib import Path

import pytest

from app.core import pricing as P
from app.core.db import Database
from app.core.draft import OrderDraft

V2_SCHEMA = Path(__file__).parent / "fixtures" / "schema_v2.sql"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "data" / "jewelry.db")
    yield d
    d.close()


def make(db, paid=300_000):
    pr = db.purity_presets()
    d = OrderDraft.new("2026-11-19", 500_000)
    d.customer_name = "김철수"
    it = d.add_item(P.SALE, pr, "18K")
    d.set_item(it, "gold_weight_mg", 3750, pr)          # 415,000
    d.set_paid(paid)
    db.save_draft(d)
    return d


def test_rule():
    assert P.full_paid_change(300_000, None, 415_000, True) == (415_000, 300_000)
    assert P.full_paid_change(415_000, 300_000, 415_000, False) == (300_000, None)
    assert P.full_paid_change(415_000, 300_000, 500_000, True) == (500_000, 300_000)   # 처음 기록 유지
    with pytest.raises(ValueError):
        P.full_paid_change(0, None, -10_000, True)         # 돌려줄 돈이 있는 주문
    with pytest.raises(ValueError):
        P.full_paid_change(415_000, None, 415_000, False)  # 기록 없음


def test_list_check_and_uncheck(db):
    d = make(db)
    oid = d.order_id
    assert db.set_full_paid(oid, True) == 415_000
    t = db.load_order(oid)
    assert t["totals"]["status"] == "완불" and t["order"]["paid_before_full"] == 300_000
    assert db.set_full_paid(oid, False) == 300_000
    t = db.load_order(oid)
    assert t["totals"]["status"] == "미완불" and t["totals"]["paid_amount"] == 300_000
    assert t["order"]["paid_before_full"] is None


def test_total_changed_after_full_paid(db):
    d = make(db)
    oid = d.order_id
    db.set_full_paid(oid, True)
    db.update_order(oid, "adjustment", 10_000)                # 나중에 합계가 늘어남 → 미완불
    assert db.load_order(oid)["totals"]["status"] == "미완불"
    db.set_full_paid(oid, True)                               # 다시 완불 → 새 합계로
    t = db.load_order(oid)
    assert t["totals"]["paid_amount"] == 425_000 and t["order"]["paid_before_full"] == 300_000
    db.set_full_paid(oid, False)
    assert db.load_order(oid)["totals"]["paid_amount"] == 300_000   # 맨 처음 입금으로


def test_manual_paid_edit_clears_record(db):
    d = make(db)
    oid = d.order_id
    db.set_full_paid(oid, True)
    db.update_order(oid, "paid_amount", 200_000)              # 직접 입력이 우선
    assert db.load_order(oid)["order"]["paid_before_full"] is None
    with pytest.raises(ValueError):
        db.set_full_paid(oid, False)


def test_draft_check_needs_save(db):
    d = make(db)
    d2 = OrderDraft.from_loaded(db.load_order(d.order_id))
    d2.set_full_paid(True)
    assert d2.totals().status == "완불" and d2.is_dirty()
    assert db.load_order(d.order_id)["totals"]["paid_amount"] == 300_000     # 저장 전
    db.save_draft(d2)
    o = db.load_order(d.order_id)
    assert o["totals"]["paid_amount"] == 415_000 and o["order"]["paid_before_full"] == 300_000
    d3 = OrderDraft.from_loaded(o)
    d3.set_full_paid(False)
    db.save_draft(d3)
    o = db.load_order(d.order_id)
    assert o["totals"]["paid_amount"] == 300_000 and o["order"]["paid_before_full"] is None
    # 영수증에서 입금을 직접 입력하면 기록 삭제
    d4 = OrderDraft.from_loaded(o)
    d4.set_full_paid(True)
    d4.set_paid(100_000)
    assert d4.paid_before_full is None


def test_upgrade_from_v2(tmp_path):
    path = tmp_path / "data" / "jewelry.db"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript(V2_SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO schema_meta VALUES ('schema_version','2')")
    con.execute("INSERT INTO customers(customer_name) VALUES ('기존고객')")
    con.execute("INSERT INTO orders(order_no, customer_id, order_date, gold_price_per_don, paid_amount) "
                "VALUES ('20261118-001', 1, '2026-11-18', 500000, 100000)")
    con.execute("INSERT INTO order_items(order_id, line_no, item_type, purity_code, purity_e4, gold_weight_mg, "
                "don_adjust) VALUES (1,1,'SALE','18K',8300,3750,-5000)")
    con.commit()
    con.close()
    db = Database(path)
    assert db.migrated_backup is not None
    o = db.load_order(1)
    assert o["items"][0]["gold_value"] == 410_850 and o["totals"]["paid_amount"] == 100_000
    assert o["order"]["paid_before_full"] is None
    db.set_full_paid(1, True)
    db.set_full_paid(1, False)
    assert db.load_order(1)["totals"]["paid_amount"] == 100_000
    db.close()


def test_new_pc_restore_old_version_backup(tmp_path):
    """새 PC(빈 최신 버전)에 예전 버전(v1) 백업 파일을 복원 → 다시 열면 자동 업그레이드, 데이터 그대로."""
    from app.core import backup as B
    from app.paths import app_paths
    from tests.test_don_adjust import _make_v1_db
    old = tmp_path / "usb" / "jewelry_20261101_090000_manual.db"
    old.parent.mkdir()
    _make_v1_db(old)
    ap = app_paths(tmp_path / "newpc")
    Database(ap.db).close()                     # 새 PC에서 처음 실행(빈 DB)
    ok, msg = B.check_file(old)
    assert ok and "1건" in msg
    B.restore(ap.db, old, ap.backup)
    db = Database(ap.db)                        # 복원 후 다시 열기 → v1 → v3 업그레이드
    assert db.migrated_backup is not None
    assert db.conn.execute("SELECT value FROM schema_meta").fetchone()[0] == "4"
    o = db.load_order(1)
    assert o["order"]["customer_name"] == "기존고객" and o["totals"]["total"] == -40_000
    db.close()
