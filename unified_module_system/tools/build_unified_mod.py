#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified Warband 1.174 Mod Packager -> unified_module_system/GloriaSinica_Unified/.

Reuses the verified asset pipeline from `warband_mod_port/build_dual_mods.py` while:
  - Taking all 32 compiled TXT outputs from `unified_module_system/_build_out/`
    (+ `map.txt` and `game_variables.txt` from HSNW);
  - Hardlinking 198 custom/modified BRFs (with `pilot_Testtree.brf` -> `pilot_testtree.brf`);
  - Hardlinking `Textures/` (defaulting to HSNW `banners_a.dds`), `Sounds/` (including DLC
    exclusive `quest_cancelled2.ogg` + `milu_dead2.ogg` alias), and `Music/` (all referenced tracks);
  - Splitting `SceneObj/*.sco` deterministically:
      * 1,243 HSNW-only + 25 DLC-only + 10 shared-identical
      * 5 shared-different SP/random scenes from HSNW
      * 6 shared-different MP scenes (`scn_mp_*`) from DLC
  - Merging & UTF-8 normalizing all 68 `languages/{cns,cnt,en,ru}/*.csv` (HSNW base + DLC-only keys);
  - Writing Mod-local Linux GLSL shaders (`GLShaders/`, `GLShadersOptimized/`, `switch_shader_profile.py`);
  - Isolating multi-language fonts (`Data/font_data.xml`, `Textures/font.dds`);
  - Generating unified `module.ini` (`compatible_with_warband = 1`, `has_multiplayer = 1`,
    `battle_size_min = 90`, `battle_size_max = 750`, `load_resource = core_shaders`).

