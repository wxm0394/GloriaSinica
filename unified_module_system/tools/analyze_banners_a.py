#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Decode & analyze DXT1 pixel/color characteristics of HSNW vs DLC Textures/banners_a.dds
and compare against sibling Textures/banners_*.dds sheets and BRF references.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent


def _rgb565_to_rgb888(c: int) -> tuple[int, int, int]:
    r = ((c >> 11) & 0x1F) * 255 // 31
    g = ((c >> 5) & 0x3F) * 255 // 63
    b = (c & 0x1F) * 255 // 31
    return r, g, b


def _decode_dxt1_stats(dds_path: Path) -> dict[str, Any]:
    raw = dds_path.read_bytes()
    h = struct.unpack_from("<I", raw, 12)[0]
    w = struct.unpack_from("<I", raw, 16)[0]
    fourcc = raw[84:88].decode("ascii", "ignore")
    bx_cnt, by_cnt = w // 4, h // 4
    total_blocks = bx_cnt * by_cnt
    mip = raw[128 : 128 + total_blocks * 8]

    # Sample average RGB per 7x3 banner cell (21 banners) + global color stats
    r_sum = g_sum = b_sum = 0
    dark_blks = red_blks = yellow_blks = blue_blks = green_blks = white_blks = 0
    cell_rgb = [[[0, 0, 0, 0] for _ in range(7)] for _ in range(3)]
    for by in range(by_cnt):
        ry = min(2, (by * 3) // by_cnt)
        for bx in range(bx_cnt):
            cx = min(6, (bx * 7) // bx_cnt)
            off = (by * bx_cnt + bx) * 8
            c0, c1 = struct.unpack_from("<HH", mip, off)
            r0, g0, b0 = _rgb565_to_rgb888(c0)
            r1, g1, b1 = _rgb565_to_rgb888(c1)
            rm = (r0 + r1) // 2
            gm = (g0 + g1) // 2
            bm = (b0 + b1) // 2
            r_sum += rm
            g_sum += gm
            b_sum += bm
            cell_rgb[ry][cx][0] += rm
            cell_rgb[ry][cx][1] += gm
            cell_rgb[ry][cx][2] += bm
            cell_rgb[ry][cx][3] += 1
            if rm < 45 and gm < 45 and bm < 45:
                dark_blks += 1
            elif rm > 190 and gm > 190 and bm > 190:
                white_blks += 1
            elif rm > gm + 40 and rm > bm + 40:
                red_blks += 1
            elif rm > 140 and gm > 120 and bm < 90:
                yellow_blks += 1
            elif bm > rm + 30 and bm > gm + 15:
                blue_blks += 1
            elif gm > rm + 20 and gm > bm + 20:
                green_blks += 1

    cells = []
    for ry in range(3):
        for cx in range(7):
            cr, cg, cb, cn = cell_rgb[ry][cx]
            cells.append({
                "slot": ry * 7 + cx,
                "mean_rgb": [cr // cn, cg // cn, cb // cn],
            })

    return {
        "path": str(dds_path),
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest()[:16],
        "dimensions": f"{w}x{h} {fourcc}",
        "global_mean_rgb": [r_sum // total_blocks, g_sum // total_blocks, b_sum // total_blocks],
        "color_pct": {
            "dark": round(100.0 * dark_blks / total_blocks, 2),
            "white": round(100.0 * white_blks / total_blocks, 2),
            "red": round(100.0 * red_blks / total_blocks, 2),
            "yellow_gold": round(100.0 * yellow_blks / total_blocks, 2),
            "blue": round(100.0 * blue_blks / total_blocks, 2),
            "green": round(100.0 * green_blks / total_blocks, 2),
        },
        "cells_7x3": cells,
    }


def main() -> int:
    hsnw_a = WORKSPACE / "Textures" / "banners_a.dds"
    dlc_a = WORKSPACE / "Modules" / "DLC Online Mod" / "Textures" / "banners_a.dds"

    h_stats = _decode_dxt1_stats(hsnw_a)
    d_stats = _decode_dxt1_stats(dlc_a)

    # Compare against all sibling Textures/banners_*.dds in workspace
    siblings = []
    for p in sorted((WORKSPACE / "Textures").glob("banners_*.dds"), key=lambda x: x.name.lower()):
        raw = p.read_bytes()
        h_val = hashlib.sha256(raw).hexdigest()[:16]
        siblings.append({
            "name": p.name,
            "size": len(raw),
            "sha256": h_val,
            "matches_hsnw_a": h_val == h_stats["sha256"],
            "matches_dlc_a": h_val == d_stats["sha256"],
        })

    # Check if any DLC-only Textures exist
    dlc_tex_dir = WORKSPACE / "Modules" / "DLC Online Mod" / "Textures"
    dlc_tex_list = sorted(p.name for p in dlc_tex_dir.iterdir() if p.is_file()) if dlc_tex_dir.is_dir() else []

    # Check BRF references to banners_a vs mp_banners
    brf_refs = {}
    for brf_name in ("1hx_banners.brf", "1hx_map_flags.brf", "mp_banners.brf", "materials.brf", "textures.brf", "helpers.brf", "3hx_native_scenes_1.brf"):
        p = WORKSPACE / "CommonRes" / brf_name
        if p.is_file():
            raw = p.read_bytes()
            hits = sorted({m.group(0).decode("ascii", "ignore") for m in re.finditer(rb"[A-Za-z0-9_.-]*banner[A-Za-z0-9_.-]*", raw, re.I)})
            brf_refs[brf_name] = hits[:30]

    # Per-cell RGB L1 distance between HSNW and DLC
    cell_deltas = []
    for hc, dc in zip(h_stats["cells_7x3"], d_stats["cells_7x3"]):
        l1 = sum(abs(a - b) for a, b in zip(hc["mean_rgb"], dc["mean_rgb"]))
        cell_deltas.append({
            "slot": hc["slot"],
            "hsnw_rgb": hc["mean_rgb"],
            "dlc_rgb": dc["mean_rgb"],
            "rgb_l1_diff": l1,
        })

    report = {
        "hsnw_banners_a": {k: v for k, v in h_stats.items() if k != "cells_7x3"},
        "dlc_banners_a": {k: v for k, v in d_stats.items() if k != "cells_7x3"},
        "cell_rgb_comparison": cell_deltas,
        "workspace_banners_siblings": siblings,
        "dlc_textures_dir_files": dlc_tex_list,
        "brf_banner_refs": brf_refs,
    }
    out_p = UNI_ROOT / "banners_a_analysis.json"
    out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
