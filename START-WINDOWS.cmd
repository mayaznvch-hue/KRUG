@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "ENV_DIR=%LOCALAPPDATA%\KRUG\venv"
if exist "%ENV_DIR%\Scripts\python.exe" goto dependencies

py -3.12 -V >nul 2>nul
if not errorlevel 1 (
    py -3.12 -m venv "%ENV_DIR%"
    goto dependencies
)
py -3.13 -V >nul 2>nul
if not errorlevel 1 (
    py -3.13 -m venv "%ENV_DIR%"
    goto dependencies
)
python -c "import sys; sys.exit(sys.version_info[:2] not in ((3, 12), (3, 13)))" >nul 2>nul
if not errorlevel 1 (
    python -m venv "%ENV_DIR%"
    goto dependencies
)
echo Install 64-bit Python 3.12 or 3.13 from https://www.python.org/downloads/windows/
pause
exit /b 1

:dependencies
if not exist "%ENV_DIR%\Scripts\python.exe" goto failed
"%ENV_DIR%\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
"%ENV_DIR%\Scripts\python.exe" run_windows.py %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo Could not launch KRUG. Check the message above.
pause
exit /b 1
