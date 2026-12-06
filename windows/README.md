# The Dark Tides Launcher (Rust/Tauri Edition)

Native Windows game launcher. Rust backend + HTML/CSS/JS frontend via Tauri 2.
Uses Windows' built-in WebView2 → final EXE is **~5-10 MB** (3-5 MB with UPX).

## What's Inside

- **PRAGMATA-style game detail page** — big cinematic hero banner, 600x900
  capsule on the left, Game Description + 3-screenshot strip + carousel dots,
  Minimum/Recommended Requirements grid, and a Windows-style blue download pill.
- **Proper DepotDownloaderMod integration** — bundled as a Tauri resource
  (ships with the MSI/NSIS build), migrates to `%APPDATA%\TheDarkTides\bin`
  on first run, falls back to downloading the latest release zip from GitHub
  (mirror: GitLab) if the bundled copy is missing.
- **Real progress** — parses DepotDownloaderMod's `PROGRESS:pct:done:total:speed`
  format for live MB/s + downloaded MB + total GB, with a fallback parser for
  upstream DepotDownloader's `23.45% ...` output.
- **Xbox-style install picker** with editions + drive bars + ETA.
- **Spotlight Search** (Ctrl+F) — deep 30px blur overlay.
- **15s sustained speed test** + 6 DNS presets (Cloudflare, Google, Quad9, etc).
- **Library tab** with installed games + "browse files" button.
- **Image overrides** with asset folders for each current game under ui/assets

## Structure

```
thedarktides-rust/
|- Cargo.toml                 # thedarktides-launcher
|- Cargo.lock
|- build.rs
|- build.bat                  # Windows build (outputs portable + MSI)
|- tauri.conf.json            # Window size, resources, bundle config
|- DepotDownloaderMod/        # Bundled DepotDownloaderMod (.NET 9)
|   |- DepotDownloaderMod.exe
|   |- *.dll
|   `- LICENSE
|- icons/
|   `- icon.ico, *.png
|- gen/schemas/               # Tauri capability schemas
|- src/
|   |- main.rs                # Tauri entrypoint + command registration
|   |- appdata.rs             # %APPDATA%\TheDarkTides paths
|   |- github.rs              # games.json / cmds.json / icons sync
|   |- downloader.rs          # DepotDownloaderMod wrapper + progress events
|   |- drives.rs              # Win32 drive enum (GetLogicalDrives)
|   |- ping.rs                # ping + TCP fallback
|   |- speed_test.rs          # 15s sustained Steam CDN benchmark
|   |- system_info.rs         # wmic specs + DNS via netsh
|   `- steam.rs               # Steam poster lookup (library_600x900)
`- ui/
    |- index.html             # Complete UI (styles + JS in one file)
    `- icon.ico
```

## Setup (first time)

1. Install **Rust**: https://rustup.rs
2. Install **Visual Studio Build Tools** with the C++ workload:
   https://visualstudio.microsoft.com/visual-cpp-build-tools/
3. Install **Tauri CLI**: `cargo install tauri-cli --version ^2.0`
4. Install **.NET 9 Desktop Runtime** (DepotDownloaderMod needs it):
   https://dotnet.microsoft.com/en-us/download/dotnet/9.0
5. Replace `icons/icon.ico` with your own 256x256 .ico if you want a custom icon.
6. Run `build.bat`.

First build: ~10-15 min (pulls crates). Rebuild: ~30 sec.

## Build outputs

After `build.bat` completes:

| Path | What it is |
|------|------------|
| `The Dark Tides Launcher.exe` | Standalone EXE (needs DDM next to it) |
| `dist\The Dark Tides Launcher.exe` + `dist\DepotDownloaderMod\` | Portable bundle - ZIP this to distribute |
| `target\release\bundle\msi\*.msi` | MSI installer with bundled DDM as resources |
| `target\release\bundle\nsis\*.exe` | NSIS installer with bundled DDM |

## Data Location

All runtime data lives in `%APPDATA%\TheDarkTides\`:

```
TheDarkTides\
|- bin\DepotDownloaderMod\       Migrated DDM binaries
|- config\
|   |- games.json
|   |- cmds.json                 Depot manifests + keys mapping
|   |- game_data.json            Requirements, descriptions, screenshots
|   |- dlc_data.json
|   |- steam_cache.json          Resolved Steam app-id -> poster URL
|   `- session.json              install_paths per game
|- Manifests\                    Per-game manifest + .key files
|- Icons\                        Mirrored from GitHub repo
`- cache\
```

App data is stored in `%APPDATA%\TheDarkTides\`.

## How Downloads Work

```
User clicks "Download for Windows"
  |
  v
ipStartDownload()  ->  invoke('prepare_game_download', ...)
  |   (Rust) fetches .manifest + .key files from
  |           github.com/ZazaJr24/Game-Files-UpdateR/Manifests/<game>/
  v
invoke('download_game', { gameName, manifestFolder, depots, dest })
  |
  v
find_dd() - checks AppData\bin, portable folder, Tauri resources, parent dirs
  |  (if not found) migrate_bundled_dd_to_appdata()
  |  (if still not found) download_ddm_release() - pulls latest zip from
  |     api.github.com/SteamAutoCracks/DepotDownloaderMod/releases/latest
  v
For each depot:
  DepotDownloaderMod.exe -app <id> -depot <id> -manifest <id>
    -manifestfile <path> -depotkeys <keysfile>
    -dir <dest> -max-downloads 256 -verify-all
  |
  v
Parse stdout lines:
  "PROGRESS:23.45:512.3:2.45:12.1"  ->  emit thedarktides://download/progress
  "  45.67% ..."  (upstream format)  ->  same event with pct only
  |
  v
UI subscribes via listen('thedarktides://download/progress', ...)
and updates the progress bar, pct, speed, size.
```

## Color Palette

- `#2f8cff` Pragmata blue (primary accent, download pill)
- `#7ac6ff` cyan (secondary accent)
- `#f3f7ff` text
- `#8da4c6` muted text
- `#01050c` void background

## Notes on DepotDownloaderMod

- The bundled DDM in `DepotDownloaderMod/` prints `PROGRESS:...` lines -
  this is the Mod version, NOT upstream SteamRE/DepotDownloader. Keep this
  copy or get a newer release from `SteamAutoCracks/DepotDownloaderMod`.
- The Mod requires **.NET 9 Desktop Runtime**. Not shipping it with the
  launcher keeps the EXE small; users install it once from Microsoft.
- If the bundled DDM is missing at runtime, the launcher auto-downloads
  the latest release zip and extracts it into `%APPDATA%\TheDarkTides\bin`.

## Changelog (this edit)

- `src/downloader.rs`: rewrote `find_dd()` with 6 candidate paths; added
  `migrate_bundled_dd_to_appdata()` (bundled copy wins if newer); replaced
  broken raw-file fallback with `download_ddm_release()` using the GitHub
  Releases API + GitLab mirror; added `parse_pct_from_line()` as a secondary
  progress parser for vanilla DepotDownloader output; merged stderr into
  console so DDM errors are visible.
- `Cargo.toml`: added `zip = "2"` (deflate + deflate64) for release extraction.
- `tauri.conf.json`: `bundle.resources` now lists every DDM file so MSI/NSIS
  builds include them.
- `build.bat`: stages a portable `dist/` folder next to the exe, reports
  where MSI/NSIS output lands.
- `ui/index.html`: taller banner (278px), clean solid borders, Windows-icon
  download button, capsule caption populated with game name, hidden the
  "BACKGROUND / Steam header artwork" placeholder text.
