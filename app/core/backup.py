"""백업 · 보관 정리 · 복원.

- 백업 파일 이름: jewelry_YYYYMMDD_HHMMSS_<이유>.db  (이유: daily / exit / manual / before-restore)
- 하루 첫 실행 시 1회, 종료 시 1회, 사용자가 원할 때 수동 백업
- 보관: 최근 keep_days일치는 모두, 그보다 오래된 것은 월별로 가장 마지막 1개씩 keep_months개월
- 복원: 백업 파일 무결성 검사 → 현재 DB를 먼저 백업 → SQLite 백업 기능으로 덮어쓰기
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from .db import Database

NAME_RE = re.compile(r"^jewelry_(\d{8})_(\d{6})_([a-z-]+)(?:_\d+)?\.db$")


def backup_name(reason: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"jewelry_{now:%Y%m%d_%H%M%S}_{reason}.db"


def list_backups(folder: Path) -> list[tuple[datetime, str, Path]]:
    """(시각, 이유, 경로) 목록, 최신순."""
    out = []
    if folder.exists():
        for p in folder.iterdir():
            m = NAME_RE.match(p.name)
            if m:
                out.append((datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S"), m[3], p))
    return sorted(out, reverse=True)


def make_backup(db: Database, folder: Path, reason: str, now: datetime | None = None) -> Path:
    dest = Path(folder) / backup_name(reason, now)
    n = 1
    while dest.exists():                       # 같은 초에 두 번 → 이름 겹침 방지
        dest = dest.with_name(dest.stem + f"_{n}.db")
        n += 1
    return db.backup_to(dest)


def daily_backup_if_needed(db: Database, folder: Path, today: date | None = None) -> Path | None:
    today = today or date.today()
    if any(ts.date() == today for ts, _, _ in list_backups(folder)):
        return None
    return make_backup(db, folder, "daily")


def prune(folder: Path, keep_days: int = 30, keep_months: int = 24, today: date | None = None) -> list[Path]:
    """보관 정책에 따라 오래된 백업을 지우고 지운 목록을 돌려준다."""
    today = today or date.today()
    recent_from = today - timedelta(days=keep_days - 1)
    month_keys: dict[str, Path] = {}
    removed = []
    for ts, _, p in list_backups(folder):      # 최신순이므로 월별 첫 번째가 그 달의 마지막 백업
        if ts.date() >= recent_from:
            continue
        key = f"{ts:%Y-%m}"
        if key not in month_keys and len(month_keys) < keep_months:
            month_keys[key] = p
            continue
        p.unlink(missing_ok=True)
        removed.append(p)
    return removed


SAVE_EXT = ".jdb"     # 세이브 파일(귀금속 거래 데이터) 확장자. 내용은 SQLite DB와 같다.


def save_name(now: datetime | None = None) -> str:
    return f"거래데이터_{(now or datetime.now()):%Y%m%d_%H%M%S}{SAVE_EXT}"


def save_data_file(db: Database, dest: Path) -> Path:
    """현재 데이터 전체(고객·주문·보석·기본값·변경 기록)를 세이브 파일 하나로 저장. 무결성 검사 후 확정."""
    dest = Path(dest)
    if dest.suffix.lower() not in (SAVE_EXT, ".db"):
        dest = dest.with_name(dest.name + SAVE_EXT)
    return db.backup_to(dest)


def check_file(path: Path) -> tuple[bool, str]:
    """백업 파일이 이 프로그램의 정상 DB인지 검사."""
    try:
        con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                return False, f"파일이 손상되었습니다: {ok}"
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"customers", "orders", "order_items"} <= tables:
                return False, "이 프로그램의 백업 파일이 아닙니다."
            n = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            return True, f"정상 (주문 {n:,}건)"
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        return False, f"DB 파일이 아닙니다: {e}"


def restore(db_path: Path, backup_file: Path, backup_folder: Path) -> Path:
    """백업으로 되돌린다. 호출 전에 열려 있는 Database를 닫아야 한다.
    되돌리기 직전의 현재 DB는 before-restore 백업으로 남기고 그 경로를 돌려준다."""
    ok, msg = check_file(backup_file)
    if not ok:
        raise ValueError(msg)
    cur = Database(db_path)
    try:
        safety = make_backup(cur, backup_folder, "before-restore")
    finally:
        cur.close()
    src = sqlite3.connect(f"file:{Path(backup_file).as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(db_path)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("복원 후 무결성 검사 실패")
    finally:
        src.close()
        dst.close()
    return safety
