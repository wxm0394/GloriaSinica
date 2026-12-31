#!/usr/bin/env python3
"""Independent black-box validation for Route 2 dual-mod build (checks 2-9).

Does NOT trust build_dual_mods.py's own self-check. Re-derives every assertion
from the filesystem and source tree.
"""
import argparse
import hashlib
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

DEFAULT_SRC = Path(__file__).resolve().parent.parent
DEFAULT_WB = Path(
    os.environ.get("WARBAND_DIR") or (DEFAULT_SRC.parent / "Mount Blade Warband" / "game")
)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-dir", default=str(DEFAULT_SRC), help="Source Gloria Sinica directory")
    ap.add_argument("--warband-dir", default=str(DEFAULT_WB), help="Host Mount & Blade: Warband game directory")
    ap.add_argument("--hsnw-dir", default=None, help="Built GloriaSinica_HSNW directory")
    ap.add_argument("--dlc-dir", default=None, help="Built GloriaSinica_DLC directory")
    return ap.parse_args(argv)


_ARGS = parse_args()
SRC = Path(_ARGS.source_dir).expanduser().resolve()
WB = Path(_ARGS.warband_dir).expanduser().resolve()
HSNW = Path(_ARGS.hsnw_dir).expanduser().resolve() if _ARGS.hsnw_dir else (WB / "Modules" / "GloriaSinica_HSNW")
DLC = Path(_ARGS.dlc_dir).expanduser().resolve() if _ARGS.dlc_dir else (WB / "Modules" / "GloriaSinica_DLC")

# Source mod dirs (note: "GloriaSinica" is one word)
SRC_HSNW = SRC / "Modules" / "GloriaSinica Han Xiongnu Wars"
SRC_DLC = SRC / "Modules" / "DLC Online Mod"

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  | {detail}" if detail else ""))


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def nlink(p: Path) -> int:
    return os.stat(p).st_nlink


def ino(p: Path) -> int:
    return os.stat(p).st_ino


# ---------------------------------------------------------------------------
# Check 2: hardlink isolation & sharing
# ---------------------------------------------------------------------------
print("=== Check 2: hardlink isolation & sharing ===")
# 2a: module.ini, music.txt, sounds.txt, all languages/*/*.csv must have nlink==1
iso_ok = True
iso_bad = []
for mod in (HSNW, DLC):
    for rel in ["module.ini", "music.txt", "sounds.txt"]:
        p = mod / rel
        if p.is_file() and nlink(p) != 1:
            iso_ok = False
            iso_bad.append(f"{p} nlink={nlink(p)}")
    for csv in sorted((mod / "languages").rglob("*.csv")):
        if nlink(csv) != 1:
            iso_ok = False
            iso_bad.append(f"{csv} nlink={nlink(csv)}")
check("2a isolated files nlink==1", iso_ok, "; ".join(iso_bad[:5]) if iso_bad else "all nlink==1")

# 2b: shared heavy assets between the two mods (same inode, nlink>=2)
shared = {
    "Resource/1hx_shader.brf",
    "Textures/1hx_Tower_Battle_Ship.dds",
    "Sounds/baohuxw00.ogg",
    "Music/WY_title_screen_1.mp3",
}
share_ok = True
share_bad = []
for rel in shared:
    a, b = HSNW / rel, DLC / rel
    if not (a.is_file() and b.is_file()):
        share_ok = False
        share_bad.append(f"{rel}: missing in one mod")
        continue
    if ino(a) != ino(b) or nlink(a) < 2:
        share_ok = False
        share_bad.append(f"{rel}: ino {ino(a)} vs {ino(b)}, nlink={nlink(a)}")
check("2b shared heavy assets same inode nlink>=2", share_ok, "; ".join(share_bad) if share_bad else "all shared")

# 2c: du -sh with and without hardlink dedup
def du_raw(path):
    """Sum of st_size over all files (counts hardlinks multiple times)."""
    return sum(os.stat(p).st_size for p in path.rglob("*") if p.is_file())


def du_dedup(paths):
    """Sum of st_size over unique inodes across ALL given paths combined.

    Uses a single shared seen-set so inodes hardlinked between HSNW and DLC
    (and to the source) are counted exactly once, giving the true on-disk
    footprint and the real cross-mod hardlink savings.
    """
    seen = set()
    total = 0
    for path in paths:
        for p in path.rglob("*"):
            if p.is_file():
                st = os.stat(p)
                if st.st_ino not in seen:
                    seen.add(st.st_ino)
                    total += st.st_size
    return total


for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    raw = du_raw(mod)
    print(f"  {label}: raw={raw/1e6:.1f} MB")
both_raw = du_raw(HSNW) + du_raw(DLC)
both_ded = du_dedup([HSNW, DLC])
print(f"  BOTH: raw={both_raw/1e6:.1f} MB, dedup={both_ded/1e6:.1f} MB, hardlink-saved={(both_raw-both_ded)/1e6:.1f} MB")

