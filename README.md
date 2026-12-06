<img src="https://raw.githubusercontent.com/ZazaJr24/TheDarkTides-Launcher/main/icons/256x256.png" alt="Tides Downloader" width="96">

# The Dark Tides — Tides Downloader

A native game launcher for Linux and Windows that downloads game files directly from Steam's CDN. Built with [Tauri 2](https://v2.tauri.app/).

## Features

- **Download games** from Steam servers (verified & safe)
- **Pause & resume** downloads
- **Verify game files** — checks integrity against Steam depot manifests
- **DNS management** — built-in DNS settings
- **System info** — CPU, RAM, disk space at a glance

## Platform status

| Feature | Linux | Windows |
|---------|-------|---------|
| Game downloads | ✅ Works great | ✅ Works great |
| Pause / resume | ✅ Works | ✅ Works |
| File verification | ✅ Works | ✅ Works |
| DNS settings | ✅ Works | ✅ Works |
| System info | ✅ Works | ✅ Works |
| Game version switching | ✅ Works | ✅ Works (Uses hupcab on windows iirc)
| Cancel downloads | ⏳ Planned | ✅ |
| Auto-update | 📋 Not started | 📋 Working on it |

> **Note:** On Linux, game version switching works but the main manifest repo must be updated to fetch the latest game versions.

## Downloads

| Platform | Format | File |
|----------|--------|------|
| 🐧 Linux | Standalone binary | `TidesDownloader` |
| 🐧 Linux | Arch Linux | `thedarktides-launcher-1.1.0-1-x86_64.pkg.tar.zst` |
| 🐧 Linux | Debian/Ubuntu | `thedarktides-launcher_1.1.0_amd64.deb` |
| 🐧 Linux | Fedora/RHEL | `thedarktides-launcher-1.1.0-1.x86_64.rpm` |
| 🪟 Windows | Standalone executable | `TidesDownloader.exe` |

Just download and run — no installation needed.

## System dependencies

### Linux

```bash
# Arch Linux
sudo pacman -S webkit2gtk-4.1 gtk3 libsoup3

# Ubuntu/Debian
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev libsoup-3.0-dev
```

### Windows

No system dependencies needed. The launcher bundles the [WebView2](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) runtime automatically.

## Building from source

```bash
# Install Rust via https://rustup.rs

# Linux
./build.sh          # optimized ship build (~7 MB binary)
./build.sh fast     # fast iteration build (~30 s rebuilds)

# Windows (requires MSVC build tools)
cargo build --release
```

No extra tooling needed beyond Rust + system libraries above.

## Upcoming

- **Cancel downloads** — stop an in-progress download cleanly
- **Game version switching** — pick which build of a game to install
- **Auto-update** — the launcher updates itself when a new release is out
- **More games** — expanded game catalog over time
- **Download speed limits** — throttle bandwidth per game

## Safety

Downloads are fetched directly from Steam's servers and verified against official depot manifests. No third-party tools or shady downloads.

---

*The Dark Tides*
