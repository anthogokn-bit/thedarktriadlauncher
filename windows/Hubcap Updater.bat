@echo off
setlocal
cd /d "%~dp0"
start "" pythonw tools\hubcap_gui.py %*
endlocal