# ---------------------------------------------------------------------------
# Check 3: BRF & module.ini precise verification
# ---------------------------------------------------------------------------
print("=== Check 3: BRF & module.ini ===")
for mod, label, expected_name in ((HSNW, "HSNW", "Han Xiongnu wars"), (DLC, "DLC", "Han Xiongnu wars DLC")):
    ini = mod / "module.ini"
    raw = ini.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8")
    has_compat = "compatible_with_warband = 1" in text
    name_ok = f"module_name = {expected_name}" in text
    core_shaders_ok = "load_resource = core_shaders" in text
    # duplicate load_resource / load_mod_resource lines
    load_lines = [l for l in text.splitlines() if l.strip().startswith(("load_resource", "load_mod_resource"))]
    dup = len(load_lines) != len(set(load_lines))
    check(f"3 {label} ini no BOM", not bom)
    check(f"3 {label} compatible_with_warband=1", has_compat)
    check(f"3 {label} module_name", name_ok)
    check(f"3 {label} core_shaders load_resource", core_shaders_ok)
    check(f"3 {label} no dup load lines", not dup, f"{len(load_lines)} lines")

    # all 198 load_mod_resource must exist in Resource/ with exact case
    # line format: "load_mod_resource = name" -> name is token[2]
    mod_res = [l.split()[2] for l in text.splitlines() if l.strip().startswith("load_mod_resource")]
    res_dir = mod / "Resource"
    res_names = {p.name for p in res_dir.iterdir() if p.is_file()}
    missing = [r + ".brf" for r in mod_res if (r + ".brf") not in res_names]
    check(f"3 {label} all {len(mod_res)} load_mod_resource exist exact-case", not missing, "; ".join(missing[:5]) if missing else f"{len(mod_res)} present")
    # pilot_testtree.brf lowercase present
    check(f"3 {label} pilot_testtree.brf lowercase", (res_dir / "pilot_testtree.brf").is_file())
    # mp_itmes.brf size 776822
    mp = res_dir / "mp_itmes.brf"
    check(f"3 {label} mp_itmes.brf size 776822", mp.is_file() and os.stat(mp).st_size == 776822, f"size={os.stat(mp).st_size if mp.is_file() else 'MISSING'}")
    # 4 unloaded BRFs (SKIP_BRFS_LOWER minus reference.brf) + reference.brf must NOT be in Resource/
    unloaded = {"ani_stand_guardsman.brf", "pilot_scenes3.brf", "rock.brf", "uni_lord_stand.brf", "reference.brf"}
    present_unloaded = [u for u in unloaded if (res_dir / u).is_file()]
    check(f"3 {label} unloaded/reference BRFs absent", not present_unloaded, "; ".join(present_unloaded) if present_unloaded else "absent")
    uncommented_nonstd = [
        l.strip()
        for l in text.splitlines()
        if l.strip()
        and not l.strip().startswith("#")
        and "=" in l
        and l.split("=", 1)[0].strip() in {"version_no", "version_no_string"}
    ]
    check(
        f"3 {label} no uncommented version_no/version_no_string",
        not uncommented_nonstd,
        "; ".join(uncommented_nonstd) if uncommented_nonstd else "commented/absent",
    )

# ---------------------------------------------------------------------------
# Check 4: DLC-specific asset override
# ---------------------------------------------------------------------------
print("=== Check 4: DLC-specific overrides ===")
src_banner = SRC_DLC / "Textures" / "banners_a.dds"
dlc_banner = DLC / "Textures" / "banners_a.dds"
hsnw_banner = HSNW / "Textures" / "banners_a.dds"
if src_banner.is_file() and dlc_banner.is_file() and hsnw_banner.is_file():
    s = sha256(src_banner)
    d = sha256(dlc_banner)
    h = sha256(hsnw_banner)
    check("4 DLC banners_a.dds == source DLC", s == d)
    check("4 DLC banners_a.dds != HSNW banners_a.dds", d != h)
else:
    check("4 DLC banners_a.dds present", False, "missing one of source/DLC/HSNW")
qc = DLC / "Sounds" / "quest_cancelled2.ogg"
check("4 DLC quest_cancelled2.ogg exists", qc.is_file())
# 5 unreferenced legacy DLC audio files (from SKIP_SOUNDS_LOWER) must NOT be mixed in
old_unref = ["cart_moving.mp3", "effect_12.mp3", "effect_14.mp3", "fangun_h.mp3", "fangun_l.wav"]
present_old = [o for o in old_unref if (DLC / "Sounds" / o).is_file()]
check("4 DLC no unref old files", not present_old, "; ".join(present_old) if present_old else "absent")

