#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

MODE="ship"
PROFILE="release"
PROFILE_FLAG="--release"
TARGET_DIR="target/release"
SKIP_UPX=1
PUBLISH_UPDATE=0

case "${1:-}" in
  fast|quick|dev)
    MODE="fast"
    PROFILE="release-fast"
    PROFILE_FLAG="--profile release-fast"
    TARGET_DIR="target/release-fast"
    SKIP_UPX=1
    ;;
  publish)
    MODE="ship"
    PROFILE="release"
    PROFILE_FLAG="--release"
    TARGET_DIR="target/release"
    SKIP_UPX=0
    PUBLISH_UPDATE=1
    ;;
  --upx)     echo "UPX not supported from this profile, use 'publish' instead"; exit 1 ;;
esac

BUILD_START=$(date +%s)

echo ""
echo "================================================================"
if [ "$MODE" = "fast" ]; then
  echo " FAST mode  -  release-fast profile, parallel codegen"
  echo " Expect ~30 s rebuilds."
  echo " Use ./build.sh (without args) for the size-optimized build."
else
  echo " SHIP mode  -  release profile, full LTO, size-optimized"
  echo " First clean build: ~5-10 min. Incremental: ~2-5 min."
  echo " Use ./build.sh fast for quick iteration (~30 s rebuilds)."
fi
echo "================================================================"
echo ""

echo "[Gamers Unlimited] Cleaning old artifacts..."
rm -f "$TARGET_DIR/GamersUnlimited" "GamersUnlimited"

if command -v sccache &>/dev/null; then
  echo "[Gamers Unlimited] sccache detected - using it as rustc wrapper."
  export RUSTC_WRAPPER=sccache
fi

echo ""
echo "[Gamers Unlimited] Building with cargo profile=$PROFILE..."
echo ""

cargo build $PROFILE_FLAG

BINARY="$TARGET_DIR/GamersUnlimited"
if [ -f "$BINARY" ]; then
  cp "$BINARY" "GamersUnlimited"
fi

BUILD_END=$(date +%s)
ELAPSED=$((BUILD_END - BUILD_START))

echo ""
echo "[Gamers Unlimited] Build started: $(date -d @$BUILD_START)"
echo "[Gamers Unlimited] Build ended  : $(date -d @$BUILD_END)"
echo "[Gamers Unlimited] Duration     : ${ELAPSED}s"

if [ -f "GamersUnlimited" ]; then
  # UPX compression (ship/publish mode only)
  if [ "$SKIP_UPX" = "0" ] && command -v upx &>/dev/null; then
    echo "[Gamers Unlimited] Compressing with UPX..."
    upx --best --lzma "GamersUnlimited" 2>&1 | tail -1
  fi

  SIZE=$(stat -c%s "GamersUnlimited")
  SIZE_MB=$((SIZE / 1024 / 1024))
  echo "[Gamers Unlimited] SUCCESS ($MODE mode)"
  echo "[Gamers Unlimited] Size: ${SIZE} bytes (~${SIZE_MB} MB)"
  echo "[Gamers Unlimited] Output: GamersUnlimited"

  if [ "$PUBLISH_UPDATE" = "1" ]; then
    echo ""
    echo "[Gamers Unlimited] Publishing launcher self-update payload..."
    python3 "./tools/publish_launcher_update.py" --exe "./GamersUnlimited"
  fi
else
  echo "[Gamers Unlimited] FAILED - check output above"
  exit 1
fi
