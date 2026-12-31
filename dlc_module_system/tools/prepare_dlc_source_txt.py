#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Purify Modules/DLC Online Mod/*.txt into standard Warband 1.174 format
under dlc_module_system/_source_txt/ using warband_mod_port/build_dual_mods.py.

Strictly read-only on Modules/, warband_mod_port/, and hsnw_module_system/.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT_DIR.parent
sys.path.insert(0, str(WORKSPACE / "warband_mod_port"))

import build_dual_mods as bdm  # type: ignore


def main() -> int:
    src_dlc = WORKSPACE / "Modules" / "DLC Online Mod"
    out_dir = ROOT_DIR / "_source_txt"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    allowed_roots = (out_dir.resolve(),)

    custom_troop_range = bdm.extract_custom_troop_range(src_dlc / "troops.txt")
    selected_music, _ = bdm.select_filtered_files(
        bdm.SRC_MUSIC, bdm.SKIP_MUSIC_LOWER, skip_suffixes=(".wav",)
    )
    mod_music_names = {p.name for p in selected_music}

    stats: dict = {
        "source": str(src_dlc),
        "output": str(out_dir),
        "custom_troop_range": list(custom_troop_range),
        "bytecode_files": {},
        "water_guard_patch": None,
        "custom_troop_slot_copy_sites": 0,
        "music_patch": None,
        "sounds_patch": None,
        "copied_other_txt": [],
    }

    for tp in sorted(src_dlc.iterdir(), key=lambda p: p.name.lower()):
        if not tp.is_file() or tp.suffix.lower() != ".txt":
            continue
        low = tp.name.lower()
        out_txt = out_dir / tp.name
        if low == "music.txt":
            stats["music_patch"] = bdm.patch_music_txt(
                tp, out_txt, mod_music_files=mod_music_names, allowed_mod_roots=allowed_roots, dry_run=False
            )
        elif low == "sounds.txt":
            stats["sounds_patch"] = bdm.patch_sounds_txt(
                tp, out_txt, allowed_mod_roots=allowed_roots, dry_run=False
            )
        elif tp.name in bdm.BYTECODE_FILES:
            raw = tp.read_bytes()
            new_raw, fstats = bdm.transform_bytecode_file(
                raw, tp.name, "standard", custom_troop_range=custom_troop_range
            )
            if tp.name == "scripts.txt":
                new_raw, wg = bdm.apply_water_scene_whitelist_to_scripts_bytes(
                    new_raw, scenes_txt_path=src_dlc / "scenes.txt", mode="standard"
                )
                new_raw, copied_sites = bdm.apply_custom_troop_slot_copy_to_scripts_bytes(
                    new_raw, mode="standard"
                )
                stats["water_guard_patch"] = wg
                stats["custom_troop_slot_copy_sites"] = copied_sites
            passed, vdetails = bdm.verify_bytecode_file(new_raw, tp.name, "standard")
            if not passed:
                raise RuntimeError(f"Bytecode verification failed for {tp.name}: {vdetails}")
            out_txt.write_bytes(new_raw)
            stats["bytecode_files"][tp.name] = {
                "remap": fstats["remap"],
                "strip": fstats["strip"],
                "shimmed_1500": fstats.get("shimmed_1500", 0),
                "virtual_level_hooks": fstats.get("virtual_level_hooks", 0),
                "verify": vdetails,
            }
        else:
            shutil.copy2(tp, out_txt)
            stats["copied_other_txt"].append(tp.name)

    report_path = ROOT_DIR / "purify_dlc_report.json"
    report_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    total_shim = sum(v["shimmed_1500"] for v in stats["bytecode_files"].values())
    total_hooks = sum(v["virtual_level_hooks"] for v in stats["bytecode_files"].values())
    total_strip = sum(sum(v["strip"].values()) for v in stats["bytecode_files"].values())
    print(
        f"Purified DLC TXT -> {out_dir} | custom_troop_range={list(custom_troop_range)} "
        f"| shimmed_1500={total_shim} | vlevel_hooks={total_hooks} | stripped_private={total_strip} "
        f"| ctob_copy={stats['custom_troop_slot_copy_sites']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