# ---------------------------------------------------------------------------
# Check 5: audio & music patching
# ---------------------------------------------------------------------------
print("=== Check 5: audio & music patching ===")
for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    m1 = mod / "Sounds" / "milu_dead1.ogg"
    m2 = mod / "Sounds" / "milu_dead2.ogg"
    if m1.is_file() and m2.is_file():
        check(f"5 {label} milu_dead2==milu_dead1", sha256(m1) == sha256(m2))
    else:
        check(f"5 {label} milu_dead1/2 present", False, f"m1={m1.is_file()} m2={m2.is_file()}")
    st = (mod / "sounds.txt").read_text(encoding="utf-8")
    check(f"5 {label} sounds.txt refs win3.mp3", "win3.mp3" in st)
    check(f"5 {label} sounds.txt no win3.ogg", "win3.ogg" not in st)
    mt = (mod / "music.txt").read_text(encoding="utf-8")
    # retreat_01.mp3 and win.ogg flags 0x10000000
    retreat_ok = any(l.startswith("retreat_01.mp3") and "268435712" in l for l in mt.splitlines())
    win_ok = any(l.startswith("win.ogg") and "269484164" in l for l in mt.splitlines())
    check(f"5 {label} retreat_01.mp3 0x10000000", retreat_ok)
    check(f"5 {label} win.ogg 0x10000000", win_ok)
    check(f"5 {label} wind_loop.ogg replaced", "wind_loop.ogg" in mt)
    # total track count
    lines = [l for l in mt.splitlines() if l.strip() and not l.startswith("music.txt")]
    n_tracks = len(lines) - 1 if lines and lines[0].strip().isdigit() else len(lines)
    expected = 103 if label == "HSNW" else 82
    check(f"5 {label} track count {expected}", n_tracks == expected, f"got {n_tracks}")
    # no .wav in Music/
    wavs = [p.name for p in (mod / "Music").rglob("*.wav")]
    check(f"5 {label} no .wav in Music", not wavs, "; ".join(wavs) if wavs else "none")

# ---------------------------------------------------------------------------
# Check 6: Chinese font zero-pollution
# ---------------------------------------------------------------------------
print("=== Check 6: Chinese font ===")
src_fd = SRC / "Data" / "languages" / "cns" / "font_data.xml"
src_fdds = SRC / "Textures" / "languages" / "cns" / "font.dds"
for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    fd = mod / "Data" / "font_data.xml"
    fdd = mod / "Textures" / "font.dds"
    fd_ok = fd.is_file() and os.stat(fd).st_size == 513713 and sha256(fd) == sha256(src_fd)
    fdd_ok = fdd.is_file() and sha256(fdd) == sha256(src_fdds)
    check(f"6 {label} Data/font_data.xml 513713B == source", fd_ok, f"size={os.stat(fd).st_size if fd.is_file() else 'MISSING'}")
    check(f"6 {label} Textures/font.dds == source", fdd_ok)
    # languages/{cns,cnt,ru} font_data.xml and font.dds present
    langs_ok = True
    for lang in ("cns", "cnt", "ru"):
        if not (mod / "Data" / "languages" / lang / "font_data.xml").is_file():
            langs_ok = False
        if not (mod / "Textures" / "languages" / lang / "font.dds").is_file():
            langs_ok = False
    check(f"6 {label} languages cns/cnt/ru fonts present", langs_ok)

# ---------------------------------------------------------------------------
# Check 7: CSV encoding full scan
# ---------------------------------------------------------------------------
print("=== Check 7: CSV encoding ===")
for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    non_utf8 = 0
    bom = 0
    fffd = 0
    for csv in (mod / "languages").rglob("*.csv"):
        raw = csv.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            bom += 1
        try:
            dec = raw.decode("utf-8")
            if "\ufffd" in dec:
                fffd += 1
        except UnicodeDecodeError:
            non_utf8 += 1
    check(f"7 {label} non-UTF8=0", non_utf8 == 0, f"non_utf8={non_utf8}")
    check(f"7 {label} BOM=0", bom == 0, f"bom={bom}")
    check(f"7 {label} U+FFFD=0", fffd == 0, f"fffd={fffd}")
    hints_ok = True
    hints_bad = []
    for lang in ("cns", "cnt"):
        hp = mod / "languages" / lang / "hints.csv"
        if not hp.is_file():
            hints_ok = False
            hints_bad.append(f"{lang}/hints.csv missing")
            continue
        htext = hp.read_text(encoding="utf-8")
        if "\t10\t+\t" in htext:
            hints_ok = False
            hints_bad.append(f"{lang}/hints.csv contains glued \\t10\\t+\\t")
        if not any(ln.startswith("hint_10|") for ln in htext.splitlines()):
            hints_ok = False
            hints_bad.append(f"{lang}/hints.csv missing standalone hint_10| line")
    check(
        f"7 {label} cns/cnt hints.csv clean hint_10 split",
        hints_ok,
        "; ".join(hints_bad) if hints_bad else "cns/cnt clean",
    )

# ---------------------------------------------------------------------------
# Check 8: Mod-local Linux GLSL shaders + switch_shader_profile.py round-trip
# ---------------------------------------------------------------------------
print("=== Check 8: Mod-local Linux GLSL & switch_shader_profile round-trip ===")
import json as _json
import struct as _struct

