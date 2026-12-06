@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

REM ===================================================================
REM  make_source_zip.bat - schlankes Quellcode-Archiv
REM
REM  Packt NUR den Quellcode (Rust / UI / C#-Tools / Config). KEINE
REM  Build-Artefakte (target, obj, bin\Release), keine Backups, keine
REM  Manifeste/Daten, keine .exe/.zip/.7z. Ergebnis ist klein (wie
REM  frueher), ideal zum Teilen oder Sichern.
REM
REM  Aufruf:  make_source_zip.bat
REM  Ausgabe: TheDarkTides-Source.zip im Projektordner
REM ===================================================================

set "OUT=TheDarkTides-Source.zip"
if exist "%OUT%" del "%OUT%"

where tar >nul 2>&1
if errorlevel 1 (
  echo [TDT] FEHLER: 'tar' nicht gefunden. Windows 10/11 haben es normalerweise
  echo      unter C:\Windows\System32\tar.exe. Bitte Windows aktualisieren.
  pause
  exit /b 1
)

echo [TDT] Erstelle schlankes Quellcode-Archiv: %OUT%

tar -a -c -f "%OUT%" ^
  --exclude=*/target/* ^
  --exclude=*/obj/* ^
  --exclude=*/bin/Release/* ^
  --exclude=*/bin/Debug/* ^
  --exclude=tools/Manifests/* ^
  --exclude=*/__pycache__/* ^
  --exclude=*.zip ^
  --exclude=*.7z ^
  --exclude=*.exe ^
  --exclude=*.pdb ^
  --exclude=*.bak ^
  --exclude=*.bak-* ^
  --exclude=*gu_github_pusher.py ^
  --exclude=*pusher_*.log ^
  src ui capabilities icons tools ^
  Cargo.toml Cargo.lock build.rs build.bat tauri.conf.json landing.html README.md NuGet.local.config

if errorlevel 1 (
  echo [TDT] FEHLER beim Packen.
  pause
  exit /b 1
)

for %%I in ("%OUT%") do (
  set /a "SIZE_MB=%%~zI/1024/1024"
  echo [TDT] Fertig: %OUT%  ^(~!SIZE_MB! MB^)
)
echo [TDT] Inhalt: src, ui, tools, C#-Quellen, Config - ohne target/obj/bin/Backups.

if "%~1"=="" pause
endlocal
