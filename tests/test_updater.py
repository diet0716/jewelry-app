"""자동 업데이트: 가짜 GitHub 서버로 릴리스 확인·내려받기·검증."""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core import updater as U

PAYLOAD = b"MZ fake installer " * 5000


class FakeGitHub(BaseHTTPRequestHandler):
    release = {}
    payload = PAYLOAD
    seen_auth = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeGitHub.seen_auth.append(self.headers.get("Authorization"))
        if self.path.endswith("/releases/latest"):
            body = json.dumps(self.release).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        elif self.path.startswith("/asset/"):
            body = self.payload
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
        else:
            body = b"{}"
            self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), FakeGitHub)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    FakeGitHub.seen_auth = []
    FakeGitHub.payload = PAYLOAD
    FakeGitHub.release = {
        "tag_name": "v1.5.0", "body": "보석 기능 개선", "html_url": "https://example/rel",
        "assets": [
            {"name": "jewelry-portable-1.5.0.zip", "url": base + "/asset/zip", "size": 10},
            {"name": "jewelry-setup-1.5.0.exe", "url": base + "/asset/exe", "size": len(PAYLOAD),
             "digest": "sha256:" + hashlib.sha256(PAYLOAD).hexdigest()},
        ]}
    yield base
    srv.shutdown()


def test_versions():
    assert U.parse_version("v1.4.0") == (1, 4, 0)
    assert U.is_newer("1.10.0", "1.9.9") and not U.is_newer("v1.4.0", "1.4.0")
    with pytest.raises(ValueError):
        U.parse_version("latest")


def test_fetch_and_download(server, tmp_path):
    rel = U.fetch_latest("owner/jewelry-app", api_base=server)
    assert rel.version == "1.5.0" and rel.asset_name == "jewelry-setup-1.5.0.exe" and rel.notes == "보석 기능 개선"
    seen = []
    out = U.download(rel, tmp_path, progress=lambda a, b: seen.append((a, b)))
    assert out.read_bytes() == PAYLOAD and seen[-1] == (len(PAYLOAD), len(PAYLOAD))


def test_corrupted_download_rejected(server, tmp_path):
    rel = U.fetch_latest("owner/jewelry-app", api_base=server)
    FakeGitHub.payload = PAYLOAD[:-1] + b"X"            # 같은 크기, 내용 손상
    with pytest.raises(RuntimeError):
        U.download(rel, tmp_path)
    assert not list(tmp_path.iterdir())                 # 손상 파일은 남기지 않음


def test_token_sent_for_private_repo(server):
    U.fetch_latest("owner/jewelry-app", token="abc", api_base=server)
    assert FakeGitHub.seen_auth[-1] == "Bearer abc"


def test_no_installer_asset(server):
    FakeGitHub.release["assets"] = FakeGitHub.release["assets"][:1]
    assert U.fetch_latest("owner/jewelry-app", api_base=server) is None


def test_bad_repo_name():
    with pytest.raises(ValueError):
        U.fetch_latest("")


def test_installer_command(tmp_path):
    cmd = U.installer_command(tmp_path / "jewelry-setup-1.5.0.exe", tmp_path / "app")
    assert cmd[0] == "powershell" and "/RUNAFTER" in cmd[-1] and "/DIR=" in cmd[-1] and "Start-Sleep" in cmd[-1]