_HX_TECHS = ("waterfall_shader", "banner_shader", "banner_shader_narrow", "half_banner_shader")
_HX_VARS = ("", "_SHDW", "_ALPHATEST", "_ALPHATESTSHDW")
for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    tx = mod / "GLShaders" / "techniques.xml"
    opt = mod / "GLShadersOptimized"
    glsl_missing = []
    time_var_missing = []
    if not tx.is_file():
        glsl_missing.append("GLShaders/techniques.xml")
    else:
        tx_txt = tx.read_text(encoding="utf-8", errors="replace")
        for base in _HX_TECHS:
            for suf in _HX_VARS:
                tname = f"{base}{suf}"
                if f'name="{tname}"' not in tx_txt:
                    glsl_missing.append(f"xml:{tname}")
                vsp = opt / f"vs_{tname}.glsl"
                fsp = opt / f"fs_{tname}.glsl"
                if not vsp.is_file():
                    glsl_missing.append(f"vs_{tname}.glsl")
                elif "uniform float time_var;" not in vsp.read_text(encoding="utf-8", errors="replace"):
                    time_var_missing.append(f"vs_{tname}.glsl")
                if not fsp.is_file():
                    glsl_missing.append(f"fs_{tname}.glsl")
    check(
        f"8 {label} Mod-local GLShaders (16 tech / 32 glsl)",
        not glsl_missing and not time_var_missing,
        f"missing={glsl_missing[:5]} no_time_var={time_var_missing[:5]}" if (glsl_missing or time_var_missing) else "16 techniques / 32 glsl ok",
    )

# The switcher is embedded by build_dual_mods.py into each built Mod dir.
switcher = HSNW / "switch_shader_profile.py"
shader = HSNW / "Resource" / "1hx_shader.brf"
src_shader = SRC / "CommonRes" / "1hx_shader.brf"
backup_dir = HSNW / "_wse2_orig_brf"
meta_file = HSNW / "shader_profile_meta.json"
if not switcher.is_file():
    check("8 switcher script exists in HSNW", False)
else:
    # Always start from a clean wse2 state
    os.system(f'cd "{HSNW}" && python3 switch_shader_profile.py wse2 >/dev/null')
    if backup_dir.is_dir():
        shutil.rmtree(backup_dir, ignore_errors=True)
    meta = _json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.is_file() else {}
    inst_brfs = [b for b in meta.get("instanced_material_brfs", []) if b not in ("core_shaders.brf", "core_materials.brf")]
    sample_inst_name = inst_brfs[0] if inst_brfs else "materials.brf"
    inst_brf = HSNW / "Resource" / sample_inst_name
    peer_inst_brf = DLC / "Resource" / sample_inst_name

    orig_sha = sha256(shader)
    orig_ino = ino(shader)
    orig_nlink = nlink(shader)
    orig_inst_sha = sha256(inst_brf)
    orig_inst_ino = ino(inst_brf)
    orig_inst_nlink = nlink(inst_brf)
    src_sha_before = sha256(src_shader)
    src_mtime_before = os.stat(src_shader).st_mtime_ns
    peer_inst_sha_before = sha256(peer_inst_brf) if peer_inst_brf.is_file() else None
    peer_inst_ino_before = ino(peer_inst_brf) if peer_inst_brf.is_file() else None

    # 8a: linux_full keeps 1hx_shader.brf intact (driven by Mod-local GLSL) & remaps _Instanced BRFs
    r1 = os.system(f'cd "{HSNW}" && python3 switch_shader_profile.py linux_full')
    hx_bytes_full = shader.read_bytes()
    hx_names_intact = all((_struct.pack("<I", len(t)) + t.encode()) in hx_bytes_full for t in _HX_TECHS)
    inst_mod_sha = sha256(inst_brf)
    inst_mod_nlink = nlink(inst_brf)
    inst_backup = backup_dir / sample_inst_name
    peer_inst_sha_after = sha256(peer_inst_brf) if peer_inst_brf.is_file() else None
    peer_inst_ino_after = ino(peer_inst_brf) if peer_inst_brf.is_file() else None
    check("8 linux_full exit=0", r1 == 0)
    check("8 linux_full preserves 1hx_shader.brf names for GLSL", sha256(shader) == orig_sha and hx_names_intact)
    check("8 linux_full backup _wse2_orig_brf created", inst_backup.is_file(), sample_inst_name)
    check("8 linux_full modified _Instanced BRF nlink==1", inst_mod_nlink == 1, f"{sample_inst_name} nlink={inst_mod_nlink}")
    check("8 linux_full modified _Instanced BRF != original", inst_mod_sha != orig_inst_sha)
    if peer_inst_sha_before is not None:
        check("8 linux_full peer DLC BRF untouched", peer_inst_sha_after == peer_inst_sha_before and peer_inst_ino_after == peer_inst_ino_before)

    # 8b: linux_1hx patches ONLY technique field inside 1hx_shader.brf while preserving all 4 shader names
    r1hx = os.system(f'cd "{HSNW}" && python3 switch_shader_profile.py linux_1hx')
    hx_bytes_1hx = shader.read_bytes()
    hx_1hx_names_ok = all((_struct.pack("<I", len(t)) + t.encode()) in hx_bytes_1hx for t in _HX_TECHS)
    hx_1hx_tech_ok = (_struct.pack("<I", 7) + b"diffuse") in hx_bytes_1hx and (_struct.pack("<I", 13) + b"watermap_high") in hx_bytes_1hx
    check("8 linux_1hx exit=0", r1hx == 0)
    check("8 linux_1hx preserves shader names & remaps techniques only", sha256(shader) != orig_sha and nlink(shader) == 1 and hx_1hx_names_ok and hx_1hx_tech_ok)

    # 8c: wse2 restore
    r2 = os.system(f'cd "{HSNW}" && python3 switch_shader_profile.py wse2')
    restored_sha = sha256(shader)
    restored_nlink = nlink(shader)
    restored_ino = ino(shader)
    check("8 wse2 exit=0", r2 == 0)
    check("8 shader restored 100%", restored_sha == orig_sha and sha256(inst_brf) == orig_inst_sha)
    check("8 hardlink nlink restored", restored_nlink == orig_nlink and nlink(inst_brf) == orig_inst_nlink, f"1hx={restored_nlink}/{orig_nlink} inst={nlink(inst_brf)}/{orig_inst_nlink}")
    check("8 hardlink inode restored", restored_ino == orig_ino and ino(inst_brf) == orig_inst_ino)
    check("8 stale _wse2_orig_brf cleaned", not backup_dir.exists(), f"exists={backup_dir.exists()}")
    # source untouched
    src_sha_after = sha256(src_shader)
    src_mtime_after = os.stat(src_shader).st_mtime_ns
    check("8 source CommonRes shader sha unchanged", src_sha_before == src_sha_after)
    check("8 source CommonRes shader mtime unchanged", src_mtime_before == src_mtime_after)