Strictly read-only on `Modules/`, `CommonRes/`, `Textures/`, `Sounds/`, `music/`, `Data/`,
`hsnw_module_system/`, and `dlc_module_system/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent
BUILD_OUT = UNI_ROOT / "_build_out"
DEFAULT_DST = UNI_ROOT / "GloriaSinica_Unified"

sys.path.insert(0, str(WORKSPACE / "warband_mod_port"))
import build_dual_mods as bdm  # type: ignore

SHARED_DIFF_MP_SCOS = {
    "scn_mp_battle_scene_2.sco",
    "scn_mp_battle_scene_3.sco",
    "scn_mp_liling.sco",
    "scn_mp_migong.sco",
    "scn_mp_taolinsai.sco",
    "scn_mp_xiyuduhufu.sco",
}

SHARED_DIFF_SP_SCOS = {
    "scn_changan_digong.sco",
    "scn_hx_city_1_center.sco",
    "scn_hx_town_90_center.sco",
    "scn_random_scene_steppe_2.sco",
    "scn_random_scene_steppe_2_river.sco",
}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _merge_and_normalize_languages(
    hsnw_lang_dir: Path,
    dlc_lang_dir: Path,
    dst_lang_dir: Path,
    known_csv_encodings: dict[str, str],
    allowed_roots: tuple[Path, ...],
) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "csv_total": 0,
        "hsnw_transcoded": 0,
        "hsnw_bom_removed": 0,
        "hints_glued_fixed": 0,
        "dlc_keys_appended_total": 0,
        "dlc_keys_by_file": {},
    }
    bdm.assert_confined_to_mods(dst_lang_dir, allowed_roots)
    dst_lang_dir.mkdir(parents=True, exist_ok=True)

    # Copy Readme.txt if present
    readme = hsnw_lang_dir / "Readme.txt"
    if readme.is_file():
        shutil.copy2(readme, dst_lang_dir / "Readme.txt")

    for lang in ("cns", "cnt", "en", "ru"):
        h_sub = hsnw_lang_dir / lang
        d_sub = dlc_lang_dir / lang
        out_sub = dst_lang_dir / lang
        out_sub.mkdir(parents=True, exist_ok=True)
        for h_csv in sorted(h_sub.glob("*.csv"), key=lambda p: p.name.lower()):
            rel_key = f"{lang}/{h_csv.name}"
            h_raw = h_csv.read_bytes()
            if h_raw.startswith(b"\xef\xbb\xbf"):
                stats["hsnw_bom_removed"] += 1
            h_hint = known_csv_encodings.get(f"GloriaSinica Han Xiongnu Wars/languages/{rel_key}")
            h_text, h_enc = bdm.decode_csv_bytes(h_raw, lang, h_hint)
            if h_enc not in ("utf-8", "utf-8-bom"):
                stats["hsnw_transcoded"] += 1
            if h_csv.name.lower() == "hints.csv":
                h_text, n_fix = bdm.HINTS_GLUED_RE.subn("\n", h_text)
                stats["hints_glued_fixed"] += n_fix

            h_lines = h_text.splitlines()
            existing_keys: set[str] = set()
            for ln in h_lines:
                if "|" in ln:
                    existing_keys.add(ln.split("|", 1)[0].strip())

            # Append DLC-only translation keys (preserving HSNW translations for shared keys)
            appended = 0
            d_csv = d_sub / h_csv.name
            if d_csv.is_file():
                d_raw = d_csv.read_bytes()
                d_hint = known_csv_encodings.get(f"DLC Online Mod/languages/{rel_key}")
                d_text, _ = bdm.decode_csv_bytes(d_raw, lang, d_hint)
                if h_csv.name.lower() == "hints.csv":
                    d_text, _ = bdm.HINTS_GLUED_RE.subn("\n", d_text)
                for ln in d_text.splitlines():
                    if "|" not in ln:
                        continue
                    k = ln.split("|", 1)[0].strip()
                    if k and k not in existing_keys:
                        h_lines.append(ln)
                        existing_keys.add(k)
                        appended += 1

            if rel_key == "en/info_pages.csv" and not any("|" in ln for ln in h_lines):
                ip_txt = BUILD_OUT / "info_pages.txt"
                if ip_txt.is_file():
                    gen_lines: list[str] = []
                    raw_ip_lines = ip_txt.read_text(encoding="utf-8").splitlines()
                    for raw_ln in raw_ip_lines[2:]:
                        parts = raw_ln.strip().split()
                        if len(parts) >= 3:
                            ip_id, title_raw, body_raw = parts[0], parts[1], parts[2]
                            gen_lines.append(f"{ip_id}|{title_raw.replace('_', ' ')}")
                            gen_lines.append(f"{ip_id}_text|{body_raw.replace('_', ' ')}")
                    if gen_lines:
                        h_lines = gen_lines
                        stats["en_info_pages_generated"] = len(gen_lines)

            out_text = "\n".join(h_lines) + "\n"
            if "\ufffd" in out_text:
                raise ValueError(f"U+FFFD detected in merged CSV: {rel_key}")
            out_path = out_sub / h_csv.name
            bdm.assert_confined_to_mods(out_path, allowed_roots)
            out_path.write_text(out_text, encoding="utf-8")
            stats["csv_total"] += 1
            if appended:
                stats["dlc_keys_appended_total"] += appended
                stats["dlc_keys_by_file"][rel_key] = appended

    return stats


def _patch_unified_module_ini(
    src_ini: Path,
    dst_ini: Path,
    mod_brf_stems_lower: set[str],
    allowed_roots: tuple[Path, ...],
) -> dict[str, Any]:
    ini_stats = bdm.patch_module_ini(
        src_ini,
        dst_ini,
        module_display_name="Gloria Sinica Unified",
        mod_brf_stems_lower=mod_brf_stems_lower,
        allowed_mod_roots=allowed_roots,
        dry_run=False,
    )
    # Apply unified battle_size (90..750) and ensure has_multiplayer = 1
    lines = dst_ini.read_text(encoding="utf-8").splitlines()
    out_lines: list[str] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("battle_size_min"):
            out_lines.append("battle_size_min = 90")
        elif s.startswith("battle_size_max"):
            out_lines.append("battle_size_max = 750")
        elif s.startswith("has_multiplayer"):
            out_lines.append("has_multiplayer = 1")
        else:
            out_lines.append(ln)
    dst_ini.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    ini_stats["unified_battle_size"] = [90, 750]
    ini_stats["has_multiplayer"] = 1
    return ini_stats


def build_unified_mod(
    dst_dir: Path = DEFAULT_DST,
    shader_profile: str = "wse2",
    default_font: str = "cns",
    force: bool = True,
) -> dict[str, Any]:
    dst_dir = dst_dir.resolve()
    allowed_roots = (dst_dir,)
    bdm.assert_confined_to_mods(dst_dir, allowed_roots)

    if not BUILD_OUT.is_dir():
        raise FileNotFoundError(f"Missing compiled TXT dir: {BUILD_OUT}")

    if dst_dir.exists():
        if not force:
            raise FileExistsError(f"Target exists: {dst_dir} (use --force)")
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    compat_meta = bdm.load_compat_metadata()
    selected_brfs, skipped_brfs = bdm.select_mod_brfs()
    selected_textures, skipped_textures = bdm.select_filtered_files(
        bdm.SRC_TEXTURES,
        {"readme.txt", "module.ini", "yuezhi_face1_old - copy.dds"},
        skip_suffixes=(".brf", ".tga", ".ini", ".bak", ".txt"),
    )
    selected_sounds, _ = bdm.select_filtered_files(bdm.SRC_SOUNDS, bdm.SKIP_SOUNDS_LOWER)
    referenced_music, _ = bdm.select_filtered_files(
        bdm.SRC_MUSIC, bdm.SKIP_MUSIC_LOWER, skip_suffixes=(".wav",)
    )

    linker = bdm.AssetLinker(dry_run=False, allowed_mod_roots=allowed_roots)

    # 1. Resource (BRF) - 198 load_mod_resource + Linux case fix
    mod_brf_stems_lower: set[str] = set()
    for brf in selected_brfs:
        low_name = brf.name.lower()
        target_name = bdm.BRF_RENAME_MAP_LOWER.get(low_name, brf.name)
        linker.link(brf, dst_dir / "Resource" / target_name)
        mod_brf_stems_lower.add(Path(target_name).stem.lower())

    # 2. Textures (HSNW banners_a.dds preserved by default; normalize uppercase .DDS -> .dds for Linux case-sensitivity)
    renamed_tex_case: list[str] = []
    for tex in selected_textures:
        dst_name = tex.name[:-4] + ".dds" if tex.name.endswith(".DDS") else tex.name
        if dst_name != tex.name:
            renamed_tex_case.append(f"{tex.name}->{dst_name}")
        linker.link(tex, dst_dir / "Textures" / dst_name)

    # 3. Multi-language font isolation
    for lang in ("cns", "cnt", "ru"):
        fdds = bdm.SRC_TEXTURES / "languages" / lang / "font.dds"
        fxml = bdm.SRC_DATA / "languages" / lang / "font_data.xml"
        if fdds.is_file():
            linker.link(fdds, dst_dir / "Textures" / "languages" / lang / "font.dds")
        if fxml.is_file():
            linker.link(fxml, dst_dir / "Data" / "languages" / lang / "font_data.xml")
    def_xml = bdm.SRC_DATA / "languages" / default_font / "font_data.xml"
    def_dds = bdm.SRC_TEXTURES / "languages" / default_font / "font.dds"
    if def_xml.is_file():
        linker.link(def_xml, dst_dir / "Data" / "font_data.xml")
    if def_dds.is_file():
        linker.link(def_dds, dst_dir / "Textures" / "font.dds")

    # 4. Sounds (root Sounds + milu_dead2.ogg alias + DLC quest_cancelled2.ogg + same-series aliases for 6 vanilla-missing sounds)
    for snd in selected_sounds:
        linker.link(snd, dst_dir / "Sounds" / snd.name)
    milu1 = bdm.SRC_SOUNDS / "milu_dead1.ogg"
    if milu1.is_file():
        linker.link(milu1, dst_dir / "Sounds" / "milu_dead2.ogg")
    dlc_quest_snd = bdm.SRC_DLC / "Sounds" / "quest_cancelled2.ogg"
    if dlc_quest_snd.is_file():
        linker.link(dlc_quest_snd, dst_dir / "Sounds" / "quest_cancelled2.ogg")
    sound_aliases = {
        "en_g_1.ogg": "en_g.ogg",
        "hahaha_g.ogg": "hahahaha_1.ogg",
        "qingqiuzudui01.ogg": "qingqiuzy01.ogg",
        "qingqiuzudui02.ogg": "qingqiuzy02.ogg",
        "jianshoudm_woman05.ogg": "jianshoudm_woman04.ogg",
        "tuijinxd_woman03.ogg": "tuijinxd_woman02.ogg",
    }
    for alias_name, target_name in sound_aliases.items():
        src_snd = bdm.SRC_SOUNDS / target_name
        if src_snd.is_file():
            linker.link(src_snd, dst_dir / "Sounds" / alias_name)

    # 5. Music (+ same-series alias & silent placeholder for 2 vanilla-missing tracks)
    mod_music_names: set[str] = set()
    for trk in referenced_music:
        linker.link(trk, dst_dir / "Music" / trk.name)
        mod_music_names.add(trk.name)
    hx_aux_day = bdm.SRC_MUSIC / "hx_aux_1_day.mp3"
    if hx_aux_day.is_file():
        linker.link(hx_aux_day, dst_dir / "Music" / "hx_aux_1_night.mp3")
        mod_music_names.add("hx_aux_1_night.mp3")
    silence_mp3 = UNI_ROOT / "semantics" / "silence_placeholder.mp3"
    if silence_mp3.is_file():
        linker.link(silence_mp3, dst_dir / "Music" / "ZhangNaiSong_JiRang.mp3")
        mod_music_names.add("ZhangNaiSong_JiRang.mp3")

    # 6. Data/ from HSNW
    src_mod_data = bdm.SRC_HSNW / "Data"
    if src_mod_data.is_dir():
        for dp in sorted(src_mod_data.iterdir(), key=lambda p: p.name.lower()):
            if dp.is_file():
                linker.link(dp, dst_dir / "Data" / dp.name)

    # 7. SceneObj (*.sco): deterministic split merge
    h_scos = {
        p.name: p
        for p in (bdm.SRC_HSNW / "SceneObj").glob("*.sco")
        if not p.name.lower().endswith("_bak.sco")
    }
    d_scos = {
        p.name: p
        for p in (bdm.SRC_DLC / "SceneObj").glob("*.sco")
        if not p.name.lower().endswith("_bak.sco")
    }
    sco_stats = {
        "hsnw_only": 0,
        "dlc_only": 0,
        "shared_identical": 0,
        "shared_diff_from_hsnw_sp": [],
        "shared_diff_from_dlc_mp": [],
    }
    for name in sorted(set(h_scos) | set(d_scos)):
        in_h = name in h_scos
        in_d = name in d_scos
        if in_h and not in_d:
            linker.link(h_scos[name], dst_dir / "SceneObj" / name)
            sco_stats["hsnw_only"] += 1
        elif in_d and not in_h:
            linker.link(d_scos[name], dst_dir / "SceneObj" / name)
            sco_stats["dlc_only"] += 1
        else:
            if name in SHARED_DIFF_MP_SCOS:
                linker.link(d_scos[name], dst_dir / "SceneObj" / name)
                sco_stats["shared_diff_from_dlc_mp"].append(name)
            elif name in SHARED_DIFF_SP_SCOS:
                linker.link(h_scos[name], dst_dir / "SceneObj" / name)
                sco_stats["shared_diff_from_hsnw_sp"].append(name)
            else:
                linker.link(h_scos[name], dst_dir / "SceneObj" / name)
                sco_stats["shared_identical"] += 1
    sco_stats["total"] = (
        sco_stats["hsnw_only"]
        + sco_stats["dlc_only"]
        + sco_stats["shared_identical"]
        + len(sco_stats["shared_diff_from_hsnw_sp"])
        + len(sco_stats["shared_diff_from_dlc_mp"])
    )

    # 8. Extra root files
    for extra_name in ("mb_2a.fxo", "mb_2b.fxo", "fx_configuration.h", "postFX.fx", "main.bmp"):
        src_extra = bdm.SRC_HSNW / extra_name
        if not src_extra.is_file():
            src_extra = WORKSPACE / extra_name
        if src_extra.is_file():
            linker.link(src_extra, dst_dir / extra_name)

    # 9. Compiled TXT outputs from unified_module_system/_build_out/ (fresh st_nlink == 1 copies)
    copied_txt = 0
    for tp in sorted(BUILD_OUT.glob("*.txt"), key=lambda p: p.name.lower()):
        if tp.name.lower() in ("music.txt", "sounds.txt"):
            continue
        shutil.copy2(tp, dst_dir / tp.name)
        copied_txt += 1
    # Non-compiled static TXT files from HSNW
    for static_txt in ("map.txt", "game_variables.txt"):
        sp = bdm.SRC_HSNW / static_txt
        if sp.is_file():
            shutil.copy2(sp, dst_dir / static_txt)
            copied_txt += 1

    # 10. Patch module.ini, music.txt, sounds.txt
    ini_stats = _patch_unified_module_ini(
        bdm.SRC_HSNW / "module.ini", dst_dir / "module.ini", mod_brf_stems_lower, allowed_roots
    )
    music_stats = bdm.patch_music_txt(
        BUILD_OUT / "music.txt",
        dst_dir / "music.txt",
        mod_music_files=mod_music_names,
        allowed_mod_roots=allowed_roots,
        dry_run=False,
    )
    sounds_stats = bdm.patch_sounds_txt(
        BUILD_OUT / "sounds.txt",
        dst_dir / "sounds.txt",
        allowed_mod_roots=allowed_roots,
        dry_run=False,
    )

    # 11. Merge & normalize 68 CSV language files
    lang_stats = _merge_and_normalize_languages(
        bdm.SRC_HSNW / "languages",
        bdm.SRC_DLC / "languages",
        dst_dir / "languages",
        known_csv_encodings=compat_meta["known_csv_encodings"],
        allowed_roots=allowed_roots,
    )

    # 12. Mod-local Linux GLSL shaders + switch_shader_profile.py
    glsl_stats = bdm.write_linux_glshaders(dst_dir, allowed_mod_roots=allowed_roots, dry_run=False)
    meta_path = dst_dir / "shader_profile_meta.json"
    switcher_path = dst_dir / "switch_shader_profile.py"
    meta_payload = {
        "mod_label": "UNIFIED",
        "default_profile": shader_profile,
        "hx_techniques": compat_meta["hx_techniques"],
        "instanced_shaders": compat_meta["instanced_shaders"],
        "instanced_material_brfs": compat_meta["instanced_brfs"],
    }
    meta_path.write_text(json.dumps(meta_payload, indent=2) + "\n", encoding="utf-8")
    switcher_path.write_text(bdm.SHADER_SWITCHER_SCRIPT, encoding="utf-8")
    os.chmod(switcher_path, 0o755)

    report = {
        "dst_dir": str(dst_dir),
        "shader_profile": shader_profile,
        "default_font": default_font,
        "counts": {
            "resource_brfs": len(selected_brfs),
            "skipped_brfs": len(skipped_brfs),
            "textures": len(selected_textures),
            "sounds": len(selected_sounds) + 2,  # + milu_dead2.ogg + quest_cancelled2.ogg
            "music": len(mod_music_names),
            "scene_obj_sco": sco_stats["total"],
            "txt_files": copied_txt + 2,
            "csv_files": lang_stats["csv_total"],
        },
        "linker_stats": linker.stats,
        "sco_split": sco_stats,
        "module_ini_patch": ini_stats,
        "music_txt_patch": music_stats,
        "sounds_txt_patch": sounds_stats,
        "languages_patch": lang_stats,
        "glsl_patch": glsl_stats,
    }
    rep_path = UNI_ROOT / "unified_mod_build_report.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Unified Mod built -> {dst_dir}")
    print(json.dumps(report["counts"], indent=2, ensure_ascii=False))
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dst", type=Path, default=DEFAULT_DST)
    ap.add_argument("--shader-profile", choices=("wse2", "linux_1hx", "linux_full"), default="wse2")
    ap.add_argument("--default-font", choices=("cns", "cnt", "ru"), default="cns")
    ap.add_argument("--force", action="store_true", default=True)
    args = ap.parse_args()
    build_unified_mod(args.dst, args.shader_profile, args.default_font, args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
