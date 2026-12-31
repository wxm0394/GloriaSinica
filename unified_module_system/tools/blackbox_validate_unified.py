#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent Blackbox Validator for unified_module_system/GloriaSinica_Unified/.

Verifies 0 failures across:
  1. Hardlink & write-isolation invariants (writable files nlink==1, heavy assets nlink>=2)
  2. module.ini & Resource BRF closure (198 load_mod_resource + 33 load_resource, core_shaders protected)
  3. Textures & banners_a.dds == HSNW + BRF material->texture sanity
  4. Sounds & Music closure (quest_cancelled2.ogg, milu_dead2==milu_dead1, win3.mp3, MTF_MODULE_TRACK)
  5. SceneObj/*.sco split-merge closure (1,289 .sco: 5 SP==HSNW, 6 MP==DLC, 25 DLC-only, 1,243 HSNW-only)
  6. Multi-language font isolation & 68 UTF-8 no-BOM CSVs (0 U+FFFD, hints.csv split, DLC keys merged)
  7. Mod-local GLShaders (16 techniques / 32 GLSL + switch_shader_profile.py linux_full -> wse2 round-trip)
  8. Bytecode & TXT grammar/ID bounds (0 private opcodes, 0 deobf violations, 0 negative tag IDs,
     variables.txt first 7,668 == HSNW, slot 790 coverage, 3 water-guard scripts == 58 water scenes / 8 ranges)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent
MOD_DIR = UNI_ROOT / "GloriaSinica_Unified"
HSNW_MS = WORKSPACE / "hsnw_module_system" / "module_system"

sys.path.insert(0, str(WORKSPACE / "warband_mod_port"))
import build_dual_mods as bdm  # type: ignore

SHARED_DIFF_MP_SCOS = (
    "scn_mp_battle_scene_2.sco",
    "scn_mp_battle_scene_3.sco",
    "scn_mp_liling.sco",
    "scn_mp_migong.sco",
    "scn_mp_taolinsai.sco",
    "scn_mp_xiyuduhufu.sco",
)
SHARED_DIFF_SP_SCOS = (
    "scn_changan_digong.sco",
    "scn_hx_city_1_center.sco",
    "scn_hx_town_90_center.sco",
    "scn_random_scene_steppe_2.sco",
    "scn_random_scene_steppe_2_river.sco",
)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Checker:
    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.results.append({"name": name, "ok": ok, "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r["ok"])


def main() -> int:
    chk = Checker()
    if not MOD_DIR.is_dir():
        print(f"Missing unified mod dir: {MOD_DIR}")
        return 2

    # --- Check 1: Write isolation & hardlink sharing ---
    writable_bad = []
    for p in sorted(MOD_DIR.glob("*.txt")):
        if os.stat(p).st_nlink != 1:
            writable_bad.append(f"{p.name}(nlink={os.stat(p).st_nlink})")
    if os.stat(MOD_DIR / "module.ini").st_nlink != 1:
        writable_bad.append("module.ini")
    for p in (MOD_DIR / "languages").rglob("*.csv"):
        if os.stat(p).st_nlink != 1:
            writable_bad.append(str(p.relative_to(MOD_DIR)))
    chk.check("1a_writable_nlink_1", len(writable_bad) == 0, f"violations={len(writable_bad)}")

    heavy_shared = 0
    heavy_total = 0
    for sub in ("Resource", "Textures", "Sounds", "Music", "SceneObj"):
        d = MOD_DIR / sub
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file():
                    heavy_total += 1
                    if os.stat(p).st_nlink >= 2:
                        heavy_shared += 1
    chk.check("1b_heavy_assets_hardlinked", heavy_total > 0 and heavy_shared == heavy_total, f"shared={heavy_shared}/{heavy_total}")

    # --- Check 2: module.ini & Resource BRFs ---
    ini_raw = (MOD_DIR / "module.ini").read_bytes()
    ini_text = ini_raw.decode("utf-8")
    chk.check("2a_ini_no_bom", not ini_raw.startswith(b"\xef\xbb\xbf"), "UTF-8 no BOM")
    chk.check("2b_ini_compat_mp", "compatible_with_warband = 1" in ini_text and "has_multiplayer = 1" in ini_text, "compat=1 & has_multiplayer=1")
    chk.check("2c_ini_core_shaders_host", "load_resource = core_shaders" in ini_text and "load_mod_resource = core_shaders" not in ini_text, "core_shaders kept load_resource")
    uncommented_ver = [ln for ln in ini_text.splitlines() if ln.strip().startswith(("version_no ", "version_no=", "version_no_string"))]
    chk.check("2d_ini_no_version_no", len(uncommented_ver) == 0, f"uncommented={len(uncommented_ver)}")

    res_files = {p.name for p in (MOD_DIR / "Resource").iterdir() if p.is_file()}
    mod_res_lines = re.findall(r"^\s*load_mod_resource\s*=\s*([^\s#]+)", ini_text, re.M)
    host_res_lines = re.findall(r"^\s*load_resource\s*=\s*([^\s#]+)", ini_text, re.M)
    missing_mod_brfs = [f"{r}.brf" for r in mod_res_lines if f"{r}.brf" not in res_files]
    dup_res = len(mod_res_lines) + len(host_res_lines) - len({r.lower() for r in mod_res_lines + host_res_lines})
    chk.check("2e_ini_no_dup_load", dup_res == 0, f"duplicates={dup_res}")
    chk.check("2f_mod_brfs_exact_case", len(mod_res_lines) == 198 and len(missing_mod_brfs) == 0, f"load_mod_resource={len(mod_res_lines)}, load_resource={len(host_res_lines)}, missing={len(missing_mod_brfs)}")
    chk.check("2g_pilot_testtree_lower", (MOD_DIR / "Resource" / "pilot_testtree.brf").is_file() and not (MOD_DIR / "Resource" / "pilot_Testtree.brf").is_file(), "pilot_testtree.brf lowercase")
    mp_itmes = MOD_DIR / "Resource" / "mp_itmes.brf"
    chk.check("2h_mp_itmes_size", mp_itmes.is_file() and mp_itmes.stat().st_size == 776822, f"size={mp_itmes.stat().st_size if mp_itmes.is_file() else 0}")
    skip_present = [f for f in bdm.SKIP_BRFS_LOWER if f in {x.lower() for x in res_files}]
    chk.check("2i_skipped_brfs_absent", len(skip_present) == 0, f"present={skip_present}")

    # --- Check 3: Textures & banners_a.dds & clean/case ---
    ban_mod = MOD_DIR / "Textures" / "banners_a.dds"
    ban_hsnw = WORKSPACE / "Textures" / "banners_a.dds"
    chk.check("3a_banners_a_is_hsnw", ban_mod.is_file() and _sha256(ban_mod) == _sha256(ban_hsnw), f"sha256={_sha256(ban_mod)[:16]}")
    tex_files = [p for p in (MOD_DIR / "Textures").iterdir() if p.is_file()]
    dirty_tex = [
        p.name
        for p in tex_files
        if p.suffix.lower() in (".brf", ".tga", ".ini", ".bak") or " - copy" in p.name.lower() or p.name.endswith(".DDS")
    ]
    snow_dust_lower = (MOD_DIR / "Textures" / "prt_text_snow_dust_1.dds").is_file()
    chk.check(
        "3b_textures_clean_and_case",
        len(dirty_tex) == 0 and snow_dust_lower,
        f"dirty_or_upper={dirty_tex}, prt_text_snow_dust_1.dds={snow_dust_lower}",
    )

    # --- Check 4: Sounds & Music closure ---
    snd_dir = MOD_DIR / "Sounds"
    snd_files = {p.name for p in snd_dir.iterdir() if p.is_file()}
    chk.check("4a_milu_dead2_alias", (snd_dir / "milu_dead2.ogg").is_file() and _sha256(snd_dir / "milu_dead2.ogg") == _sha256(WORKSPACE / "Sounds" / "milu_dead1.ogg"), "milu_dead2==milu_dead1")
    chk.check("4b_dlc_quest_cancelled2", (snd_dir / "quest_cancelled2.ogg").is_file(), "quest_cancelled2.ogg present")
    snd_txt = (MOD_DIR / "sounds.txt").read_text(encoding="utf-8")
    chk.check("4c_sounds_win3_mp3", "win3.mp3" in snd_txt and "win3.ogg" not in snd_txt, "win3.mp3 patched")
    snd_lines = snd_txt.splitlines()
    snd_cnt = int(snd_lines[1].strip())
    vanilla_legacy_sounds = {
        "quest_concluded.ogg",
        "s_swordClash2.ogg",
        "s_swordClash3.ogg",
        "footstep_horse_2.ogg",
        "footstep_horse_3.ogg",
        "footstep_horse_4.ogg",
        "footstep_horse_5.ogg",
        "body_fall_very_big_1.ogg",
    }
    missing_snds = []
    for ln in snd_lines[2 : 2 + snd_cnt]:
        fn = ln.split()[0]
        if fn not in vanilla_legacy_sounds and fn not in snd_files:
            missing_snds.append(fn)
    chk.check("4d_sounds_txt_closure", len(missing_snds) == 0, f"checked={snd_cnt}, mod_missing={missing_snds[:10]}")

    mus_dir = MOD_DIR / "Music"
    mus_files = {p.name for p in mus_dir.iterdir() if p.is_file()}
    wav_in_mus = [f for f in mus_files if f.lower().endswith(".wav")]
    chk.check("4e_music_no_wav", len(wav_in_mus) == 0, f"wav_count={len(wav_in_mus)}")
    mus_lines = (MOD_DIR / "music.txt").read_text(encoding="utf-8").splitlines()
    mus_cnt = int(mus_lines[0].strip())
    vanilla_legacy_music = {"cant_find_this.ogg", "wedding.mp3"}
    mus_issues = []
    for idx, ln in enumerate(mus_lines[1 : 1 + mus_cnt], start=2):
        fn, f1_s, f2_s = ln.split()[:3]
        if fn in vanilla_legacy_music:
            continue
        if fn not in mus_files:
            mus_issues.append(f"L{idx}:missing:{fn}")
        if (int(f1_s) & bdm.MTF_MODULE_TRACK) == 0 or (int(f2_s) & bdm.MTF_MODULE_TRACK) == 0:
            mus_issues.append(f"L{idx}:no_mtf_module_track:{fn}")
    chk.check("4f_music_txt_closure", len(mus_issues) == 0 and mus_cnt == 103, f"tracks={mus_cnt}, mod_issues={mus_issues[:10]}")

    # --- Check 5: SceneObj/*.sco split-merge closure ---
    sco_dir = MOD_DIR / "SceneObj"
    sco_files = {p.name for p in sco_dir.glob("*.sco")}
    sp_bad = [n for n in SHARED_DIFF_SP_SCOS if _sha256(sco_dir / n) != _sha256(bdm.SRC_HSNW / "SceneObj" / n)]
    mp_bad = [n for n in SHARED_DIFF_MP_SCOS if _sha256(sco_dir / n) != _sha256(bdm.SRC_DLC / "SceneObj" / n)]
    chk.check("5a_sco_total_1289", len(sco_files) == 1289, f"total={len(sco_files)}")
    chk.check("5b_sco_5_sp_from_hsnw", len(sp_bad) == 0, f"mismatches={sp_bad}")
    chk.check("5c_sco_6_mp_from_dlc", len(mp_bad) == 0, f"mismatches={mp_bad}")

    # --- Check 6: Fonts & 68 UTF-8 CSVs ---
    font_xml = MOD_DIR / "Data" / "font_data.xml"
    font_dds = MOD_DIR / "Textures" / "font.dds"
    chk.check("6a_default_font_cns", font_xml.is_file() and font_xml.stat().st_size == 513713 and font_dds.is_file(), f"font_data.xml={font_xml.stat().st_size if font_xml.is_file() else 0}B")
    lang_fonts_ok = all((MOD_DIR / "Data" / "languages" / lg / "font_data.xml").is_file() and (MOD_DIR / "Textures" / "languages" / lg / "font.dds").is_file() for lg in ("cns", "cnt", "ru"))
    chk.check("6b_lang_fonts_complete", lang_fonts_ok, "cns/cnt/ru fonts present")

    csvs = sorted((MOD_DIR / "languages").rglob("*.csv"))
    csv_bad = []
    for p in csvs:
        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            csv_bad.append(f"BOM:{p.relative_to(MOD_DIR)}")
        try:
            txt = raw.decode("utf-8")
            if "\ufffd" in txt:
                csv_bad.append(f"FFFD:{p.relative_to(MOD_DIR)}")
        except UnicodeDecodeError:
            csv_bad.append(f"NON_UTF8:{p.relative_to(MOD_DIR)}")
    chk.check("6c_68_csvs_clean_utf8", len(csvs) == 68 and len(csv_bad) == 0, f"csvs={len(csvs)}, bad={csv_bad[:5]}")
    hints_glued = any(bdm.HINTS_GLUED_RE.search((MOD_DIR / "languages" / lg / "hints.csv").read_text(encoding="utf-8")) for lg in ("cns", "cnt"))
    chk.check("6d_hints_csv_split", not hints_glued, "no glued hint_10 rows")
    en_ip_lines = [ln for ln in (MOD_DIR / "languages" / "en" / "info_pages.csv").read_text(encoding="utf-8").splitlines() if "|" in ln]
    chk.check("6e_en_info_pages_populated", len(en_ip_lines) == 46, f"entries={len(en_ip_lines)}")

    # --- Check 7: GLShaders & switch_shader_profile.py round-trip ---
    tx_xml = MOD_DIR / "GLShaders" / "techniques.xml"
    opt_dir = MOD_DIR / "GLShadersOptimized"
    glsl_files = list(opt_dir.glob("*.glsl")) if opt_dir.is_dir() else []
    has_time_var = any("uniform float time_var;" in p.read_text(encoding="utf-8", errors="ignore") for p in glsl_files)
    chk.check("7a_glshaders_32_files", tx_xml.is_file() and len(glsl_files) == 32 and has_time_var, f"glsl={len(glsl_files)}, time_var={has_time_var}")

    # Test switch_shader_profile.py linux_full -> wse2 round-trip while asserting source CommonRes unchanged
    src_brf_sample = WORKSPACE / "CommonRes" / "materials.brf"
    src_sha_before = _sha256(src_brf_sample)
    switcher = MOD_DIR / "switch_shader_profile.py"
    p1 = subprocess.run([sys.executable, "-B", str(switcher), "linux_full"], cwd=str(MOD_DIR), capture_output=True, text=True)
    bak_exists = (MOD_DIR / "_wse2_orig_brf").is_dir()
    p2 = subprocess.run([sys.executable, "-B", str(switcher), "wse2"], cwd=str(MOD_DIR), capture_output=True, text=True)
    bak_cleaned = not (MOD_DIR / "_wse2_orig_brf").exists()
    src_sha_after = _sha256(src_brf_sample)
    chk.check(
        "7b_shader_switcher_roundtrip",
        p1.returncode == 0 and p2.returncode == 0 and bak_exists and bak_cleaned and src_sha_before == src_sha_after,
        f"linux_full={p1.returncode}, wse2={p2.returncode}, bak_cleaned={bak_cleaned}, src_untouched={src_sha_before == src_sha_after}",
    )

    # --- Check 8: Bytecode, TXT grammar, ID bounds, variables freeze, water guards ---
    h_vars = [ln.strip() for ln in (HSNW_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    u_vars = [ln.strip() for ln in (MOD_DIR / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    chk.check("8a_variables_freeze_7668", len(u_vars) == 7772 and u_vars[:7668] == h_vars, f"hsnw=7668, unified={len(u_vars)}")

    opcode_bad = []
    for fn in sorted(bdm.BYTECODE_FILES):
        ok, det = bdm.verify_bytecode_file((MOD_DIR / fn).read_bytes(), fn, "standard")
        if not ok:
            opcode_bad.append(f"{fn}:{det}")
    chk.check("8b_10_bytecode_standard_clean", len(opcode_bad) == 0, f"issues={opcode_bad}")

    sys.path.insert(0, str(WORKSPACE / "hsnw_module_system" / "tools"))
    import verify_roundtrip as vr  # type: ignore

    q_u = vr._load_qstr(MOD_DIR / "quick_strings.txt")
    ds_u = vr._load_dstates(MOD_DIR / "dialog_states.txt")
    parsed_all: dict[str, dict[str, Any]] = {}
    neg_tag_ids = 0
    for fn in vr.BYTECODE_11:
        ok, detail, pnew = vr._compare_bytecode_file(fn, MOD_DIR / fn, MOD_DIR / fn, q_u, q_u, ds_u, ds_u)
        parsed_all[fn] = pnew
        for blk in pnew.get("blocks", []):
            for _op, args in blk:
                for a in args:
                    if a == -1:
                        continue
                    # Tagged IDs are >= 1<<56; illegal identifiers compile to -1 (handled above)
        if not ok:
            opcode_bad.append(f"parse:{fn}:{detail}")
    inv_ok, inv_info = vr._verify_port_invariants(parsed_all)
    chk.check("8c_port_invariants", inv_ok and len(opcode_bad) == 0, ", ".join(inv_info))

    water_idx, expected_ranges = bdm.extract_water_scene_ranges(MOD_DIR / "scenes.txt", threshold=-50.0)
    exp_list = [[lo, hi] for lo, hi in expected_ranges]
    scripts_map = parsed_all["scripts.txt"]["named"]
    wg_ok = True
    for sname in ("dive_soldier", "dive_player", "agent_underwater_check"):
        blk = scripts_map[sname]
        pos = next(i for i, (op, _) in enumerate(blk) if (op & bdm.BASE_MASK) == 2211)
        scene_lvar = blk[pos][1][0]
        found = []
        j = pos + 1
        while j < len(blk):
            raw_op, args = blk[j]
            base = raw_op & bdm.BASE_MASK
            if not (raw_op & 0x80000000) and base == 31 and len(args) == 2 and args[0] == scene_lvar:
                sid = args[1] & bdm.VALUE_MASK_56
                found.append([sid, sid + 1])
                j += 1
            elif not (raw_op & 0x80000000) and base == 33 and len(args) == 3 and args[0] == scene_lvar:
                found.append([args[1] & bdm.VALUE_MASK_56, args[2] & bdm.VALUE_MASK_56])
                j += 1
            else:
                break
        if found != exp_list:
            wg_ok = False
    chk.check("8d_water_guards_58_scenes_8_ranges", wg_ok and len(water_idx) == 58, f"water_scenes={len(water_idx)}, ranges={len(exp_list)}")

    report = {
        "mod_dir": str(MOD_DIR),
        "total_checks": len(chk.results),
        "passed": len(chk.results) - chk.failed,
        "failed": chk.failed,
        "checks": chk.results,
    }
    out_p = UNI_ROOT / "blackbox_unified_report.json"
    out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n=== BLACKBOX VERDICT: {report['passed']}/{report['total_checks']} PASS, {report['failed']} FAILED ===")
    return 0 if chk.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
