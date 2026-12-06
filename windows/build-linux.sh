#!/usr/bin/env bash
# Ready-to-go Linux build der Gamers Unlimited Launcher — AUF EINEM LINUX-RECHNER
# ausführen (oder in WSL/Container). Installiert die Tauri-Systemabhängigkeiten,
# baut das Binary und die Bundles und legt alles in ./dist-linux ab.
#
#   chmod +x build-linux.sh && ./build-linux.sh
set -euo pipefail
cd "$(dirname "$0")"

# 1) Systemabhängigkeiten — Paketmanager automatisch erkennen.
#    Unterstützt: pacman (Arch/CachyOS), dnf (Fedora), apt (Debian/Ubuntu).
if command -v pacman >/dev/null 2>&1; then
  echo "==> Arch/CachyOS erkannt — installiere Abhängigkeiten (sudo pacman)…"
  sudo pacman -S --needed --noconfirm \
    webkit2gtk-4.1 gtk3 libayatana-appindicator librsvg \
    base-devel openssl patchelf fuse2 \
    curl wget file
elif command -v dnf >/dev/null 2>&1; then
  echo "==> Fedora erkannt — installiere Abhängigkeiten (sudo dnf)…"
  # Hinweis: Auf IMMUTABLEN Fedora-Atomic-Systemen (z.B. Bazzite) schlägt dnf
  # fehl — dort die AppImage aus der CI/Docker nutzen ODER in einer distrobox
  # bauen (`distrobox create -i fedora:40 ...; distrobox enter ...`).
  sudo dnf install -y \
    webkit2gtk4.1-devel gtk3-devel libappindicator-gtk3-devel librsvg2-devel \
    openssl-devel patchelf file curl wget @development-tools || true
elif command -v apt-get >/dev/null 2>&1; then
  echo "==> Debian/Ubuntu erkannt — installiere Abhängigkeiten (sudo apt-get)…"
  sudo apt-get update
  sudo apt-get install -y \
    libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev \
    patchelf build-essential libssl-dev libxdo-dev \
    curl wget file
else
  echo "!! Kein bekannter Paketmanager — bitte webkit2gtk-4.1 / gtk3 / appindicator / rsvg2 / patchelf manuell installieren."
fi

# 2) Rust.
if ! command -v cargo >/dev/null 2>&1; then
  echo "==> Installiere Rust…"
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
fi

# 3) Tauri CLI v2.
if ! cargo tauri --version >/dev/null 2>&1; then
  echo "==> Installiere Tauri CLI v2…"
  cargo install tauri-cli --version "^2" --locked
fi

# 4) Build: rohes Binary (garantiert) + Bundles (best effort).
echo "==> Baue Binary…"
cargo build --release --bin gamersunlimited-launcher
echo "==> Baue Bundles (AppImage + deb)…"
cargo tauri build --bundles appimage,deb || echo "!! Bundling fehlgeschlagen — rohes Binary bleibt verfügbar."

# 5) Artefakte sammeln.
mkdir -p dist-linux
cp -f target/release/gamersunlimited-launcher dist-linux/ 2>/dev/null || true
find target/release/bundle -type f \( -name '*.AppImage' -o -name '*.deb' \) \
  -exec cp -f {} dist-linux/ \; 2>/dev/null || true

echo
echo "==> Fertig. Linux-Artefakte in ./dist-linux:"
ls -lah dist-linux
echo
echo "Starten:  ./dist-linux/gamersunlimited-launcher   (oder das *.AppImage doppelklicken)"
