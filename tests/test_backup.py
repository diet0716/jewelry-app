from datetime import date, datetime

import pytest

from app.core import backup as B
from app.core import pricing as P
from app.core.db import Database
from app.paths import app_paths
from app.settings import Settings


def test_paths_and_settings(tmp_path):
    ap = app_paths(tmp_path)
    assert ap.db == tmp_path / "data" / "jewelry.db" and ap.pdf.is_dir() and ap.backup.is_dir()
    s = Settings(ap.settings)
    s["font_size"] = 13
    s.save()
    assert Settings(ap.settings)["font_size"] == 13
    ap.settings.write_text("{깨진", encoding="utf-8")
    assert Settings(ap.settings)["font_size"] == 11          # 깨진 파일 → 기본값
    assert (tmp_path / "settings.json.broken").exists()


def test_daily_backup_once_per_day(tmp_path):
    db = Database(tmp_path / "j.db")
    assert B.daily_backup_if_needed(db, tmp_path / "bk") is not None
    assert B.daily_backup_if_needed(db, tmp_path / "bk") is None
    B.make_backup(db, tmp_path / "bk", "manual")
    B.make_backup(db, tmp_path / "bk", "manual")             # 같은 초에도 이름 안 겹침
    assert len(B.list_backups(tmp_path / "bk")) == 3
    db.close()


def test_prune_policy(tmp_path):
    folder = tmp_path / "bk"
    folder.mkdir()
    def touch(ts):
        (folder / B.backup_name("daily", ts)).write_bytes(b"")
    for d in range(1, 31):                       # 2026-11 매일
        touch(datetime(2026, 11, min(d, 11), 9) if d <= 11 else datetime(2026, 10, d, 9))
    touch(datetime(2026, 9, 1, 9)); touch(datetime(2026, 9, 30, 18))
    touch(datetime(2025, 1, 5, 9))
    removed = B.prune(folder, keep_days=30, keep_months=2, today=date(2026, 11, 11))
    left = {p.name[8:16] for _, _, p in B.list_backups(folder)}
    assert "20260930" in left and "20260901" not in left      # 9월은 마지막 것만
    assert "20250105" not in left                             # 보관 개월 수 초과
    assert all(n >= "20261013" or n == "20260930" or n.startswith("202610") for n in left)
    assert removed


def test_restore(tmp_path):
    ap = app_paths(tmp_path)
    db = Database(ap.db)
    cid = db.create_customer("김철수")
    oid = db.create_order(cid, "2026-11-11", 500_000)
    iid = db.add_item(oid, P.SALE, "18K")
    db.update_item(iid, "gold_weight_mg", 3750)
    bk = B.make_backup(db, ap.backup, "manual")
    db.delete_order(oid)                                      # 실수로 삭제
    db.close()
    ok, msg = B.check_file(bk)
    assert ok and "1건" in msg
    safety = B.restore(ap.db, bk, ap.backup)
    db = Database(ap.db)
    assert db.load_order(oid)["totals"]["total"] == 415_000
    db.close()
    s = Database(safety)                                      # 되돌리기 전 상태도 남아 있음
    assert s.list_orders() == []
    s.close()


def test_restore_rejects_bad_file(tmp_path):
    ap = app_paths(tmp_path)
    Database(ap.db).close()
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a db" * 100)
    with pytest.raises(ValueError):
        B.restore(ap.db, bad, ap.backup)


def test_newer_db_rejected(tmp_path):
    db = Database(tmp_path / "j.db")
    db.conn.execute("UPDATE schema_meta SET value='99' WHERE key='schema_version'")
    db.close()
    with pytest.raises(RuntimeError):
        Database(tmp_path / "j.db")


def test_save_data_file_and_load(tmp_path):
    ap = app_paths(tmp_path / "pc")
    db = Database(ap.db)
    cid = db.create_customer("세이브손님")
    oid = db.create_order(cid, "2026-12-25", 500_000)
    out = B.save_data_file(db, tmp_path / "usb" / "내데이터")          # 확장자 없으면 .jdb 붙임
    assert out.name == "내데이터.jdb" and B.check_file(out)[0]
    assert B.save_name(datetime(2026, 12, 25, 9, 5, 7)) == "거래데이터_20261225_090507.jdb"
    db.delete_order(oid)
    db.close()
    B.restore(ap.db, out, ap.backup)                                   # 불러오기
    db = Database(ap.db)
    assert [o["customer_name"] for o in db.list_orders()] == ["세이브손님"]
    db.close()
