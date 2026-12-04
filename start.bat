@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo Error: Python is not installed or not on PATH.
    pause
    exit /b 1
)

python -c "import fastapi, uvicorn, yt_dlp" >nul 2>&1
if errorlevel 1 (
    echo Installing required Python dependencies...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Failed to install dependencies.
        pause
        exit /b 1
    )
)

echo.
echo Starting YouTube to MP3 at http://127.0.0.1:8000
echo Press Ctrl+C in this window to stop the server.
echo.

start /b "" cmd /c "ping -n 3 127.0.0.1 >nul && start http://127.0.0.1:8000"
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
