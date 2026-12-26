@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "CBPY=%~dp0.runtime\voice\python"
set "PATH=%CBPY%;%CBPY%\Library\bin;%PATH%"
set "PYTHONHOME="
set "PYTHONPATH="
if not exist "%CBPY%\pythonw.exe" goto missing
if not exist "launch.py" goto missing
start "" "%CBPY%\pythonw.exe" -I -B -X utf8 "%~dp0launch.py"
if errorlevel 1 goto missing
exit /b 0
:missing
echo Please extract the entire ChatBar folder, including .runtime, before starting.
pause
exit /b 1
