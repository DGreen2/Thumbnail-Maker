@echo off
cd /d "%~dp0"
rem window: pick FRC or FTC, the schedule source, the folder to save into, and the event name/date
rem needs the .venv made by setup_thumbnails.bat (run that once on each PC)
if not exist ".venv\Scripts\pythonw.exe" (
    echo The thumbnail maker is not set up on this PC yet.
    echo Run setup_thumbnails.bat first ^(one time^), then open this again.
    echo.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" thumbnail_maker.py
