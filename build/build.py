"""Windows 포터블 EXE 빌드: 테스트 → PyInstaller → EXE 자가 점검 → 배포 폴더 정리 → 설치본 zip.

사용: (프로젝트 폴더에서) python build/build.py [--skip-tests] [--installer] [--install | --install-dir=경로]
--installer: Inno Setup(ISCC)으로 설치 프로그램 dist/jewelry-setup-버전.exe 도 만든다(GitHub 자동 빌드에서 사용).
결과: dist/귀금속거래관리/, dist/jewelry-portable-버전.zip (--installer: dist/jewelry-setup-버전.exe)
--install: 만든 프로그램을 D:\귀금속거래관리(D 드라이브가 없으면 C:\귀금속거래관리)에 설치하고
           바탕화면 바로 가기를 만든 뒤 실행한다. 이미 설치된 곳에 있는 데이터(data 등)는 건드리지 않는다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = "귀금속거래관리"
DIST = ROOT / "dist" / APP
sys.path.insert(0, str(ROOT))
from app.version import VERSION  # noqa: E402


def step(msg: str) -> None:
    print(f"\n=== {msg} ===", flush=True)


def run(args: list[str], env: dict | None = None) -> None:
    r = subprocess.run(args, cwd=ROOT, env=env)
    if r.returncode != 0:
        raise SystemExit(f"\n실패: {' '.join(args)}")


KEEP = {"data", "backup", "exports", "settings.json"}     # 설치 위치에 있으면 절대 건드리지 않는 것


def default_install_dir() -> Path:
    if sys.platform == "win32":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW("D:\\") == 3:      # 3 = 고정 디스크(하드/SSD)
            return Path("D:\\") / APP
        return Path("C:\\") / APP
    return Path.home() / APP


def install(target: Path) -> Path:
    """dist 폴더의 프로그램을 target에 설치(덮어쓰기)하고 실행 파일 경로를 돌려준다."""
    target.mkdir(parents=True, exist_ok=True)
    for src in DIST.iterdir():
        if src.name in KEEP:
            continue
        dst = target / src.name
        try:
            if dst.is_dir():
                shutil.rmtree(dst)
            elif dst.exists():
                dst.unlink()
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        except PermissionError:
            raise SystemExit(f"설치 실패: {dst} 를 바꿀 수 없습니다. 프로그램이 실행 중이면 종료하고 다시 실행하세요.")
    exe = target / (APP + (".exe" if sys.platform == "win32" else ""))
    if sys.platform == "win32":
        ps = ("$d=[Environment]::GetFolderPath('Desktop');"
              f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine($d,'{APP}.lnk'));"
              f"$s.TargetPath='{exe}';$s.WorkingDirectory='{target}';$s.Save()")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps])
        print("바탕화면 바로 가기를 만들었습니다." if r.returncode == 0 else
              f"바탕화면 바로 가기를 만들지 못했습니다. {exe} 를 직접 실행하세요.")
    return exe


def main() -> None:
    if sys.platform == "win32" and sys.maxsize <= 2**32:
        raise SystemExit("64비트 Python이 필요합니다. python.org에서 Windows installer (64-bit)를 설치하세요.")

    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1")

    if "--skip-tests" not in sys.argv:
        step("1/5 자동 테스트")
        run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], env)

    step("2/5 EXE 만들기 (몇 분 걸립니다)")
    # GitHub에서 빌드하면: 태그(v버전)와 프로그램 버전이 같은지 확인하고, 자동 업데이트용 저장소 이름을 기록
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ.get("GITHUB_REF_NAME") != f"v{VERSION}":
        raise SystemExit(f"태그 {os.environ.get('GITHUB_REF_NAME')} 와 프로그램 버전 v{VERSION} 이 다릅니다. "
                         "app/version.py를 확인하세요.")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if repo:
        (ROOT / "app" / "build_info.py").write_text(
            '"""빌드 정보. GitHub에서 빌드할 때 build/build.py가 저장소 이름을 채운다(직접 고치지 않아도 됨)."""\n'
            f'UPDATE_REPO = "{repo}"\n', encoding="utf-8")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
         "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build" / "work"),
         str(ROOT / "build" / "jewelry.spec")], dict(os.environ, PYTHONUTF8="1"))

    step("3/5 만든 EXE 자가 점검")
    exe = DIST / (APP + (".exe" if sys.platform == "win32" else ""))
    if not exe.exists():
        raise SystemExit(f"EXE가 없습니다: {exe}")
    subprocess.run([str(exe), "--selftest"], env=env, timeout=180)
    result_file = DIST / "data" / "selftest.txt"
    result = result_file.read_text(encoding="utf-8") if result_file.exists() else "RESULT=없음"
    print(result)
    if "RESULT=OK" not in result:
        raise SystemExit("자가 점검 실패: 위 내용을 확인하세요.")

    step("4/5 배포 폴더 정리")
    for name in ("data", "backup", "exports"):          # 점검하며 만든 데이터는 지우고 빈 상태로
        shutil.rmtree(DIST / name, ignore_errors=True)
    (DIST / "settings.json").unlink(missing_ok=True)
    (DIST / "사용설명서.md").unlink(missing_ok=True)
    for src, name in (("사용설명서.md", "사용설명서.txt"), ("새_PC_설치.md", "새_PC_설치.txt")):
        # 메모장에서 바로 열리도록 .txt(UTF-8 BOM)로
        text = (ROOT / "docs" / src).read_text(encoding="utf-8")
        (DIST / name).write_text(text.replace("\n", "\r\n"), encoding="utf-8-sig", newline="")
    (DIST / "버전.txt").write_text(f"귀금속 거래관리 v{VERSION}\r\n", encoding="utf-8-sig", newline="")
    shutil.rmtree(ROOT / "build" / "work", ignore_errors=True)

    step("5/5 전체 설치본 zip 만들기")
    zip_path = ROOT / "dist" / f"jewelry-portable-{VERSION}.zip"     # GitHub에서 이름이 바뀌지 않도록 영문
    zip_path.unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(DIST.rglob("*")):
            z.write(f, Path(APP) / f.relative_to(DIST))
    with zipfile.ZipFile(zip_path) as z:           # 압축 파일 검사
        bad = z.testzip()
        if bad:
            raise SystemExit(f"설치본 zip 검사 실패: {bad}")
        n = len(z.namelist())
    size_mb = zip_path.stat().st_size / 1024 / 1024
    print(f"{zip_path.name}  ({n:,}개 파일, {size_mb:.0f}MB)")

    if "--installer" in sys.argv:
        step("설치 프로그램 만들기 (Inno Setup)")
        iscc = shutil.which("ISCC") or next((str(p) for p in (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe") if p.exists()),
            None)
        if not iscc:
            raise SystemExit("Inno Setup(ISCC.exe)이 없습니다. GitHub 자동 빌드에서는 자동으로 설치됩니다.")
        run([iscc, f"/DAppVersion={VERSION}", f"/DSourceDir={DIST}", f"/DOutDir={ROOT / 'dist'}",
             str(ROOT / "build" / "installer.iss")])
        print(f"설치 프로그램: dist/jewelry-setup-{VERSION}.exe")

    print(f"\n완료! v{VERSION}\n"
          f"  - 이 PC에서 쓸 폴더: {DIST}\n"
          f"  - 전체 설치본(zip): {zip_path}\n"
          f"새 PC에는 zip을 USB로 옮겨 원하는 곳(예: D:\\)에 압축을 풀고 {APP}.exe를 실행하세요.")
    target = None
    for a in sys.argv:
        if a.startswith("--install-dir="):
            target = Path(a.split("=", 1)[1])
    if target is None and "--install" in sys.argv:
        target = default_install_dir()
    if target is not None:
        step(f"설치: {target}")
        exe = install(target)
        print(f"\n설치 완료! v{VERSION}\n  설치 위치: {target}\n  실행 파일: {exe}")
        if sys.platform == "win32":
            os.startfile(exe)          # 프로그램 실행
        return
    if sys.platform == "win32":
        os.startfile(DIST.parent)      # 탐색기로 결과 폴더 열기


if __name__ == "__main__":
    try:
        main()
    finally:
        # 성공·실패와 상관없이 작업용 폴더는 지운다(그 안의 exe를 실수로 실행하지 않도록)
        shutil.rmtree(ROOT / "build" / "work", ignore_errors=True)