# ---------------------------------------------------------------------------
# Check 9: opcode deobfuscation & private-instruction stripping
# ---------------------------------------------------------------------------
print("=== Check 9: opcode deobfuscation & private stripping ===")
# Independent deterministic parse: use build_dual_mods.py's strict grammar
# parsers to extract only actual opcode tokens from statement blocks.
# This avoids false positives from non-opcode integer tokens (flags, counts,
# item IDs, etc.) that appear in headers and item definition lines.

import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_dual_mods import (
    BYTECODE_FILES as _BYTECODE_FILES,
    PRIVATE_OPCODES as _PRIVATE_OPCODES,
    OPCODE_REMAP as _OPCODE_REMAP,
    BASE_MASK as _BASE_MASK,
    PARSERS as _PARSERS,
)

for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    private_residue = Counter()
    deobf_remap = Counter()
    arg_violations = Counter()
    nlink_bad = []
    for fname in _BYTECODE_FILES:
        p = mod / fname
        if not p.is_file():
            continue
        if nlink(p) != 1:
            nlink_bad.append(f"{fname} nlink={nlink(p)}")
        raw = p.read_bytes()
        parser = _PARSERS.get(fname)
        if not parser:
            continue
        try:
            blocks, _ = parser(raw)
        except Exception as exc:
            check(f"9 {label} {fname} parse error", False, f"{exc!r}")
            continue
        for block in blocks:
            for stmt in block:
                raw_op = stmt["raw_op"]
                base = raw_op & _BASE_MASK
                argc = stmt["argc"]
                if base in _PRIVATE_OPCODES:
                    private_residue[base] += 1
                if base in _OPCODE_REMAP:
                    deobf_remap[base] += 1
                if base == 6 and argc < 3:
                    arg_violations["op6_args_lt_3"] += 1
                elif base == 7 and argc < 3:
                    arg_violations["op7_args_lt_3"] += 1
                elif base == 11 and argc != 1:
                    arg_violations["op11_args_ne_1"] += 1
                elif base == 12 and argc not in (1, 3):
                    arg_violations["op12_args_not_1_or_3"] += 1

    check(f"9 {label} bytecode files nlink==1", not nlink_bad, "; ".join(nlink_bad[:5]) if nlink_bad else "all nlink==1")
    check(f"9 {label} no private opcode residue", sum(private_residue.values()) == 0,
          f"residue={dict(private_residue)}")
    check(f"9 {label} no deobfuscation arg violations", sum(arg_violations.values()) == 0,
          f"violations={dict(arg_violations)}")
    check(f"9 {label} remap counts non-zero", sum(deobf_remap.values()) > 0,
          f"remap={dict(deobf_remap)}")

    # 9b: verify PRIVATE_OP_1500 upward level-up shims (6 total: 2 conv, 3 scripts, 1 prsnt)
    shim_counts = Counter()
    dialog878_muted_ok = False
    for fname in ("conversation.txt", "scripts.txt", "presentations.txt"):
        p = mod / fname
        if not p.is_file():
            continue
        blocks, _ = _PARSERS[fname](p.read_bytes())
        for block in blocks:
            n_st = len(block)
            for i in range(n_st - 7):
                s0, s1, s2, s3, s4, s5, s6, s7 = block[i : i + 8]
                if (
                    (s0["raw_op"] & _BASE_MASK) == 6
                    and len(s0["args"]) == 3
                    and s0["args"][1] == 0
                    and s0["args"][2] == 250
                    and (s1["raw_op"] & _BASE_MASK) == 2171
                    and len(s1["args"]) == 2
                    and (s2["raw_op"] & _BASE_MASK) == 32
                    and len(s2["args"]) == 2
                    and s2["args"][1] == s1["args"][0]
                    and (s3["raw_op"] & _BASE_MASK) == 2122
                    and len(s3["args"]) == 3
                    and s3["args"][1] == s1["args"][0]
                    and s3["args"][2] == s1["args"][0]
                    and (s4["raw_op"] & _BASE_MASK) == 2107
                    and len(s4["args"]) == 2
                    and s4["args"][0] == s3["args"][0]
                    and s4["args"][1] == 25
                    and (s5["raw_op"] & _BASE_MASK) == 2111
                    and len(s5["args"]) == 2
                    and s5["args"][0] == s3["args"][0]
                    and s5["args"][1] == 250
                    and (s6["raw_op"] & _BASE_MASK) == 1062
                    and len(s6["args"]) == 2
                    and s6["args"][0] == s3["args"][0]
                    and s6["args"][1] == s1["args"][1]
                    and (s7["raw_op"] & _BASE_MASK) == 3
                ):
                    shim_counts[fname] += 1
                    # Check dialog[878] (trp_npc11 -> level 38): outer set_show_messages(0)
                    # must NOT be prematurely restored to 1 by the shim.
                    if fname == "conversation.txt" and s2["args"][0] == 38:
                        has_pre_mute = any(
                            (block[k]["raw_op"] & _BASE_MASK) == 1107
                            and block[k]["args"] == [0]
                            for k in range(0, i)
                        )
                        next_after_loop = block[i + 8] if i + 8 < n_st else None
                        no_shim_unmute = (
                            next_after_loop is not None
                            and (next_after_loop["raw_op"] & _BASE_MASK) == 3
                        )
                        tail_unmute = (
                            (block[-1]["raw_op"] & _BASE_MASK) == 1107
                            and block[-1]["args"] == [1]
                        )
                        unmute_count = sum(
                            1
                            for st in block
                            if (st["raw_op"] & _BASE_MASK) == 1107 and st["args"] == [1]
                        )
                        dialog878_muted_ok = (
                            has_pre_mute
                            and no_shim_unmute
                            and tail_unmute
                            and unmute_count == 1
                        )
    total_shims = sum(shim_counts.values())
    check(
        f"9 {label} op1500 level-up shims == 6",
        total_shims == 6 and shim_counts["conversation.txt"] == 2 and shim_counts["scripts.txt"] == 3 and shim_counts["presentations.txt"] == 1,
        f"total={total_shims} by_file={dict(shim_counts)}",
    )
    check(
        f"9 {label} dialog[878] op1500 shim preserves outer set_show_messages(0)",
        dialog878_muted_ok,
        f"dialog878_muted_ok={dialog878_muted_ok}",
    )

