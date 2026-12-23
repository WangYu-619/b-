@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo Bilibili UP 372403415 - caption and ASR
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating Python 3.11 virtual environment...
    py -3.11 -m venv .venv
    if errorlevel 1 (
        echo.
        echo Python 3.11 was not found. Install Python 3.11 and enable the py launcher.
        pause
        exit /b 1
    )
)

echo [2/3] Installing/updating dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
)

echo.
echo [3/3] Collecting all uploads. Existing captions first; local ASR for gaps.
echo Chrome must be signed in to Bilibili.
echo.
".venv\Scripts\python.exe" scripts\collect_bilibili_up.py --uid 372403415 --cookies-from-browser chrome --asr-model medium --push

echo.
echo Finished. See data\up_372403415\manifest.csv
pause
