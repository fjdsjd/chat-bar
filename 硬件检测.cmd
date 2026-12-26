@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "CBPY=%~dp0.runtime\voice\python"
set "PATH=%CBPY%;%CBPY%\Library\bin;%PATH%"
set "PYTHONHOME="
set "PYTHONPATH="
chcp 65001 >nul
"%CBPY%\python.exe" -I -B -X utf8 "%~dp0launch.py" --hardware
if errorlevel 1 echo Hardware check failed. Please check the extracted files.
pause
