#!/usr/bin/env bash
set -euo pipefail

# GloriaSinica Unified Module System entrypoint:
#   ./build.sh              Run full 5-step pipeline (same as --all)
#   ./build.sh --all        Run merge -> compile -> verify -> pack -> blackbox
#   ./build.sh --merge      [1/5] Merge HSNW + DLC module_system sources
#   ./build.sh --compile    [2/5] Compile module_system -> _build_out/
#   ./build.sh --verify     [3/5] Run unified build & invariant verifier
#   ./build.sh --pack       [4/5] Package unified mod -> GloriaSinica_Unified/
#   ./build.sh --blackbox   [5/5] Run 33-check blackbox validator
#   ./build.sh --help       Show this help message

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
MS_DIR="$ROOT_DIR/module_system"
TOOLS_DIR="$ROOT_DIR/tools"
BUILD_OUT="$ROOT_DIR/_build_out"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--all | --merge | --compile | --verify | --pack | --blackbox | --help]

Options:
  --all        Run all 5 steps in order (default)
  --merge      Step 1: Run tools/merge_hsnw_dlc.py
  --compile    Step 2: Run module_system/process_all.py --export-dir _build_out
  --verify     Step 3: Run tools/verify_unified_build.py
  --pack       Step 4: Run tools/build_unified_mod.py
  --blackbox   Step 5: Run tools/blackbox_validate_unified.py
  --help, -h   Show this help message
EOF
}

run_merge() {
  echo "=== [1/5] Merging HSNW + DLC sources -> module_system/ ==="
  python3 -B "$TOOLS_DIR/merge_hsnw_dlc.py"
}

run_compile() {
  echo "=== [2/5] Compiling unified module_system -> _build_out/ ==="
  python3 -B "$MS_DIR/process_all.py" --export-dir "$BUILD_OUT"
}

run_verify() {
  echo "=== [3/5] Verifying unified build & Warband 1.174 invariants ==="
  python3 -B "$TOOLS_DIR/verify_unified_build.py"
}

run_pack() {
  echo "=== [4/5] Packaging GloriaSinica_Unified/ ==="
  python3 -B "$TOOLS_DIR/build_unified_mod.py" --force
}

run_blackbox() {
  echo "=== [5/5] Running blackbox validation on GloriaSinica_Unified/ ==="
  python3 -B "$TOOLS_DIR/blackbox_validate_unified.py"
}

MODE="${1:---all}"

case "$MODE" in
  --all)
    run_merge
    run_compile
    run_verify
    run_pack
    run_blackbox
    ;;
  --merge)
    run_merge
    ;;
  --compile)
    run_compile
    ;;
  --verify)
    run_verify
    ;;
  --pack)
    run_pack
    ;;
  --blackbox)
    run_blackbox
    ;;
  --help|-h)
    usage
    exit 0
    ;;
  *)
    echo "Unknown option: $MODE" >&2
    usage >&2
    exit 2
    ;;
esac
