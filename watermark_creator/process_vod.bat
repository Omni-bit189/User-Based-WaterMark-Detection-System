@echo off
setlocal

if "%~1"=="" (
    echo ===================================================
    echo       VOD Forensic Watermark Processor
    echo ===================================================
    echo Usage: process_vod.bat ^<path_to_video_file^>
    echo.
    echo Example: process_vod.bat C:\Videos\my_movie.mp4
    echo.
    pause
    exit /b
)

echo Initializing Forensic Processor...
echo.

:: Run the python script
python backend/process_vod.py "%~1"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Error: The processing failed.
) else (
    echo.
    echo [!] Processing complete!
)

echo.
pause
