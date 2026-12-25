"""귀금속 거래관리 — 프로그램 시작점."""
from __future__ import annotations

import sys
import traceback
from datetime import datetime

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox, QStyleFactory

from app.core import backup as B
from app.core.db import Database
from app.paths import app_paths
from app.settings import Settings
from app.ui.main_window import MainWindow
from app.ui.pdf_export import FONT_FAMILIES
from app.ui.widgets import STYLE, AppContext


def _excepthook(paths):
    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        try:
            with open(paths.data / "error.log", "a", encoding="utf-8") as f:
                f.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}]\n{text}")
        except OSError:
            pass
        QMessageBox.critical(None, "오류", f"예상하지 못한 오류가 났습니다. 입력한 내용은 이미 저장되어 있습니다.\n\n"
                                           f"{value}\n\n자세한 내용: data/error.log")
    return hook


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("귀금속거래관리")
    app.setStyle(QStyleFactory.create("Fusion"))
    paths = app_paths()
    settings = Settings(paths.settings)
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSize(int(settings["font_size"]))
    app.setFont(f)
    app.setStyleSheet(STYLE)

    if sys.platform == "win32":
        # 설치 프로그램이 "실행 중"을 알아채도록(Inno Setup AppMutex). 프로그램이 끝나면 자동으로 풀린다.
        import ctypes
        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "JewelryAppRunningMutex")  # noqa: F841
    lock = QLockFile(str(paths.lock))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.warning(None, "이미 실행 중", "프로그램이 이미 실행 중입니다. 열려 있는 창을 사용하세요.")
        return 1
    try:
        db = Database(paths.db)
    except Exception as e:
        QMessageBox.critical(None, "데이터를 열 수 없음", f"{e}\n\n데이터 위치: {paths.db}")
        return 1
    if db.migrated_backup is not None and "--selftest" not in sys.argv:
        QMessageBox.information(None, "데이터 업그레이드",
                                "새 버전에 맞게 데이터 구조를 업그레이드했습니다. 기존 거래 내용은 그대로입니다.\n\n"
                                f"업그레이드 전 데이터는 따로 보관했습니다:\n{db.migrated_backup}")
    if not db.integrity_ok():
        QMessageBox.critical(None, "데이터 검사 실패", "데이터 파일에 문제가 있습니다. '파일 → 백업에서 복원'으로 "
                                                    "최근 백업을 복원하세요.")
    try:
        B.daily_backup_if_needed(db, paths.backup)
    except Exception as e:
        QMessageBox.warning(None, "백업 실패", f"오늘 자동 백업을 하지 못했습니다: {e}")

    ctx = AppContext(db, paths, settings)
    sys.excepthook = _excepthook(paths)
    win = MainWindow(ctx)
    win.show()
    if "--selftest" in sys.argv:
        # 자동 점검: 창을 띄우고 DB·백업·PDF가 되는지 확인한 뒤 스스로 종료한다.
        from PySide6.QtCore import QTimer

        def selftest():
            lines = []
            try:
                lines.append(f"db={paths.db}")
                lines.append(f"integrity={db.integrity_ok()}")
                lines.append(f"backup={B.make_backup(db, paths.backup, 'manual').name}")
                lines.append(f"pdf={win.list_view.export_pdf()}")
                from app.ui.jpg_export import export_orders_jpg     # JPG 이미지 모듈이 EXE에 들어갔는지 확인
                cid = db.create_customer("자가점검")
                oid = db.create_order(cid)
                jpg = export_orders_jpg(db.list_rows(), paths.data / "selftest_jpg")
                db.delete_order(oid)
                lines.append(f"jpg={jpg[0].name}")
                lines.append("RESULT=OK")
            except Exception as e:      # noqa: BLE001
                lines.append(f"RESULT=FAIL {e!r}")
            (paths.data / "selftest.txt").write_text("\n".join(lines), encoding="utf-8")
            win.close()
        QTimer.singleShot(300, selftest)
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
