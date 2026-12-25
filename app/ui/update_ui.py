"""자동 업데이트 화면 쪽: 뒤에서 확인·내려받기(화면 멈춤 없음), 설치 파일 실행 후 프로그램 종료."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from app import build_info
from app.core import updater as U
from app.version import VERSION


class UpdateManager(QObject):
    found = Signal(object)          # Release
    up_to_date = Signal()
    check_failed = Signal(str)
    progress = Signal(int, int)
    downloaded = Signal(object)     # Path
    download_failed = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.manual = False
        self.found.connect(self._on_found)
        self.up_to_date.connect(self._on_up_to_date)
        self.check_failed.connect(self._on_check_failed)
        self.downloaded.connect(self._on_downloaded)
        self.download_failed.connect(self._on_download_failed)
        self._dlg: QProgressDialog | None = None

    # ---------- 설정 ----------
    @property
    def settings(self):
        return self.win.ctx.settings

    def repo(self) -> str:
        return (self.settings["update_repo"] or build_info.UPDATE_REPO or "").strip()

    def token(self) -> str | None:
        return (self.settings["update_token"] or "").strip() or None

    # ---------- 확인 ----------
    def check(self, manual: bool = False):
        self.manual = manual
        if not self.repo():
            if manual:
                QMessageBox.information(self.win, "업데이트 확인",
                                        "업데이트를 받을 GitHub 저장소가 정해지지 않았습니다.\n"
                                        "GitHub에서 만든 설치 파일로 설치하면 자동으로 정해집니다.")
            return

        def work():
            try:
                rel = U.fetch_latest(self.repo(), self.token())
            except Exception as e:      # 인터넷 끊김 등
                self.check_failed.emit(str(e))
                return
            if rel and U.is_newer(rel.version, VERSION):
                self.found.emit(rel)
            else:
                self.up_to_date.emit()
        threading.Thread(target=work, daemon=True).start()

    def _on_up_to_date(self):
        self.win.statusBar().showMessage(f"최신 버전입니다 (v{VERSION})", 5000)
        if self.manual:
            QMessageBox.information(self.win, "업데이트 확인", f"지금 쓰는 v{VERSION}이 최신 버전입니다.")

    def _on_check_failed(self, msg: str):
        if self.manual:
            QMessageBox.warning(self.win, "업데이트 확인", f"업데이트를 확인하지 못했습니다(인터넷 연결 확인).\n{msg}")

    def _on_found(self, rel: U.Release):
        if not self.manual and self.settings["skip_version"] == rel.version:
            return
        box = QMessageBox(self.win)
        box.setWindowTitle("새 버전")
        notes = (rel.notes or "").strip()
        box.setText(f"새 버전 v{rel.version}이 있습니다. (지금 v{VERSION})\n\n"
                    + (f"바뀐 점:\n{notes[:800]}\n\n" if notes else "")
                    + "지금 업데이트할까요?\n프로그램이 닫히고 설치가 끝나면 다시 열립니다. 데이터는 그대로 유지됩니다.")
        b_now = box.addButton("지금 업데이트", QMessageBox.AcceptRole)
        box.addButton("나중에", QMessageBox.RejectRole)
        b_skip = box.addButton("이 버전 건너뛰기", QMessageBox.DestructiveRole)
        box.exec()
        if box.clickedButton() is b_skip:
            self.settings["skip_version"] = rel.version
            self.settings.save()
        elif box.clickedButton() is b_now:
            self.start_download(rel)

    # ---------- 내려받기 ----------
    def start_download(self, rel: U.Release):
        if not self.win.receipt_view.maybe_save():
            return
        self._dlg = QProgressDialog("새 버전을 내려받는 중…", "취소", 0, max(rel.size, 1), self.win)
        self._dlg.setWindowTitle("업데이트")
        self._dlg.setWindowModality(Qt.WindowModal)
        self._dlg.setMinimumDuration(0)
        self._cancel = False
        self._dlg.canceled.connect(lambda: setattr(self, "_cancel", True))
        self.progress.connect(lambda a, b: self._dlg and self._dlg.setValue(min(a, self._dlg.maximum())))
        dest = Path(tempfile.gettempdir()) / "jewelry-update"

        def work():
            try:
                def prog(a, b):
                    if self._cancel:
                        raise RuntimeError("취소했습니다.")
                    self.progress.emit(a, b)
                path = U.download(rel, dest, self.token(), prog)
            except Exception as e:
                self.download_failed.emit(str(e))
                return
            self.downloaded.emit(path)
        threading.Thread(target=work, daemon=True).start()

    def _on_download_failed(self, msg: str):
        if self._dlg:
            self._dlg.close()
        QMessageBox.warning(self.win, "업데이트", f"내려받지 못했습니다. 프로그램은 그대로입니다.\n{msg}")

    def _on_downloaded(self, path: Path):
        if self._dlg:
            self._dlg.close()
        app_dir = self.win.ctx.paths.root
        if sys.platform != "win32":
            QMessageBox.information(self.win, "업데이트", f"내려받았습니다: {path}\n(설치는 Windows에서만 자동 실행)")
            return
        flags = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(U.installer_command(path, app_dir), creationflags=flags, close_fds=True)
        QTimer.singleShot(0, self.win.close)  # 종료 백업 후 닫힘 → 3초 뒤 설치 → 설치 끝나면 다시 실행