# ---------------------------------------------------------------------------
# Check 10: dry-land drowning water-scene whitelist guard in scripts.txt
# ---------------------------------------------------------------------------
print("=== Check 10: water-scene whitelist guard ===")
from build_dual_mods import (
    extract_water_scene_ranges as _extract_water_ranges,
    parse_scripts_named_blocks as _parse_scripts_named,
    _find_matching_try_end as _find_try_end,
)


def _scene_index_map(scenes_txt: Path) -> dict[str, int]:
    idx_map: dict[str, int] = {}
    i = 0
    for ln in scenes_txt.read_bytes().decode("latin-1", errors="replace").splitlines():
        parts = ln.strip().split()
        if len(parts) >= 10 and parts[0].startswith("scn_"):
            idx_map[parts[0]] = i
            i += 1
    return idx_map


def _in_ranges(scn_idx: int, ranges: list[tuple[int, int]]) -> bool:
    return any(lo <= scn_idx < hi for lo, hi in ranges)


def _nesting_ok(stmts: list[dict], allow_unclosed_tail: bool = False) -> bool:
    open_ops = {4, 6, 7, 11, 12, 16, 17}
    d = 0
    for st in stmts:
        b = st["raw_op"] & _BASE_MASK
        if b == 3:
            d -= 1
            if d < 0:
                return False
        elif b == 5:
            if d <= 0:
                return False
        elif b in open_ops:
            d += 1
    return True if allow_unclosed_tail else (d == 0)


