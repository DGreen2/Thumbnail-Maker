@echo off
rem One-time setup for the FIRST Thumbnail Maker on a new PC. Run from this folder (without any old .venv).
cd /d "%~dp0"
echo === FIRST Thumbnail Maker setup ===

rem Python 3.12 is what the uploader uses; fall back to whatever "python" is.
set "PY=py -3.12"
%PY% --version >nul 2>nul || set "PY=python"
%PY% --version >nul 2>nul || (echo Python 3.12 or newer is required: https://www.python.org/downloads/ & pause & exit /b 1)

if not exist .venv\Scripts\python.exe (
  echo Creating .venv ...
  %PY% -m venv .venv || (pause & exit /b 1)
)

echo Installing packages ...
.venv\Scripts\python.exe -m pip install -r requirements.txt && goto pkgsok
echo Normal install failed (SSL-inspecting network?). Retrying with the Windows certificate store ...
.venv\Scripts\python.exe make_ca_bundle.py "%TEMP%\windows-ca.pem" || goto pkgfail
.venv\Scripts\python.exe -m pip install --cert "%TEMP%\windows-ca.pem" -r requirements.txt && goto pkgsok
:pkgfail
echo.
echo Package install failed. Try a different network (e.g. a phone hotspot).
pause & exit /b 1
:pkgsok

echo.
echo Setup done. Now double-click "Make Thumbnails.bat" to open the thumbnail maker.
pause
