# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Build Commands

### Windows
```bash
cd windows
cargo tauri build              # Full release build (~5-8 MB exe)
cargo check                    # Type-check only (fastest feedback loop)
cargo build                    # Debug build
build.bat                      # Full ship build with DDM compression
build.bat fast                 # Quick iteration (~30s rebuild, ~10 MB exe)
```

### Linux
```bash
cd linux
./build.sh                     # Optimized ship build (~7 MB binary)
./build.sh fast                # Fast iteration
cargo tauri build --bundles appimage,deb
```

There are no tests. Validation is done via `cargo check` and manual testing.

## Architecture

**Tauri 2 desktop app**: Rust backend (`windows/src/`) + single-file vanilla JS frontend (`windows/ui/index.html`). Communication via `tauri::command` handlers invoked from JS with `window.__TAURI__.core.invoke()`.

### Dual Download Engine

Two engines download games from Steam's CDN. The native engine is default; DDM is the fallback.

1. **Native Rust engine** (`native_engine/`): Pure Rust — anonymous Steam CM login, manifest fetch, CDN chunk download with AES-256-CBC decryption + LZMA/Zstd decompression + Adler32 verification. No external processes.
2. **DepotDownloaderMod (DDM)**: External .NET 9 process, embedded via `include_bytes!` as zstd-compressed blobs. Extracted at runtime. Toggle with `TDT_ENGINE=legacy`.

### Key-Only Mode

Downloads use ONLY depot decryption keys (`.key`/`.lua` files). No `.manifest` files are fetched from GitHub. The download engine fetches the current manifest directly from Steam CM at download time, guaranteeing the latest version.

### Steam CM Protocol (`steam_cm.rs`)

Anonymous TCP connection to Steam Connection Manager servers (port 27017). Handles RSA key exchange, protobuf-like message framing, PICS product info queries, and manifest request tokens. 13 hardcoded fallback servers with retry logic.

### Download Flow

1. `openInstallChoice()` (JS) → auto-selects "latest", opens wizard at depot selection (step 2)
2. `prepare_game_download` (Rust) → fetches only `.key`/`.lua` from GitHub
3. `download_game` → native engine tries Steam CM for manifest → if CM fails, returns `FALLBACK_TO_LEGACY:` sentinel → falls through to DDM engine
4. JS retry loop: up to 24 attempts with exponential backoff for transient errors

### Frontend

`windows/ui/index.html` is a single ~21K-line file containing all HTML, CSS, and JS. iOS 26 Liquid Glass design language. Key functions:
- `prepareDownloadForGame()` — builds DepotSpec objects, clears manifest/mf for latest mode
- `ipStartDownload()` — orchestrates the download with retry loop
- `openInstallChoice()` — install wizard entry point
- `renderPublicVersions()` — version list rendering

### build.rs

Runs at compile time:
1. `tauri_build::build()` — standard Tauri asset bundling
2. `compress_ddm_files()` — zstd-compresses DDM .NET binaries for embedding. Creates empty stubs if source not present (DDM downloaded from GitHub at runtime instead).
3. `stub_steamkit2_files()` — creates empty stubs for SteamKit2 downloader binaries

### Module Map

| Module | Purpose |
|--------|---------|
| `downloader.rs` (5.4K lines) | Core download orchestration, DDM wrapper, verify, progress |
| `native_engine/` | Pure Rust Steam CDN: `cdn.rs` (discovery/fetch), `chunk.rs` (decrypt/decompress/verify) |
| `steam_cm.rs` | Steam Connection Manager protocol (anonymous login, PICS, manifest tokens) |
| `manifest.rs` | Steam depot manifest binary parser |
| `appdata.rs` | %APPDATA%\TheDarkTides config, paths, game folder management |
| `github.rs` | Sync games.json, cmds.json, icons, keys from GitHub repos |
| `steam.rs` | Steam store API, poster art, SteamGridDB lookups |
| `public_catalog.rs` | Game catalog, build versioning |
| `build_archive.rs` | Historical build management, SteamDB import |
| `embedded_ddm.rs` | DDM binary embedding, extraction, auto-update |
| `system_info.rs` | PC specs, DNS settings (netsh/wmic) |
| `updater.rs` | Launcher self-update logic |

## Important Patterns

- **All commands registered in `main.rs`** via `tauri::generate_handler![]` — if you add a new `#[tauri::command]` function, register it there.
- **German comments/error messages** are common in the Rust code — the developer writes in German.
- **`find_file_case_insensitive()`** in downloader.rs: beware that `Path::join("")` returns the directory itself. Always guard with `.trim().is_empty()` before calling.
- **Progress events**: Rust → JS via `window.emit("thedarktides://download/progress", ...)` and `thedarktides://download/log`.
- **Config encryption**: `crypto.rs` handles AES-256-CTR for GitHub-hosted config payloads.
- **User always wants changes on `main` branch**, not feature branches.

## Size Optimization

Release profile uses `opt-level = "z"`, full LTO, single codegen unit, and symbol stripping. The `fast` profile skips LTO for ~30s rebuilds.
