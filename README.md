# 귀금속 거래관리 (Windows 포터블)

귀금속 매장의 고객 거래(주문·제품·매입·입금)를 관리하는 오프라인 프로그램입니다.
Python 3.12 · PySide6 · SQLite · PyInstaller(onedir).

- 사용 설명서: [docs/사용설명서.md](docs/사용설명서.md)
- 상세 설계서: [docs/설계서.md](docs/설계서.md)

## 개발 환경에서 실행
```
pip install -r requirements-dev.txt
python main.py
```

## 테스트
```
QT_QPA_PLATFORM=offscreen python -m pytest -q
```

## Windows 설치 파일
- GitHub: `main`에 올리면 Actions가 테스트 → 빌드 → 설치 프로그램(`jewelry-setup-버전.exe`) → 설치·업데이트·제거 시험을 하고, `v버전` 태그를 올리면 릴리스를 만든다. 사용법: [docs/GitHub_사용법.md](docs/GitHub_사용법.md)
- 새 버전 배포: `app/version.py`의 VERSION을 올리고 `docs/release_notes/v버전.md` 작성 → 커밋 → main에 push → GitHub 웹에서 릴리스(새 태그 `v버전`) 생성 → Actions가 설치 파일을 릴리스에 첨부

## Windows EXE 만들기(직접)
- 새 PC 설치(한 번에): 맨 위 `설치하기.bat` 더블클릭 → 프로그램을 만들어 `D:\귀금속거래관리`(없으면 C:)에 설치하고 바탕화면 바로 가기 생성. 자세한 순서: [docs/새_PC_설치.md](docs/새_PC_설치.md)
- 빌드만: `build\build_windows.bat` → `dist\귀금속거래관리\`, `dist\jewelry-portable-버전.zip`
- GitHub: `main`에 push하면 `.github/workflows/build-windows.yml`이 Windows에서 테스트 → 빌드 → EXE 자가 점검(`--selftest`)을 하고
  `jewelry-portable-windows` 결과물을 올립니다.

## 폴더 구조
```
main.py                  시작점 (--selftest: 자동 점검 후 종료)
app/paths.py             EXE 폴더 기준 경로 (data/ backup/ exports/ settings.json)
app/settings.py          settings.json
app/core/pricing.py      금액 계산 규칙(정수 연산)
app/core/schema.sql      DB 스키마·계산 뷰
app/core/db.py           저장소: 칸 단위 즉시 저장, 트랜잭션, 변경 기록
app/core/backup.py       백업·보관 정리·복원
app/core/excel_export.py 엑셀 내보내기
app/ui/                  화면(거래 목록, 주문 영수증, 메인 창), PDF 출력
tests/                   자동 테스트
build/                   PyInstaller 설정, Windows 빌드 스크립트
```