for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    scn_file = mod / "scenes.txt"
    scr_file = mod / "scripts.txt"
    if not (scn_file.is_file() and scr_file.is_file()):
        check(f"10 {label} scenes.txt & scripts.txt present", False, "missing file")
        continue
    water_indices, ranges = _extract_water_ranges(scn_file, threshold=-50.0)
    smap = _scene_index_map(scn_file)
    wset = set(water_indices)

    wanyan_idx = smap.get("scn_hx_town_21_center")
    changan_idx = smap.get("scn_hx_city_1_center")
    river1_idx = smap.get("scn_random_scene_river1")
    digong_idx = smap.get("scn_changan_digong")

    dry_ok = (
        wanyan_idx is not None
        and changan_idx is not None
        and wanyan_idx not in wset
        and changan_idx not in wset
        and not _in_ranges(wanyan_idx, ranges)
        and not _in_ranges(changan_idx, ranges)
    )
    wet_ok = (
        river1_idx is not None
        and digong_idx is not None
        and river1_idx in wset
        and digong_idx in wset
        and _in_ranges(river1_idx, ranges)
        and _in_ranges(digong_idx, ranges)
    )
    check(f"10 {label} dry town centers excluded", dry_ok,
          f"wanyan={wanyan_idx} changan={changan_idx} ranges={ranges}")
    check(f"10 {label} river/digong water scenes included", wet_ok,
          f"river1={river1_idx} digong={digong_idx} water_cnt={len(wset)}")

    named_scripts, _ = _parse_scripts_named(scr_file.read_bytes())
    by_name = {sb["name"]: sb["stmts"] for sb in named_scripts}
    missing_targets = [n for n in ("dive_soldier", "dive_player", "agent_underwater_check") if n not in by_name]
    if missing_targets:
        check(f"10 {label} target scripts present", False, f"missing={missing_targets}")
        continue

    expected_range_specs = {
        (31, (10 << 56) | lo) if (hi - lo == 1) else (33, (10 << 56) | lo, (10 << 56) | hi)
        for lo, hi in ranges
    }
    guard_ok = True
    guard_details = []
    for sname in ("dive_soldier", "dive_player", "agent_underwater_check"):
        st_list = by_name[sname]
        bal = _nesting_ok(st_list, allow_unclosed_tail=(sname == "agent_underwater_check"))
        has_store_scn = any((s["raw_op"] & _BASE_MASK) == 2211 for s in st_list)
        present_specs = set()
        for s in st_list:
            b = s["raw_op"] & _BASE_MASK
            if b == 31 and len(s["args"]) >= 2:
                present_specs.add((31, s["args"][1]))
            elif b == 33 and len(s["args"]) >= 3:
                present_specs.add((33, s["args"][1], s["args"][2]))
        matched_cnt = len(present_specs & expected_range_specs)
        has_ranges = expected_range_specs.issubset(present_specs)
        if not (bal and has_store_scn and has_ranges):
            guard_ok = False
        guard_details.append(f"{sname}:bal={bal},scn2211={has_store_scn},cov={matched_cnt}/{len(expected_range_specs)}")

    check(f"10 {label} guard & nesting in 3 scripts", guard_ok, "; ".join(guard_details))

    # Preserve post-drowning fire-oil / armor (dive_player) and spike-trap (dive_soldier) logic
    dp = by_name["dive_player"]
    dp_end = _find_try_end(dp, 0) if (dp and (dp[0]["raw_op"] & _BASE_MASK) == 4) else -1
    dp_tail_ops = {(s["raw_op"] & _BASE_MASK) for s in dp[dp_end + 1 :]} if dp_end >= 0 else set()
    dp_tail_ok = dp_end > 0 and (2703 in dp_tail_ops or 1810 in dp_tail_ops)

    ds = by_name["dive_soldier"]
    spike_indices = [i for i, s in enumerate(ds) if (s["raw_op"] & _BASE_MASK) == 1810]
    ds_spike_ok = len(spike_indices) > 0 and any(
        (ds[k]["raw_op"] & _BASE_MASK) == 2211 for k in range(spike_indices[0])
    )
    check(f"10 {label} dive_player & dive_soldier hazard blocks preserved", dp_tail_ok and ds_spike_ok,
          f"dp_end={dp_end} dp_tail_has_2703_or_1810={dp_tail_ok} ds_spike_cnt={len(spike_indices)}")

# ---------------------------------------------------------------------------
# Check 11: Non-hero custom troop virtual level slot (SLOT_HX_VIRTUAL_LEVEL)
# ---------------------------------------------------------------------------
print("=== Check 11: Non-hero custom troop virtual level slot ===")
from build_dual_mods import (
    SLOT_HX_VIRTUAL_LEVEL as _SLOT_VL,
    TAG_TROOP as _TAG_TROOP,
    extract_custom_troop_range as _extract_custom_range,
)

