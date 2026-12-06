@echo off
setlocal enabledelayedexpansion

REM Immer aus dem Ordner laufen in dem build.bat liegt, damit relative Pfade
REM fuer eingebettete SteamKit2-Dateien stabil bleiben.
cd /d "%~dp0"

REM ===================================================================
REM  The Dark Tides Launcher (Rust/Tauri) - Build Script
REM
REM  Modes:
REM    build.bat        - full ship build (~2-5 min, ~7-8 MB exe)
REM    build.bat fast   - quick iteration build (~30 s rebuild, ~10 MB exe)
REM
REM  SteamKit2 downloader is built before Rust and embedded into the launcher.
REM  Decompressed to %APPDATA% on first download. No DepotDownloader flow.
REM
REM  Setup (first time):
REM    1. Install Rust: https://rustup.rs
REM    2. Install Visual Studio Build Tools (C++ workload)
REM    3. cargo install tauri-cli --version ^2.0
REM ===================================================================

REM Pick build mode from the first positional argument.
set "MODE=ship"
set "PROFILE=release"
set "PROFILE_FLAG=--release"
set "TARGET_DIR=target\release"
set "SKIP_UPX=0"
set "PUBLISH_UPDATE=0"

if /I "%~1"=="publish" (
    set "MODE=ship"
    set "PROFILE=release"
    set "PROFILE_FLAG=--release"
    set "TARGET_DIR=target\release"
    set "SKIP_UPX=0"
    set "PUBLISH_UPDATE=1"
)

if /I "%~1"=="fast"  (
    set "MODE=fast"
    set "PROFILE=release-fast"
    set "PROFILE_FLAG=--profile release-fast"
    set "TARGET_DIR=target\release-fast"
    set "SKIP_UPX=1"
)
if /I "%~1"=="quick" (
    set "MODE=fast"
    set "PROFILE=release-fast"
    set "PROFILE_FLAG=--profile release-fast"
    set "TARGET_DIR=target\release-fast"
    set "SKIP_UPX=1"
)
if /I "%~1"=="dev"   (
    set "MODE=fast"
    set "PROFILE=release-fast"
    set "PROFILE_FLAG=--profile release-fast"
    set "TARGET_DIR=target\release-fast"
    set "SKIP_UPX=1"
)

REM Stash start time so we can print "done in N seconds" at the end.
set "BUILD_START_TIME=%TIME%"

echo.
if "%MODE%"=="fast" (
    echo ===================================================================
    echo  FAST mode  -  release-fast profile, no UPX, parallel codegen
    echo  Expect ~30 s rebuilds. Output is ~10 MB (vs 7-8 MB ship build^).
    echo  Use `build.bat` without args for the full size-optimized build.
    echo ===================================================================
) else (
    echo ===================================================================
    echo  SHIP mode  -  release profile, full LTO + UPX, size-optimized
    echo  First clean build: ~10-15 min. Incremental: ~2-5 min.
    echo  Use `build.bat fast` for quick iteration (~30 s rebuilds^).
    echo ===================================================================
)

echo.
echo [The Dark Tides] Cleaning old artifacts...
if exist "%TARGET_DIR%\thedarktides-launcher.exe" del "%TARGET_DIR%\thedarktides-launcher.exe"
if exist "The Dark Tides Launcher.exe" del "The Dark Tides Launcher.exe"

echo.
echo [The Dark Tides] Building DepotDownloaderMod primary engine...
set "DDM_PROJECT=DepotDownloaderModFork\DepotDownloaderMod-master\DepotDownloader\DepotDownloaderMod.csproj"
if not exist "%DDM_PROJECT%" (
    echo [The Dark Tides] DepotDownloaderMod source is missing: %DDM_PROJECT%
    exit /b 1
)
dotnet build "%DDM_PROJECT%" -c Release
if errorlevel 1 (
    echo [The Dark Tides] DepotDownloaderMod build failed.
    echo   - Install .NET SDK 9 or newer: https://dotnet.microsoft.com/download
    exit /b 1
)
if not exist "DepotDownloaderModFork\DepotDownloaderMod-master\DepotDownloader\bin\Release\net9.0\DepotDownloaderMod.exe" (
    echo [The Dark Tides] DepotDownloaderMod output is incomplete.
    exit /b 1
)
echo [The Dark Tides] DepotDownloaderMod build ready; Cargo will embed it.

