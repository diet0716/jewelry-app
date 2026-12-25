@echo off
rem Jewelry app - Windows portable build
rem Needs 64-bit Python 3.10 ~ 3.13 (3.12 recommended) and internet for the first run.
setlocal EnableDelayedExpansion
cd /d "%~dp0.."

echo Checking Python...
set "PY="
call :try "py -3.12"
if not defined PY call :try "py -3.13"
if not defined PY call :try "py -3.11"
if not defined PY call :try "python"

if not defined PY (
  where py >nul 2>nul
  if !errorlevel! equ 0 (
    echo.
    echo Python 3.12 is not installed yet. Installing it now: py install 3.12
    echo If you are asked a question, type y and press Enter.
    echo.
    py install 3.12
    call :try "py -3.12"
  )
)

if not defined PY (
  echo.
  echo [ERROR] Could not find 64-bit Python 3.10 ~ 3.13.
  echo         Open a command window and run:  winget install -e --id Python.Python.3.12
  echo         or install "Python 3.12 Windows installer 64-bit" from python.org
  echo         and check "Add python.exe to PATH". Then run this file again.
  pause
  exit /b 1
)
echo Using: !PY!

rem Remove an old, broken or wrong-version virtual environment
if exist ".venv" (
  set "PYMAIN=!PY!"
  set "PY="
  call :try ".venv\Scripts\python.exe"
  if not defined PY (
    echo Removing old .venv ...
    rmdir /s /q ".venv"
  )
  set "PY=!PYMAIN!"
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  !PY! -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Could not create the virtual environment.
  goto :error
)

echo Installing packages (first time takes a few minutes)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
if errorlevel 1 goto :error

".venv\Scripts\python.exe" build\build.py %*
if errorlevel 1 goto :error

echo.
echo DONE. Result folder: dist
pause
exit /b 0

:error
echo.
echo [ERROR] Build failed. Please send a screenshot of this window.
pause
exit /b 1

rem ---- :try "command" -> sets PY if it runs 64-bit Python 3.10 ~ 3.13 ----
:try
for /f "tokens=1,2" %%a in ('%~1 -c "import sys,struct;print(sys.version_info[0]*100+sys.version_info[1],struct.calcsize(chr(80))*8)" 2^>nul ^<nul') do (
  if "%%b"=="64" if %%a GEQ 310 if %%a LEQ 313 set "PY=%~1"
)
exit /b 0