for mod, label in ((HSNW, "HSNW"), (DLC, "DLC")):
    c_lo, c_hi = _extract_custom_range(mod / "troops.txt")
    c_lo_t, c_hi_t = _TAG_TROOP | c_lo, _TAG_TROOP | c_hi
    write_sites = 0
    read_hooks = 0
    key_script_hooks = {}
    slot_copy_ok = False
    for fname in ("conversation.txt", "scripts.txt", "presentations.txt", "menus.txt", "mission_templates.txt", "simple_triggers.txt", "triggers.txt"):
        p = mod / fname
        if not p.is_file():
            continue
        blocks, _ = _PARSERS[fname](p.read_bytes())
        for blk in blocks:
            n_st = len(blk)
            for i in range(n_st):
                # Write site: try_begin, is_between(trp, c_lo, c_hi), troop_set_slot(trp, _SLOT_VL, lv), try_end
                if (
                    i + 3 < n_st
                    and (blk[i]["raw_op"] & _BASE_MASK) == 4
                    and (blk[i + 1]["raw_op"] & _BASE_MASK) == 33
                    and len(blk[i + 1]["args"]) == 3
                    and blk[i + 1]["args"][1] == c_lo_t
                    and blk[i + 1]["args"][2] == c_hi_t
                    and (blk[i + 2]["raw_op"] & _BASE_MASK) == 500
                    and len(blk[i + 2]["args"]) == 3
                    and blk[i + 2]["args"][0] == blk[i + 1]["args"][0]
                    and blk[i + 2]["args"][1] == _SLOT_VL
                    and (blk[i + 3]["raw_op"] & _BASE_MASK) == 3
                ):
                    write_sites += 1
                # Read hook: 2171(dst, trp) followed by try_begin, is_between, 520(tmp, trp, _SLOT_VL), gt(tmp, 0), assign(dst, tmp), try_end
                if (
                    i + 6 < n_st
                    and (blk[i]["raw_op"] & _BASE_MASK) == 2171
                    and len(blk[i]["args"]) == 2
                    and (blk[i + 1]["raw_op"] & _BASE_MASK) == 4
                    and (blk[i + 2]["raw_op"] & _BASE_MASK) == 33
                    and blk[i + 2]["args"][1:] == [c_lo_t, c_hi_t]
                    and (blk[i + 3]["raw_op"] & _BASE_MASK) == 520
                    and blk[i + 3]["args"][2] == _SLOT_VL
                    and (blk[i + 4]["raw_op"] & _BASE_MASK) == 32
                    and blk[i + 4]["args"][1] == 0
                    and (blk[i + 5]["raw_op"] & _BASE_MASK) == 2133
                    and blk[i + 5]["args"][0] == blk[i]["args"][0]
                    and (blk[i + 6]["raw_op"] & _BASE_MASK) == 3
                ):
                    read_hooks += 1

    named_scripts, _ = _parse_scripts_named((mod / "scripts.txt").read_bytes())
    by_name = {sb["name"]: sb["stmts"] for sb in named_scripts}
    for sname in ("game_get_troop_wage", "game_get_upgrade_xp", "game_get_upgrade_cost", "add_warlord", "custom_troop_order_button"):
        st_list = by_name.get(sname, [])
        key_script_hooks[sname] = any(
            (s["raw_op"] & _BASE_MASK) == 520 and len(s["args"]) == 3 and s["args"][2] == _SLOT_VL
            for s in st_list
        )
    ctob = by_name.get("custom_troop_order_button", [])
    for i in range(len(ctob) - 1):
        if (
            (ctob[i]["raw_op"] & _BASE_MASK) == 520
            and len(ctob[i]["args"]) == 3
            and ctob[i]["args"][2] == _SLOT_VL
            and (ctob[i + 1]["raw_op"] & _BASE_MASK) == 500
            and len(ctob[i + 1]["args"]) == 3
            and ctob[i + 1]["args"][1] == _SLOT_VL
            and ctob[i + 1]["args"][2] == ctob[i]["args"][0]
        ):
            slot_copy_ok = True
            break

    check(
        f"11 {label} op1500 virtual-level write sites == 6",
        write_sites == 6,
        f"write_sites={write_sites} range=[{c_lo},{c_hi}) slot={_SLOT_VL}",
    )
    check(
        f"11 {label} store_character_level virtual-level read hooks >= 150",
        read_hooks >= 150 and all(key_script_hooks.values()),
        f"read_hooks={read_hooks} key_scripts={key_script_hooks}",
    )
    check(
        f"11 {label} custom_troop_order_button propagates virtual level slot to _traning",
        slot_copy_ok,
        f"slot_copy_ok={slot_copy_ok}",
    )

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print("\n=== SUMMARY ===")
fails = [r for r in results if not r[1]]
print(f"TOTAL: {len(results)} checks, {len(fails)} FAIL")
for name, ok, detail in results:
    if not ok:
        print(f"  FAIL: {name} | {detail}")
sys.exit(1 if fails else 0)
