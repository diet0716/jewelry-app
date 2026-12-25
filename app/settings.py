"""settings.json 읽기/쓰기. 파일이 깨져 있으면 기본값으로 시작하고 깨진 파일은 .broken으로 남긴다."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "font_size": 11,
    "backup_keep_days": 30,        # 최근 N일치 백업은 모두 보관
    "backup_keep_months": 24,      # 그보다 오래된 백업은 월별 1개씩 N개월 보관
    "list_hidden_columns": ["deduction", "purity_e4"],
    "list_column_widths": {},
    "window_geometry": None,
    "last_external_backup_dir": "",
    "last_save_dir": "",           # 세이브 파일을 마지막으로 저장한 폴더
    "auto_update_check": True,     # 켤 때 새 버전 확인
    "update_repo": "",             # 비워 두면 빌드할 때 정해진 저장소
    "update_token": "",            # 비공개 저장소일 때만: 읽기 전용 토큰
    "skip_version": "",            # '이 버전 건너뛰기'를 고른 버전
    "store_name": "",              # PDF 영수증 머리글
}


class Settings:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = dict(DEFAULTS)
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except (OSError, ValueError):
                try:
                    self.path.replace(self.path.with_suffix(".json.broken"))
                except OSError:
                    pass

    def __getitem__(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key, value):
        self.data[key] = value

    def save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