REM Optional: detect sccache. If installed, prepend it as the rustc wrapper
REM for HUGE wins on the very first compile of dependencies. Safe no-op if
REM the user doesn't have it.
where sccache >nul 2>&1
if not errorlevel 1 (
    echo [The Dark Tides] sccache detected - using it as rustc wrapper.
    set "RUSTC_WRAPPER=sccache"
)

echo.
echo [The Dark Tides] Building with cargo profile=%PROFILE%...
echo.

cargo build %PROFILE_FLAG%
if errorlevel 1 (
    echo [The Dark Tides] Cargo build failed.
    echo   - Rust installed?         https://rustup.rs
    echo   - VS Build Tools?         https://visualstudio.microsoft.com/visual-cpp-build-tools/
    echo   - Tauri CLI installed?    cargo install tauri-cli --version ^2.0
    pause
    exit /b 1
)

if exist "%TARGET_DIR%\thedarktides-launcher.exe" (
    copy /Y "%TARGET_DIR%\thedarktides-launcher.exe" "The Dark Tides Launcher.exe" >nul
)

if "%SKIP_UPX%"=="0" (
    if exist "upx\upx.exe" (
        echo.
        echo [The Dark Tides] UPX compressing...
        echo [The Dark Tides] Note: UPX may corrupt the embedded DDM payload.
        echo [The Dark Tides] If launch fails after UPX, rebuild without UPX.
        "upx\upx.exe" --best --lzma "The Dark Tides Launcher.exe"
    )
) else (
    echo [The Dark Tides] Skipping UPX (fast mode^).
)

echo.
echo [The Dark Tides] Build started: %BUILD_START_TIME%
echo [The Dark Tides] Build ended  : %TIME%

if exist "The Dark Tides Launcher.exe" (
    echo [The Dark Tides] SUCCESS (%MODE% mode^)
    for /f "tokens=3 delims= " %%V in ('findstr /B "version = " Cargo.toml') do if not defined APP_VERSION set "APP_VERSION=%%~V"
    if defined APP_VERSION (
        copy /Y "The Dark Tides Launcher.exe" "The Dark Tides Launcher v!APP_VERSION!.exe" >nul
        echo [The Dark Tides] Versioned copy: The Dark Tides Launcher v!APP_VERSION!.exe
    )
    for %%I in ("The Dark Tides Launcher.exe") do (
        set /a "SIZE_MB=%%~zI/1024/1024"
        echo [The Dark Tides] Size: %%~zI bytes ^(~!SIZE_MB! MB^)
    )
    echo [The Dark Tides] Output: The Dark Tides Launcher.exe
    if exist "%TARGET_DIR%\bundle\msi" (
        echo [The Dark Tides] MSI installer: .\%TARGET_DIR%\bundle\msi\
    )
    if exist "%TARGET_DIR%\bundle\nsis" (
        echo [The Dark Tides] NSIS installer: .\%TARGET_DIR%\bundle\nsis\
    )
    if "%PUBLISH_UPDATE%"=="1" (
        echo.
        echo [The Dark Tides] Publishing launcher self-update payload...
        python ".\tools\publish_launcher_update.py" --exe ".\The Dark Tides Launcher.exe"
        if errorlevel 1 (
            echo [The Dark Tides] Publish failed.
            pause
            exit /b 1
        )
    )
) else (
    echo [The Dark Tides] FAILED - check output above
)

echo.
if "%~1"=="" pause
endlocal
