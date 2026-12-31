#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKSPACE="$(cd "$ROOT_DIR/.." && pwd)"
MS_DIR="$ROOT_DIR/module_system"
SRC_TXT="$ROOT_DIR/_source_txt"
MODE="${1:---roundtrip}"

case "$MODE" in
  --decompile)
    python3 -B "$ROOT_DIR/tools/prepare_dlc_source_txt.py"
    python3 -B "$WORKSPACE/hsnw_module_system/tools/decompile_data_modules.py" \
      --mod-dir "$SRC_TXT" \
      --ref-ms-dir "$WORKSPACE/hsnw_module_system/module_system" \
      --ms-dir "$MS_DIR"
    python3 -B "$WORKSPACE/hsnw_module_system/tools/decompile_bytecode_modules.py" \
      --mod-dir "$SRC_TXT" \
      --ms-dir "$MS_DIR"
    ;;
  --roundtrip)
    ROUNDTRIP_DIR="${DLC_EXPORT_DIR:-$ROOT_DIR/_roundtrip_out}"
    rm -rf "$ROUNDTRIP_DIR"
    mkdir -p "$ROUNDTRIP_DIR"
    (
      cd "$MS_DIR"
      DLC_EXPORT_DIR="$ROUNDTRIP_DIR/" python3 -B process_all.py
      rm -rf *.pyc __pycache__ core/__pycache__
    )
    python3 -B "$WORKSPACE/hsnw_module_system/tools/verify_roundtrip.py" \
      --orig "$SRC_TXT" \
      --compiled "$ROUNDTRIP_DIR"
    ;;
  --build)
    OUT_DIR="${2:-${DLC_EXPORT_DIR:-}}"
    (
      cd "$MS_DIR"
      if [[ -n "$OUT_DIR" ]]; then
        DLC_EXPORT_DIR="$OUT_DIR" python3 -B process_all.py
      else
        python3 -B process_all.py
      fi
      rm -rf *.pyc __pycache__ core/__pycache__
    )
    ;;
  *)
    echo "Usage: $0 [--decompile | --roundtrip | --build [OUT_DIR]]" >&2
    exit 2
    ;;
esac
