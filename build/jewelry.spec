# PyInstaller 설정: onedir(폴더형) 포터블 빌드
# 사용: pyinstaller --noconfirm build/jewelry.spec   (프로젝트 폴더에서 실행)
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
APP_NAME = "귀금속거래관리"

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "app", "core", "schema.sql"), os.path.join("app", "core")),
           (os.path.join(ROOT, "app", "core", "views.sql"), os.path.join("app", "core"))],
    hiddenimports=["openpyxl"],
    excludes=["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtNetwork"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=APP_NAME, console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)
