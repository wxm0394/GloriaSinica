#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full build + zero-error + Warband 1.174 invariant verifier for unified_module_system."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent
HSNW_MS = WORKSPACE / "hsnw_module_system" / "module_system"
UNI_MS = UNI_ROOT / "module_system"
BUILD_OUT = UNI_ROOT / "_build_out"

BASE_MASK = 0x0FFFFFFF
VALUE_MASK_56 = (1 << 56) - 1
NEG_FLAG = 0x80000000
THIS_OR_NEXT_FLAG = 0x40000000
BYTECODE_11 = [
    "map_icons.txt",
    "item_kinds1.txt",
    "scene_props.txt",
    "tableau_materials.txt",
    "presentations.txt",
    "scripts.txt",
    "mission_templates.txt",
    "menus.txt",
    "triggers.txt",
    "simple_triggers.txt",
    "conversation.txt",
]


def main() -> int:
    proc = subprocess.run(
        [sys.executable, "-B", str(UNI_MS / "process_all.py"), "--export-dir", str(BUILD_OUT)],
        capture_output=True,
        text=True,
    )
    combined = proc.stdout + "\n" + proc.stderr
    err_lines = [
        ln.strip()
        for ln in combined.splitlines()
        if re.search(r"\b(?:ERROR|Error|Traceback|SyntaxError|NameError)\b", ln)
    ]
    if proc.returncode != 0:
        print(f"[FAIL] process_all.py exited {proc.returncode}")
        for ln in combined.splitlines()[-40:]:
            print(" ", ln)
        return 1

    print(f"[{'PASS' if not err_lines else 'FAIL'}] build_errors: {len(err_lines)}")
    for ln in err_lines[:25]:
        print("  ERR:", ln)

    h_vars = [ln.strip() for ln in (HSNW_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    u_vars = [ln.strip() for ln in (BUILD_OUT / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    var_ok = len(u_vars) >= len(h_vars) and u_vars[: len(h_vars)] == h_vars
    print(f"[{'PASS' if var_ok else 'FAIL'}] variables_freeze: hsnw={len(h_vars)}, unified={len(u_vars)}, prefix_exact={var_ok}")

    sys.path.insert(0, str(WORKSPACE / "hsnw_module_system" / "tools"))
    import verify_roundtrip as vr  # type: ignore

    parsed_all: dict[str, dict[str, Any]] = {}
    q_u = vr._load_qstr(BUILD_OUT / "quick_strings.txt")
    ds_u = vr._load_dstates(BUILD_OUT / "dialog_states.txt")
    parse_errs = 0
    for fn in BYTECODE_11:
        ok, detail, pnew = vr._compare_bytecode_file(
            fn, BUILD_OUT / fn, BUILD_OUT / fn, q_u, q_u, ds_u, ds_u
        )
        parsed_all[fn] = pnew
        if not ok:
            parse_errs += 1
            print(f"[FAIL] self_parse {fn}: {detail}")

    inv_ok, inv_info = vr._verify_port_invariants(parsed_all)
    print(f"[{'PASS' if inv_ok else 'FAIL'}] port_invariants: {', '.join(inv_info)}")

    sys.path.insert(0, str(WORKSPACE / "warband_mod_port"))
    import build_dual_mods as bdm  # type: ignore

    water_scene_indices, expected_ranges = bdm.extract_water_scene_ranges(
        BUILD_OUT / "scenes.txt", threshold=-50.0
    )
    expected_ranges_list = [[lo, hi] for lo, hi in expected_ranges]
    scenes_lines = (BUILD_OUT / "scenes.txt").read_bytes().decode("latin-1", errors="replace").splitlines()
    total_scenes = sum(
        1
        for ln in scenes_lines
        if (parts := ln.strip().split()) and len(parts) >= 10 and parts[0].startswith("scn_")
    )
    if total_scenes <= 0:
        raise ValueError(f"No scenes found in {BUILD_OUT / 'scenes.txt'}")

    scripts_map = parsed_all.get("scripts.txt", {}).get("named", {})
    wg_counts: dict[str, int] = {}
    wg_ranges_by_script: dict[str, list[list[int]]] = {}
    wg_exact_match = True
    for sname in ("dive_soldier", "dive_player", "agent_underwater_check"):
        blk = scripts_map.get(sname, [])
        found_ranges: list[list[int]] = []
        pos = next((i for i, (op, _) in enumerate(blk) if (op & BASE_MASK) == 2211), -1)
        if pos >= 0:
            scene_lvar = blk[pos][1][0]
            j = pos + 1
            while j < len(blk):
                raw_op, args = blk[j]
                base = raw_op & BASE_MASK
                is_neg = bool(raw_op & NEG_FLAG)
                if not is_neg and base == 30 and len(args) == 2 and args[0] == scene_lvar:
                    lo = args[1] & VALUE_MASK_56
                    found_ranges.append([lo, total_scenes])
                    j += 1
                elif not is_neg and base == 31 and len(args) == 2 and args[0] == scene_lvar:
                    sid = args[1] & VALUE_MASK_56
                    found_ranges.append([sid, sid + 1])
                    j += 1
                elif not is_neg and base == 33 and len(args) == 3 and args[0] == scene_lvar:
                    lo = args[1] & VALUE_MASK_56
                    hi = args[2] & VALUE_MASK_56
                    found_ranges.append([lo, hi])
                    j += 1
                else:
                    break
        wg_counts[sname] = len(found_ranges)
        wg_ranges_by_script[sname] = found_ranges
        if found_ranges != expected_ranges_list:
            wg_exact_match = False

    wg_ok = wg_exact_match
    print(
        f"[{'PASS' if wg_ok else 'FAIL'}] water_guard_ranges "
        f"(scenes_txt_water={len(water_scene_indices)}, expected_ranges={len(expected_ranges_list)}, "
        f"exact_match={wg_exact_match}): {wg_counts}"
    )

    # DXT1 block-level comparison of Textures/banners_a.dds (HSNW vs DLC)
    p_h_ban = WORKSPACE / "Textures" / "banners_a.dds"
    p_d_ban = WORKSPACE / "Modules" / "DLC Online Mod" / "Textures" / "banners_a.dds"
    b_h = p_h_ban.read_bytes()
    b_d = p_d_ban.read_bytes()
    w = int.from_bytes(b_h[16:20], "little")
    h = int.from_bytes(b_h[12:16], "little")
    fourcc = b_h[84:88].decode("ascii", "ignore")
    bx_total = w // 4
    by_total = h // 4
    total_blocks = bx_total * by_total
    top_h = b_h[128 : 128 + total_blocks * 8]
    top_d = b_d[128 : 128 + total_blocks * 8]
    diff_blocks = 0
    # Warband banners sheet layout: 7 columns x 3 rows (21 banners)
    cell_diff = [[0] * 7 for _ in range(3)]
    cell_total = [[0] * 7 for _ in range(3)]
    min_x, max_x, min_y, max_y = w, -1, h, -1
    for by in range(by_total):
        ry = min(2, (by * 3) // by_total)
        for bx in range(bx_total):
            cx = min(6, (bx * 7) // bx_total)
            cell_total[ry][cx] += 1
            off = (by * bx_total + bx) * 8
            if top_h[off : off + 8] != top_d[off : off + 8]:
                diff_blocks += 1
                cell_diff[ry][cx] += 1
                px, py = bx * 4, by * 4
                if px < min_x:
                    min_x = px
                if px + 4 > max_x:
                    max_x = px + 4
                if py < min_y:
                    min_y = py
                if py + 4 > max_y:
                    max_y = py + 4
    changed_cells = [
        {
            "row": r,
            "col": c,
            "slot_idx": r * 7 + c,
            "diff_pct": round(100.0 * cell_diff[r][c] / cell_total[r][c], 1),
        }
        for r in range(3)
        for c in range(7)
        if cell_diff[r][c] > 0
    ]
    banners_diff = {
        "dimensions": f"{w}x{h} {fourcc}",
        "hsnw_size": len(b_h),
        "dlc_size": len(b_d),
        "hsnw_sha256": hashlib.sha256(b_h).hexdigest()[:16],
        "dlc_sha256": hashlib.sha256(b_d).hexdigest()[:16],
        "dds_header_identical": b_h[:128] == b_d[:128],
        "top_mip_diff_blocks": diff_blocks,
        "top_mip_total_blocks": total_blocks,
        "top_mip_diff_pct": round(100.0 * diff_blocks / total_blocks, 2),
        "diff_bbox_px": [min_x, min_y, max_x, max_y] if diff_blocks else None,
        "changed_7x3_cells_count": len(changed_cells),
        "changed_7x3_cells": changed_cells,
    }
    print(
        f"[INFO] banners_a.dds ({banners_diff['dimensions']}): "
        f"diff_blocks={diff_blocks}/{total_blocks} ({banners_diff['top_mip_diff_pct']}%), "
        f"bbox={banners_diff['diff_bbox_px']}, changed_7x3_cells={len(changed_cells)}/21"
    )

    summary = {
        "build_exit_code": proc.returncode,
        "build_error_count": len(err_lines),
        "build_errors_sample": err_lines[:25],
        "variables_hsnw": len(h_vars),
        "variables_unified": len(u_vars),
        "variables_prefix_frozen": var_ok,
        "bytecode_self_parse_errors": parse_errs,
        "port_invariants_ok": inv_ok,
        "port_invariants": inv_info,
        "water_scene_count": len(water_scene_indices),
        "expected_water_ranges": expected_ranges_list,
        "water_guard_checks": wg_counts,
        "water_guard_ranges_by_script": wg_ranges_by_script,
        "water_guard_ok": wg_ok,
        "banners_a_dds_diff": banners_diff,
    }
    (UNI_ROOT / "verify_build_report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    all_ok = (len(err_lines) == 0) and var_ok and (parse_errs == 0) and inv_ok and wg_ok
    print(f"\n=== UNIFIED BUILD VERIFICATION: {'ALL PASS' if all_ok else 'FAILED'} ===")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
