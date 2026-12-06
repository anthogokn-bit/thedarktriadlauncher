#!/usr/bin/env bash
set -euo pipefail

echo "[Gamers Unlimited] Checking Linux build dependencies..."

MISSING=0

check_cmd() {
    if ! command -v "$1" &>/dev/null; then
        echo "  MISSING: $1 ($2)"
        MISSING=1
    else
        echo "  OK: $1"
    fi
}

check_pkg() {
    if pkg-config --exists "$1" 2>/dev/null; then
        echo "  OK: $1 ($(pkg-config --modversion "$1"))"
    else
        echo "  MISSING: $1 ($2)"
        MISSING=1
    fi
}

echo ""
echo "--- Commands ---"
check_cmd rustc "Rust compiler (install via rustup)"
check_cmd cargo "Rust package manager (install via rustup)"
check_cmd node "Node.js (for Tauri CLI)"

echo ""
echo "--- Libraries (pkg-config) ---"
check_pkg glib-2.0 "libglib2.0-dev (Debian/Ubuntu) or glib2 (Arch/Fedora)"
check_pkg gtk+-3.0 "libgtk-3-dev (Debian/Ubuntu) or gtk3 (Arch/Fedora)"
check_pkg webkit2gtk-4.1 "libwebkit2gtk-4.1-dev (Debian/Ubuntu) or webkitgtk-6.0 (Arch)"
check_pkg libappindicator3 "libappindicator3-dev or libayatana-appindicator3-dev"
check_pkg librsvg-2.0 "librsvg2-dev (Debian/Ubuntu) or librsvg (Arch/Fedora)"
check_pkg openssl "libssl-dev (Debian/Ubuntu) or openssl (Arch/Fedora)"

echo ""
if [ "$MISSING" -eq 0 ]; then
    echo "All dependencies found."
else
    echo "Some dependencies are missing. Install them and re-run."
    echo ""
    echo "Debian/Ubuntu:"
    echo "  sudo apt install libgtk-3-dev libwebkit2gtk-4.1-dev \\"
    echo "    libappindicator3-dev librsvg2-dev libssl-dev"
    echo ""
    echo "Arch Linux:"
    echo "  sudo pacman -S gtk3 webkitgtk-6.0 librsvg openssl"
    echo ""
    echo "Fedora:"
    echo "  sudo dnf install gtk3-devel webkit2gtk4.1-devel \\"
    echo "    libappindicator-gtk3-devel librsvg2-devel openssl-devel"
fi
