@echo off
REM ============================================================
REM  Builds DocsityUploader.exe on Windows.
REM  Requires: Python 3.11+ installed from python.org
REM  (tick "Add python.exe to PATH" during install)
REM ============================================================
echo Installing dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERROR: dependency install failed. Is Python installed and on PATH?
    pause
    exit /b 1
)

echo.
echo Building DocsityUploader.exe ...
python -m PyInstaller --onefile --windowed --name DocsityUploader --collect-all playwright run.py
if errorlevel 1 (
    echo.
    echo ERROR: build failed. See the messages above.
    pause
    exit /b 1
)

echo.
echo Done! Your app is:  dist\DocsityUploader.exe
echo Copy that file anywhere and double-click to run it.
pause
