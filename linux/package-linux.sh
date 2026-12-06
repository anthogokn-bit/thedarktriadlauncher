#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

APP="gamers-unlimited"
BINARY="GamersUnlimited"
APPIMAGE_DIR="target/appimage"

echo "[Gamers Unlimited] Building release binary..."
bash build.sh

if [ ! -f "$BINARY" ]; then
    echo "ERROR: $BINARY not found after build"
    exit 1
fi

echo "[Gamers Unlimited] Creating AppDir structure..."
rm -rf "$APPIMAGE_DIR"
mkdir -p "$APPIMAGE_DIR/usr/bin"
mkdir -p "$APPIMAGE_DIR/usr/share/applications"
mkdir -p "$APPIMAGE_DIR/usr/share/icons/hicolor/256x256/apps"

cp "$BINARY" "$APPIMAGE_DIR/usr/bin/GamersUnlimited"

cat > "$APPIMAGE_DIR/usr/share/applications/com.thedarktides.launcher.desktop" << 'DESKTOP'
[Desktop Entry]
Name=Gamers Unlimited
Comment=Gamers Unlimited Game Launcher
Exec=GamersUnlimited
Icon=gamers-unlimited
Terminal=false
Type=Application
Categories=Game;
StartupWMClass=com.thedarktides.launcher
DESKTOP
ln -s com.thedarktides.launcher.desktop "$APPIMAGE_DIR/usr/share/applications/gamers-unlimited.desktop"

# Use existing icon if available
if [ -f "icons/128x128.png" ]; then
    cp "icons/128x128.png" "$APPIMAGE_DIR/usr/share/icons/hicolor/128x128/apps/gamers-unlimited.png"
fi
if [ -f "icons/256x256.png" ]; then
    cp "icons/256x256.png" "$APPIMAGE_DIR/usr/share/icons/hicolor/256x256/apps/gamers-unlimited.png"
fi

mkdir -p "$APPIMAGE_DIR/usr/lib"
# Bundle needed libraries (Tauri/WebKit dependencies)
for lib in libwebkit2gtk-4.1.so.0 libgtk-3.so.0 libjavascriptcoregtk-4.1.so.0; do
    found=$(ldconfig -p | grep "$lib" | head -1 | awk '{print $NF}' 2>/dev/null || true)
    if [ -n "$found" ] && [ -f "$found" ]; then
        cp -L "$found" "$APPIMAGE_DIR/usr/lib/"
    fi
done

echo "[Gamers Unlimited] Creating AppRun..."
cat > "$APPIMAGE_DIR/AppRun" << 'APPRUN'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
export LD_LIBRARY_PATH="$HERE/usr/lib:$LD_LIBRARY_PATH"
export TMPDIR="$XDG_RUNTIME_DIR/gamersunlimited"
mkdir -p "$TMPDIR"
exec "$HERE/usr/bin/GamersUnlimited" "$@"
APPRUN
chmod +x "$APPIMAGE_DIR/AppRun"

echo "[Gamers Unlimited] AppDir created at $APPIMAGE_DIR"
echo ""
echo "To create the AppImage, install appimagetool and run:"
echo "  appimagetool $APPIMAGE_DIR GamersUnlimited-x86_64.AppImage"
echo ""
echo "Or simply run from the AppDir:"
echo "  $APPIMAGE_DIR/AppRun"
