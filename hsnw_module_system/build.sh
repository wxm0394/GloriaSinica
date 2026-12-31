#!/usr/bin/env bash
set -euo pipefail

# GloriaSinica_HSNW Module System workflow entrypoint:
#   ./build.sh                  Full 29-step build into HSNW_EXPORT_DIR (default: GloriaSinica_HSNW/)
#   ./build.sh --roundtrip      Full 29-step build into /tmp/hsnw_ms_roundtrip + verify_roundtrip.py
#   ./build.sh --decompile      Re-run Stage 1 & Stage 2 decompilers from GloriaSinica_HSNW/*.txt
#   ./build.sh --stage1         Stage 1 pure data build into HSNW_EXPORT_DIR or /tmp/hsnw_ms_roundtrip
#   ./build.sh --build [DIR]    Full 29-step build into explicit DIR

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
MS_DIR="$ROOT_DIR/module_system"
MODE="${1:---build}"

case "$MODE" in
  --decompile)
    echo "=== [1/2] Decompiling GloriaSinica_HSNW Stage 1 data modules -> module_system/ ==="
    python3 -B "$ROOT_DIR/tools/decompile_data_modules.py"
    echo "=== [2/2] Decompiling GloriaSinica_HSNW Stage 2 bytecode modules -> module_system/ ==="
    python3 -B "$ROOT_DIR/tools/decompile_bytecode_modules.py"
    ;;
  --stage1)
    ROUNDTRIP_DIR="${HSNW_EXPORT_DIR:-/tmp/hsnw_ms_roundtrip}"
    echo "=== [1/2] Decompiling Stage 1 pure data modules ==="
    python3 -B "$ROOT_DIR/tools/decompile_data_modules.py"
    echo "=== [2/2] Compiling Stage 1 into isolated directory: $ROUNDTRIP_DIR ==="
    rm -rf "$ROUNDTRIP_DIR"
    mkdir -p "$ROUNDTRIP_DIR"
    (
      cd "$MS_DIR"
      HSNW_EXPORT_DIR="$ROUNDTRIP_DIR/" python3 -B process_all.py --stage1-only
      rm -rf *.pyc __pycache__ core/__pycache__
    )
    ;;
  --roundtrip)
    ROUNDTRIP_DIR="${HSNW_EXPORT_DIR:-/tmp/hsnw_ms_roundtrip}"
    echo "=== [1/2] Full 29-step compilation into isolated directory: $ROUNDTRIP_DIR ==="
    rm -rf "$ROUNDTRIP_DIR"
    mkdir -p "$ROUNDTRIP_DIR"
    (
      cd "$MS_DIR"
      HSNW_EXPORT_DIR="$ROUNDTRIP_DIR/" python3 -B process_all.py
      rm -rf *.pyc __pycache__ core/__pycache__
    )
    echo "=== [2/2] Running zero-trust 27/27 round-trip verification ==="
    python3 -B "$ROOT_DIR/tools/verify_roundtrip.py" \
      --orig "$ROOT_DIR/../../Mount Blade Warband/game/Modules/GloriaSinica_HSNW" \
      --compiled "$ROUNDTRIP_DIR"
    ;;
  --build)
    OUT_DIR="${2:-${HSNW_EXPORT_DIR:-}}"
    (
      cd "$MS_DIR"
      if [[ -n "$OUT_DIR" ]]; then
        HSNW_EXPORT_DIR="$OUT_DIR" python3 -B process_all.py
      else
        python3 -B process_all.py
      fi
      rm -rf *.pyc __pycache__ core/__pycache__
    )
    ;;
  *)
    echo "Usage: $0 [--build [OUT_DIR] | --roundtrip | --decompile | --stage1]" >&2
    exit 2
    ;;
esac
