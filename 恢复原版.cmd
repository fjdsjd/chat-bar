@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "CBPY=%~dp0.runtime\voice\python"
set "PATH=%CBPY%;%CBPY%\Library\bin;%PATH%"
set "PYTHONHOME="
set "PYTHONPATH="
if not exist "%CBPY%\pythonw.exe" goto missing
if not exist "launch.py" goto missing
chcp 65001 >nul
"%CBPY%\python.exe" -I -B -X utf8 "%~dp0launch.py" --recover
if errorlevel 1 (
  echo Recovery did not finish. Close the game and retry. Keep this folder.
  pause
  exit /b 1
)
echo OK. The original save is active.
pause
exit /b 0
:missing
echo Please extract the entire ChatBar folder, including .runtime, before starting.
pause
exit /b 1
