"""자동 업데이트: GitHub 릴리스에서 새 버전 설치 파일을 찾아 내려받는다.

- 릴리스 태그: v1.4.0 처럼 'v' + 버전
- 설치 파일 이름: jewelry-setup-1.4.0.exe (GitHub에서 한글 파일 이름이 바뀌지 않도록 영문)
- 내려받은 파일은 크기와 SHA-256(GitHub가 제공하면)으로 확인한 뒤에만 실행한다.
- 저장소가 비공개라면 읽기 전용 토큰(settings.json의 update_token)이 필요하다.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

API_BASE = "https://api.github.com"
ASSET_RE = re.compile(r"^jewelry-setup-(\d+\.\d+\.\d+)\.exe$")
TIMEOUT = 20


def parse_version(text: str) -> tuple[int, int, int]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    if not m:
        raise ValueError(f"버전 형식이 아닙니다: {text!r}")
    return int(m[1]), int(m[2]), int(m[3])


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


@dataclass
class Release:
    version: str
    tag: str
    notes: str
    page_url: str
    asset_name: str
    asset_url: str          # API 주소(내려받을 때 Accept: application/octet-stream)
    size: int
    sha256: str | None


def _request(url: str, token: str | None, accept: str) -> urllib.request.Request:
    headers = {"Accept": accept, "User-Agent": "jewelry-app-updater", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def fetch_latest(repo: str, token: str | None = None, api_base: str = API_BASE) -> Release | None:
    """가장 최근 릴리스(초안·시험판 제외)를 읽는다. 설치 파일이 없으면 None."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        raise ValueError("업데이트 저장소 이름이 비어 있거나 올바르지 않습니다(예: 아이디/저장소).")
    req = _request(f"{api_base}/repos/{repo}/releases/latest", token, "application/vnd.github+json")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8"))
    for a in data.get("assets", []):
        m = ASSET_RE.match(a.get("name", ""))
        if m:
            digest = a.get("digest") or ""
            return Release(version=m[1], tag=data.get("tag_name", ""), notes=data.get("body") or "",
                           page_url=data.get("html_url", ""), asset_name=a["name"], asset_url=a["url"],
                           size=int(a.get("size") or 0),
                           sha256=digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None)
    return None


def download(rel: Release, dest_dir: Path, token: str | None = None,
             progress: Callable[[int, int], None] | None = None) -> Path:
    """설치 파일을 내려받고 크기·SHA-256을 확인한다. 맞지 않으면 파일을 지우고 오류."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / rel.asset_name
    part = dest.with_suffix(".part")
    h = hashlib.sha256()
    got = 0
    req = _request(rel.asset_url, token, "application/octet-stream")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as f:
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress:
                progress(got, rel.size)
    try:
        if rel.size and got != rel.size:
            raise RuntimeError(f"내려받은 크기가 다릅니다({got:,} / {rel.size:,} 바이트). 다시 시도하세요.")
        if rel.sha256 and h.hexdigest() != rel.sha256:
            raise RuntimeError("내려받은 파일이 손상되었습니다(검증값 불일치). 다시 시도하세요.")
    except RuntimeError:
        part.unlink(missing_ok=True)
        raise
    part.replace(dest)
    return dest


def installer_command(installer: Path, app_dir: Path) -> list[str]:
    """프로그램이 닫힌 뒤(3초 후) 설치 파일을 같은 폴더로 조용히 실행하고, 끝나면 프로그램을 다시 연다."""
    args = f"'/SILENT','/SUPPRESSMSGBOXES','/NORESTART','/RUNAFTER','/DIR=\"{app_dir}\"'"
    ps = f"Start-Sleep -Seconds 3; Start-Process -FilePath '{installer}' -ArgumentList {args}"
    return ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-Command", ps]
