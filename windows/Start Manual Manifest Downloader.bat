@echo off
cd /d "%~dp0"
if exist "%~dp0Tides Build Archive Manager.exe" (
  start "" "%~dp0Tides Build Archive Manager.exe"
  exit /b
)
echo Tides Build Archive Manager.exe was not found.
pause
