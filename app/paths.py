"""프로그램 폴더 기준 경로.

EXE로 실행하면 EXE가 있는 폴더, 개발 중에는 프로젝트 폴더가 기준이다.
데이터는 항상 <프로그램 폴더>/data 에 있으므로 폴더째 옮겨도 그대로 쓸 수 있다.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @property
    def data(self) -> Path: return self.root / "data"
    @property
    def db(self) -> Path: return self.data / "jewelry.db"
    @property
    def lock(self) -> Path: return self.data / "jewelry.lock"
    @property
    def backup(self) -> Path: return self.root / "backup"
    @property
    def excel(self) -> Path: return self.root / "exports" / "excel"
    @property
    def pdf(self) -> Path: return self.root / "exports" / "pdf"
    @property
    def jpg(self) -> Path: return self.root / "exports" / "jpg"
    @property
    def settings(self) -> Path: return self.root / "settings.json"

    def ensure(self) -> "AppPaths":
        for d in (self.data, self.backup, self.excel, self.pdf, self.jpg):
            d.mkdir(parents=True, exist_ok=True)
        return self


def app_paths(root: Path | None = None) -> AppPaths:
    return AppPaths(root or base_dir()).ensure()
