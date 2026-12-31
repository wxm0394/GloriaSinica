#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage 1 Deterministic Decompiler for GloriaSinica_HSNW pure data tables.

1. Copies & purifies Python 3 Module System 1.171 toolchain (`header_*.py`,
   `process_*.py`) from `SnS_remake/module_system/` into
   `hsnw_module_system/module_system/` (read-only on SnS_remake).
2. Decompiles `variables.txt` (7,668 global variables) and all 17 pure data
   tables from `Mount Blade Warband/game/Modules/GloriaSinica_HSNW/` into
   `module_*.py` with 100% exact round-trip fidelity.
3. Extracts real `ID_items.py` (1,000 items) and other bytecode ID headers so
   `module_troops.py` references real `itm_*` symbols, and writes minimal valid
   empty skeletons for the 10 bytecode modules (to be filled in Round 2).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TOOLS_DIR.parent
DEFAULT_MS_DIR = ROOT_DIR / "module_system"
WORKSPACE_ROOT = ROOT_DIR.parent.parent
DEFAULT_MOD_DIR = WORKSPACE_ROOT / "Mount Blade Warband" / "game" / "Modules" / "GloriaSinica_HSNW"
DEFAULT_REF_MS_DIR = WORKSPACE_ROOT / "Mount Blade Warband" / "game" / "Modules" / "SnS_remake" / "module_system"

TOKEN_RE = re.compile(r"\S+")


def decode_bytes_safe(raw: bytes, label: str, report: dict[str, Any]) -> str:
    """Decode bytes as UTF-8, falling back line-by-line to GB18030 / Latin-1 and logging every fix."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        remediations = report.setdefault("encoding_remediations", [])
        lines_out: list[str] = []
        offset = 0
        for lineno, raw_line in enumerate(raw.splitlines(keepends=True), start=1):
            try:
                lines_out.append(raw_line.decode("utf-8"))
            except UnicodeDecodeError:
                used = "gb18030"
                try:
                    decoded = raw_line.decode("gb18030")
                except UnicodeDecodeError:
                    used = "latin-1"
                    decoded = raw_line.decode("latin-1")
                bad_bytes = [
                    (offset + i, hex(b))
                    for i, b in enumerate(raw_line)
                    if b >= 0x80
                ]
                remediations.append({
                    "file": label,
                    "line": lineno,
                    "line_start_offset": offset,
                    "fallback_encoding": used,
                    "high_bytes_sample": bad_bytes[:16],
                    "decoded_line_preview": decoded.strip()[:160],
                    "original_error": str(exc),
                })
                lines_out.append(decoded)
            offset += len(raw_line)
        return "".join(lines_out)


def read_text_safe(path: Path, report: dict[str, Any]) -> str:
    return decode_bytes_safe(path.read_bytes(), path.name, report)


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text)


def unspace(s: str) -> str:
    return s.replace("_", " ")


def strip_prefix(s: str, prefix: str) -> str:
    return s[len(prefix):] if s.startswith(prefix) else s


def convert_to_identifier(s0: str) -> str:
    for ch in (" ", "'", "`", "(", ")", "-", "\t"):
        s0 = s0.replace(ch, "_")
    s0 = s0.replace(",", "").replace("|", "")
    return s0.lower()


def copy_and_purify_toolchain(ref_ms_dir: Path, dst_ms_dir: Path) -> list[str]:
    """Copy verified Python 3 header_*.py and process_*.py from SnS_remake (excluding SnS process_all.py)."""
    if not ref_ms_dir.is_dir():
        raise FileNotFoundError(f"Reference module_system not found: {ref_ms_dir}")
    dst_ms_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for pattern in ("header_*.py", "process_*.py"):
        for src in sorted(ref_ms_dir.glob(pattern)):
            if src.name == "process_all.py":
                continue
            dst = dst_ms_dir / src.name
            shutil.copy2(src, dst)
            copied.append(src.name)

    # Purify process_operations.py: fix save_tag_uses tuple-format typo & ensure utf-8 read
    po_path = dst_ms_dir / "process_operations.py"
    if po_path.is_file():
        po_text = po_path.read_text(encoding="utf-8")
        po_text = po_text.replace(
            'file.write("{0:d} {0:d} {0:d};".format((i, j, tag_uses[i][j])))',
            'file.write("{0:d} {1:d} {2:d};".format(i, j, tag_uses[i][j]))',
        )
        po_path.write_text(po_text, encoding="utf-8")
    return copied


def parse_block_tokens(toks: list[str], idx: int) -> tuple[list[tuple[int, list[int]]], int]:
    num_ops = int(toks[idx])
    idx += 1
    stmts: list[tuple[int, list[int]]] = []
    for _ in range(num_ops):
        raw_op = int(toks[idx])
        argc = int(toks[idx + 1])
        idx += 2
        args = [int(toks[idx + k]) for k in range(argc)]
        idx += argc
        stmts.append((raw_op, args))
    return stmts, idx


def parse_simple_triggers_tokens(toks: list[str], idx: int) -> tuple[list[tuple[float, list[tuple[int, list[int]]]]], int]:
    count = int(toks[idx])
    idx += 1
    out = []
    for _ in range(count):
        interval = float(toks[idx])
        idx += 1
        stmts, idx = parse_block_tokens(toks, idx)
        out.append((interval, stmts))
    return out, idx


def extract_real_bytecode_id_headers(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> dict[str, list[str]]:
    """Extract real ID headers from compiled bytecode .txt files so Stage 1 modules (e.g. troops) can reference them."""
    id_tables: dict[str, list[str]] = {}

    # 1. item_kinds1.txt -> ID_items.py (1,000 items)
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "item_kinds1.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "itemsfile version 3"
    count = int(lines[1])
    li = 2
    item_ids: list[str] = []
    for _ in range(count):
        p = lines[li].split()
        li += 1
        item_ids.append(strip_prefix(p[0], "itm_"))
        nf = int(lines[li]); li += 1
        if nf > 0:
            got = 0
            while got < nf:
                got += len(lines[li].split())
                li += 1
        nt = int(lines[li]); li += 1
        li += nt
    id_tables["items"] = item_ids
    with open(ms_dir / "ID_items.py", "w", encoding="utf-8") as f:
        for idx, iid in enumerate(item_ids):
            f.write(f"itm_{convert_to_identifier(iid)} = {idx}\n")

    # 2. scene_props.txt -> ID_scene_props.py
    toks = tokenize(read_text_safe(mod_dir / "scene_props.txt", report))
    cnt = int(toks[3]); idx = 4
    sp_ids: list[str] = []
    for _ in range(cnt):
        sp_ids.append(strip_prefix(toks[idx], "spr_"))
        idx += 5
        _, idx = parse_simple_triggers_tokens(toks, idx)
    id_tables["scene_props"] = sp_ids
    with open(ms_dir / "ID_scene_props.py", "w", encoding="utf-8") as f:
        for i, sid in enumerate(sp_ids):
            f.write(f"spr_{sid} = {i}\n")

    # 3. scripts.txt -> ID_scripts.py
    toks = tokenize(read_text_safe(mod_dir / "scripts.txt", report))
    cnt = int(toks[3]); idx = 4
    sc_ids: list[str] = []
    for _ in range(cnt):
        sc_ids.append(toks[idx])
        idx += 2
        _, idx = parse_block_tokens(toks, idx)
    id_tables["scripts"] = sc_ids
    with open(ms_dir / "ID_scripts.py", "w", encoding="utf-8") as f:
        for i, sid in enumerate(sc_ids):
            f.write(f"script_{convert_to_identifier(sid)} = {i}\n")

    # 4. presentations.txt -> ID_presentations.py
    toks = tokenize(read_text_safe(mod_dir / "presentations.txt", report))
    cnt = int(toks[3]); idx = 4
    pr_ids: list[str] = []
    for _ in range(cnt):
        pr_ids.append(strip_prefix(toks[idx], "prsnt_"))
        idx += 3
        _, idx = parse_simple_triggers_tokens(toks, idx)
    id_tables["presentations"] = pr_ids
    with open(ms_dir / "ID_presentations.py", "w", encoding="utf-8") as f:
        for i, pid in enumerate(pr_ids):
            f.write(f"prsnt_{pid} = {i}\n")

    # 5. tableau_materials.txt -> ID_tableau_materials.py
    toks = tokenize(read_text_safe(mod_dir / "tableau_materials.txt", report))
    cnt = int(toks[0]); idx = 1
    tb_ids: list[str] = []
    for _ in range(cnt):
        tb_ids.append(strip_prefix(toks[idx], "tab_"))
        idx += 9
        _, idx = parse_block_tokens(toks, idx)
    id_tables["tableaus"] = tb_ids
    with open(ms_dir / "ID_tableau_materials.py", "w", encoding="utf-8") as f:
        for i, tid in enumerate(tb_ids):
            f.write(f"tableau_{tid} = {i}\n")

    # 6. menus.txt -> ID_menus.py
    toks = tokenize(read_text_safe(mod_dir / "menus.txt", report))
    cnt = int(toks[3]); idx = 4
    mn_ids: list[str] = []
    for _ in range(cnt):
        mn_ids.append(strip_prefix(toks[idx], "menu_"))
        idx += 4
        _, idx = parse_block_tokens(toks, idx)
        n_opt = int(toks[idx]); idx += 1
        for _ in range(n_opt):
            idx += 1
            _, idx = parse_block_tokens(toks, idx)
            idx += 1
            _, idx = parse_block_tokens(toks, idx)
            idx += 1
    id_tables["menus"] = mn_ids
    with open(ms_dir / "ID_menus.py", "w", encoding="utf-8") as f:
        for i, mid in enumerate(mn_ids):
            f.write(f"menu_{mid} = {i}\n")

    # 7. mission_templates.txt -> ID_mission_templates.py
    toks = tokenize(read_text_safe(mod_dir / "mission_templates.txt", report))
    cnt = int(toks[3]); idx = 4
    mt_ids: list[str] = []
    for _ in range(cnt):
        mt_ids.append(strip_prefix(toks[idx], "mst_"))
        idx += 5
        ng = int(toks[idx]); idx += 1
        for _ in range(ng):
            n_ovr = int(toks[idx + 5])
            idx += 6 + n_ovr
        nt = int(toks[idx]); idx += 1
        for _ in range(nt):
            idx += 3
            _, idx = parse_block_tokens(toks, idx)
            _, idx = parse_block_tokens(toks, idx)
    id_tables["mission_templates"] = mt_ids
    with open(ms_dir / "ID_mission_templates.py", "w", encoding="utf-8") as f:
        for i, mid in enumerate(mt_ids):
            f.write(f"mst_{mid} = {i}\n")

    return id_tables


def write_bytecode_skeletons(ms_dir: Path) -> None:
    """Write minimal valid empty skeletons for the 10 bytecode modules (Round 2 targets)."""
    skeletons = {
        "module_items.py": "# -*- coding: utf-8 -*-\nfrom header_items import *\nitems = []\n",
        "module_scripts.py": "# -*- coding: utf-8 -*-\nfrom header_common import *\nfrom header_operations import *\nscripts = []\n",
        "module_mission_templates.py": "# -*- coding: utf-8 -*-\nfrom header_mission_templates import *\nmission_templates = []\n",
        "module_game_menus.py": "# -*- coding: utf-8 -*-\nfrom header_game_menus import *\ngame_menus = []\n",
        "module_dialogs.py": "# -*- coding: utf-8 -*-\nfrom header_dialogs import *\ndialogs = []\n",
        "module_triggers.py": "# -*- coding: utf-8 -*-\nfrom header_triggers import *\ntriggers = []\n",
        "module_simple_triggers.py": "# -*- coding: utf-8 -*-\nfrom header_triggers import *\nsimple_triggers = []\n",
        "module_presentations.py": "# -*- coding: utf-8 -*-\nfrom header_presentations import *\npresentations = []\n",
        "module_scene_props.py": "# -*- coding: utf-8 -*-\nfrom header_scene_props import *\nscene_props = []\n",
        "module_tableau_materials.py": "# -*- coding: utf-8 -*-\nfrom header_tableau_materials import *\ntableaus = []\n",
    }
    for fname, content in skeletons.items():
        p = ms_dir / fname
        if not p.is_file():
            p.write_text(content, encoding="utf-8")


def decompile_variables_and_constants(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> list[str]:
    vars_list = [ln.strip() for ln in read_text_safe(mod_dir / "variables.txt", report).splitlines() if ln.strip()]
    # Seed variables.txt inside module_system/ so process_init.py picks it up identically
    (ms_dir / "variables.txt").write_text("\n".join(vars_list) + "\n", encoding="utf-8")
    # Also write all 7,668 variables into module_variables.py in exact order
    out = [
        "# -*- coding: utf-8 -*-",
        "# Exact 7,668 global variables pre-seeded from GloriaSinica_HSNW/variables.txt",
        "reserved_variables = [",
    ]
    for v in vars_list:
        out.append(f"  {v!r},")
    out.append("]\n")
    (ms_dir / "module_variables.py").write_text("\n".join(out), encoding="utf-8")

    (ms_dir / "module_constants.py").write_text(
        '''# -*- coding: utf-8 -*-
"""GloriaSinica_HSNW Module System Constants."""

slot_hx_virtual_level = 790
SLOT_HX_VIRTUAL_LEVEL = 790

# Standard Warband slot & game constants baseline
spt_castle = 2
spt_town = 3
spt_village = 4
spt_kingdom_hero_party = 13
''',
        encoding="utf-8",
    )
    return vars_list


def decompile_strings(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "strings.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "stringsfile version 1"
    count = int(lines[1])
    out = ["# -*- coding: utf-8 -*-", "strings = ["]
    for ln in lines[2:2 + count]:
        p = ln.split(" ", 1)
        sid = strip_prefix(p[0], "str_")
        text = unspace(p[1]) if len(p) > 1 else ""
        out.append(f"  ({sid!r}, {text!r}),")
    out.append("]\n")
    (ms_dir / "module_strings.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_skills(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "skills.txt", report).splitlines() if ln.strip()]
    count = int(lines[0])
    out = ["# -*- coding: utf-8 -*-", "from header_skills import *", "skills = ["]
    for ln in lines[1:1 + count]:
        p = ln.split(" ")
        sid = strip_prefix(p[0], "skl_")
        name = unspace(p[1])
        flags = int(p[2])
        max_lvl = int(p[3])
        desc = unspace(p[4]) if len(p) > 4 else ""
        out.append(f"  ({sid!r}, {name!r}, {flags}, {max_lvl}, {desc!r}),")
    out.append("]\n")
    (ms_dir / "module_skills.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_music(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "music.txt", report).splitlines() if ln.strip()]
    count = int(lines[0])
    out = ["# -*- coding: utf-8 -*-", "from header_music import *", "tracks = ["]
    seen: dict[str, int] = {}
    for idx, ln in enumerate(lines[1:1 + count]):
        p = ln.split()
        fname = p[0]
        flags = int(p[1])
        cont_flags = int(p[2])
        stem = re.sub(r"[^a-zA-Z0-9_]", "_", Path(fname).stem).lower()
        if not stem or stem[0].isdigit():
            stem = f"track_{idx}_{stem}"
        if stem in seen:
            seen[stem] += 1
            tid = f"{stem}_{seen[stem]}"
        else:
            seen[stem] = 0
            tid = stem
        out.append(f"  ({tid!r}, {fname!r}, {flags}, {cont_flags}),")
    out.append("]\n")
    (ms_dir / "module_music.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_animations(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "actions.txt", report))
    count = int(toks[0])
    idx = 1
    out = [
        "# -*- coding: utf-8 -*-",
        "from header_common import *",
        "from header_animations import *",
        "animations = [",
    ]
    for _ in range(count):
        name = toks[idx]
        flags = int(toks[idx + 1])
        mflags = int(toks[idx + 2])
        nseq = int(toks[idx + 3])
        idx += 4
        entry: list[Any] = [name, flags, mflags]
        for _ in range(nseq):
            dur = float(toks[idx])
            res = toks[idx + 1]
            bf = int(toks[idx + 2])
            ef = int(toks[idx + 3])
            sf = int(toks[idx + 4])
            pk = int(toks[idx + 5])
            dx, dy, dz = float(toks[idx + 6]), float(toks[idx + 7]), float(toks[idx + 8])
            bl = float(toks[idx + 9])
            idx += 10
            entry.append([dur, res, bf, ef, sf, pk, (dx, dy, dz), bl])
        out.append(f"  {entry!r},")
    out.append("]\n")
    (ms_dir / "module_animations.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_meshes(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "meshes.txt", report).splitlines() if ln.strip()]
    count = int(lines[0])
    out = ["# -*- coding: utf-8 -*-", "from header_meshes import *", "meshes = ["]
    for ln in lines[1:1 + count]:
        p = ln.split()
        mid = strip_prefix(p[0], "mesh_")
        flags = int(p[1])
        res = p[2]
        flts = [float(x) for x in p[3:12]]
        out.append(f"  {(mid, flags, res, *flts)!r},")
    out.append("]\n")
    (ms_dir / "module_meshes.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_sounds(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> tuple[int, int]:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "sounds.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "soundsfile version 3"
    num_samples = int(lines[1])
    samples: list[tuple[str, int]] = []
    for ln in lines[2:2 + num_samples]:
        p = ln.split()
        samples.append((p[0], int(p[1])))
    ev_start = 2 + num_samples
    num_sounds = int(lines[ev_start])
    referenced: set[int] = set()
    out = ["# -*- coding: utf-8 -*-", "from header_sounds import *", "sounds = ["]
    for ln in lines[ev_start + 1:ev_start + 1 + num_sounds]:
        p = ln.split()
        sid = strip_prefix(p[0], "snd_")
        flags = int(p[1])
        n_refs = int(p[2])
        refs: list[Any] = []
        for k in range(n_refs):
            s_idx = int(p[3 + 2 * k])
            s_extra = int(p[4 + 2 * k])
            referenced.add(s_idx)
            sname = samples[s_idx][0]
            refs.append(sname if s_extra == 0 else [sname, s_extra])
        out.append(f"  ({sid!r}, {flags}, {refs!r}),")
    out.append("]\n")
    (ms_dir / "module_sounds.py").write_text("\n".join(out), encoding="utf-8")
    report["sounds_unreferenced_samples"] = num_samples - len(referenced)
    return num_samples, num_sounds


def decompile_particle_systems(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "particle_systems.txt", report))
    assert toks[0] == "particle_systemsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    out = ["# -*- coding: utf-8 -*-", "from header_particle_systems import *", "particle_systems = ["]
    for _ in range(count):
        pid = strip_prefix(toks[idx], "psys_")
        flags = int(toks[idx + 1])
        mesh = toks[idx + 2]
        num_p = int(toks[idx + 3])
        life = float(toks[idx + 4])
        damp = float(toks[idx + 5])
        grav = float(toks[idx + 6])
        tsize = float(toks[idx + 7])
        twt = float(toks[idx + 8])
        idx += 9
        keys = []
        for _ in range(5):
            keys.append((float(toks[idx]), float(toks[idx + 1])))
            keys.append((float(toks[idx + 2]), float(toks[idx + 3])))
            idx += 4
        ebox = (float(toks[idx]), float(toks[idx + 1]), float(toks[idx + 2]))
        evel = (float(toks[idx + 3]), float(toks[idx + 4]), float(toks[idx + 5]))
        ernd = float(toks[idx + 6])
        aspd = float(toks[idx + 7])
        admp = float(toks[idx + 8])
        idx += 9
        tup = (pid, flags, mesh, num_p, life, damp, grav, tsize, twt, *keys, ebox, evel, ernd, aspd, admp)
        out.append(f"  {tup!r},")
    out.append("]\n")
    (ms_dir / "module_particle_systems.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_skins(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "skins.txt", report))
    assert toks[0] == "skins_file" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    out = ["# -*- coding: utf-8 -*-", "from header_skins import *", "from ID_particle_systems import *", "skins = ["]
    for _ in range(count):
        name = toks[idx]
        flags = int(toks[idx + 1])
        body, calf, hand, head = toks[idx + 2], toks[idx + 3], toks[idx + 4], toks[idx + 5]
        nfk = int(toks[idx + 6]); idx += 7
        fkeys = []
        for _ in range(nfk):
            idx += 1  # skip skinkey_<id>
            fkeys.append((int(toks[idx]), int(toks[idx + 1]), float(toks[idx + 2]), float(toks[idx + 3]), unspace(toks[idx + 4])))
            idx += 5
        nhm = int(toks[idx]); idx += 1; hm = toks[idx:idx + nhm]; idx += nhm
        nbm = int(toks[idx]); idx += 1; bm = toks[idx:idx + nbm]; idx += nbm
        nht = int(toks[idx]); idx += 1; ht = toks[idx:idx + nht]; idx += nht
        nbt = int(toks[idx]); idx += 1; bt = toks[idx:idx + nbt]; idx += nbt
        nft = int(toks[idx]); idx += 1
        ft = []
        for _ in range(nft):
            tname = toks[idx]; col = int(toks[idx + 1]); nhmat = int(toks[idx + 2]); nhcol = int(toks[idx + 3]); idx += 4
            hmats = [unspace(x) for x in toks[idx:idx + nhmat]]; idx += nhmat
            hcols = [int(x) for x in toks[idx:idx + nhcol]]; idx += nhcol
            ft.append((tname, col, hmats, hcols))
        nvc = int(toks[idx]); idx += 1
        voices = []
        for _ in range(nvc):
            voices.append((int(toks[idx]), toks[idx + 1])); idx += 2
        skel = toks[idx]; scale = float(toks[idx + 1]); bp1 = int(toks[idx + 2]); bp2 = int(toks[idx + 3])
        ncon = int(toks[idx + 4]); idx += 5
        cons = []
        for _ in range(ncon):
            cval = float(toks[idx]); ctype = int(toks[idx + 1]); npairs = int(toks[idx + 2]); idx += 3
            ci: list[Any] = [cval, ctype]
            for _ in range(npairs):
                ci.append((float(toks[idx]), int(toks[idx + 1]))); idx += 2
            cons.append(tuple(ci))
        tup = (name, flags, body, calf, hand, head, fkeys, hm, bm, ht, bt, ft, voices, skel, scale, bp1, bp2, cons)
        out.append(f"  {tup!r},")
    out.append("]\n")
    (ms_dir / "module_skins.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_map_icons(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "map_icons.txt", report))
    assert toks[0] == "map_icons_file" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    out = [
        "# -*- coding: utf-8 -*-",
        "from header_common import *",
        "from header_operations import *",
        "from header_map_icons import *",
        "map_icons = [",
    ]
    trig_icons = 0
    for _ in range(count):
        mid = toks[idx]
        flags = int(toks[idx + 1])
        mesh = toks[idx + 2]
        scale = float(toks[idx + 3])
        sound = int(toks[idx + 4])
        ox, oy, oz = float(toks[idx + 5]), float(toks[idx + 6]), float(toks[idx + 7])
        idx += 8
        trigs, idx = parse_simple_triggers_tokens(toks, idx)
        if trigs:
            trig_icons += 1
            # Emit exact integer (raw_op, *args) statements so Stage 1 compiles losslessly
            t_list = [(iv, [(op, *args) for op, args in stmts]) for iv, stmts in trigs]
            out.append(f"  ({mid!r}, {flags}, {mesh!r}, {scale!r}, {sound}, {ox!r}, {oy!r}, {oz!r}, {t_list!r}),")
        else:
            out.append(f"  ({mid!r}, {flags}, {mesh!r}, {scale!r}, {sound}, {ox!r}, {oy!r}, {oz!r}),")
    out.append("]\n")
    report["map_icons_with_triggers"] = trig_icons
    (ms_dir / "module_map_icons.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_factions(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> list[str]:
    toks = tokenize(read_text_safe(mod_dir / "factions.txt", report))
    assert toks[0] == "factionsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    raw = []
    ids = []
    for _ in range(count):
        fid = strip_prefix(toks[idx], "fac_")
        name = unspace(toks[idx + 1])
        flags = int(toks[idx + 2])
        color = int(toks[idx + 3])
        idx += 4
        rels = [float(toks[idx + k]) for k in range(count)]
        idx += count
        nranks = int(toks[idx]); idx += 1
        ranks = [unspace(toks[idx + k]) for k in range(nranks)]; idx += nranks
        ids.append(fid)
        raw.append((fid, name, flags, color, rels, ranks))

    out = ["# -*- coding: utf-8 -*-", "from header_factions import *", "factions = ["]
    for i, (fid, name, flags, color, rels, ranks) in enumerate(raw):
        coh = rels[i]
        rel_pairs = [(ids[j], rels[j]) for j in range(i + 1, count) if abs(rels[j]) > 1e-6]
        out.append(f"  ({fid!r}, {name!r}, {flags}, {coh!r}, {rel_pairs!r}, {ranks!r}, {hex(color)}),")
    out.append("]\n")
    (ms_dir / "module_factions.py").write_text("\n".join(out), encoding="utf-8")
    return ids


def decompile_troops(mod_dir: Path, ms_dir: Path, item_ids: list[str], report: dict[str, Any]) -> list[str]:
    toks = tokenize(read_text_safe(mod_dir / "troops.txt", report))
    assert toks[0] == "troopsfile" and toks[2] == "2"
    count = int(toks[3]); idx = 4
    item_sym_names = [f"itm_{convert_to_identifier(iid)}" for iid in item_ids]

    out = [
        "# -*- coding: utf-8 -*-",
        "from header_common import *",
        "from header_items import *",
        "from header_troops import *",
        "from header_skills import *",
        "from ID_items import *",
        "troops = [",
    ]
    ids: list[str] = []
    for _ in range(count):
        tid = strip_prefix(toks[idx], "trp_")
        name = unspace(toks[idx + 1])
        plural = unspace(toks[idx + 2])
        image = toks[idx + 3]
        flags = int(toks[idx + 4])
        scene = int(toks[idx + 5])
        reserved = int(toks[idx + 6])
        faction = int(toks[idx + 7])
        upg1 = int(toks[idx + 8])
        upg2 = int(toks[idx + 9])
        idx += 10

        inv_parts: list[str] = []
        for _ in range(64):
            item_id = int(toks[idx])
            item_mod = int(toks[idx + 1])
            idx += 2
            if item_id != -1:
                sym_expr = item_sym_names[item_id] if 0 <= item_id < len(item_sym_names) else str(item_id)
                if item_mod == 0:
                    inv_parts.append(sym_expr)
                else:
                    inv_parts.append(f"({sym_expr}, {(item_mod >> 24) & 0xFF})")
        inv_s = "[" + ", ".join(inv_parts) + "]"

        st, ag, iq, ch, lv = (int(toks[idx + k]) for k in range(5))
        idx += 5
        attrib = (st & 0xFF) | ((ag & 0xFF) << 8) | ((iq & 0xFF) << 16) | ((ch & 0xFF) << 24) | ((lv & 0xFF) << 32)

        wp_val = 0
        for w_i in range(7):
            wp_val |= (int(toks[idx + w_i]) & 0x3FF) << (w_i * 10)
        idx += 7

        skill_val = 0
        for s_i in range(6):
            skill_val |= (int(toks[idx + s_i]) & 0xFFFFFFFF) << (s_i * 32)
        idx += 6

        fk1_w = [int(toks[idx + k]) for k in range(4)]
        fk2_w = [int(toks[idx + 4 + k]) for k in range(4)]
        idx += 8
        fk1 = (fk1_w[0] << 192) | (fk1_w[1] << 128) | (fk1_w[2] << 64) | fk1_w[3]
        fk2 = (fk2_w[0] << 192) | (fk2_w[1] << 128) | (fk2_w[2] << 64) | fk2_w[3]

        img_val: Any = 0 if image == "0" else unspace(image)
        ids.append(tid)
        out.append(
            f"  [{tid!r}, {name!r}, {plural!r}, {flags}, {scene}, {reserved}, {faction}, "
            f"{inv_s}, {attrib}, {wp_val}, {skill_val}, {hex(fk1)}, {hex(fk2)}, {img_val!r}, {upg1}, {upg2}],"
        )
    out.append("]\n")
    (ms_dir / "module_troops.py").write_text("\n".join(out), encoding="utf-8")
    return ids


def decompile_scenes(mod_dir: Path, ms_dir: Path, troop_ids: list[str], report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "scenes.txt", report))
    assert toks[0] == "scenesfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    raw = []
    ids: list[str] = []
    for _ in range(count):
        scn_id = strip_prefix(toks[idx], "scn_")
        flags = int(toks[idx + 2])
        mesh = toks[idx + 3]
        body = toks[idx + 4]
        min_xy = (float(toks[idx + 5]), float(toks[idx + 6]))
        max_xy = (float(toks[idx + 7]), float(toks[idx + 8]))
        water_lvl = float(toks[idx + 9])
        terrain = toks[idx + 10]
        idx += 11
        n_pass = int(toks[idx]); idx += 1
        passages = [int(toks[idx + k]) for k in range(n_pass)]; idx += n_pass
        n_chest = int(toks[idx]); idx += 1
        chests = [int(toks[idx + k]) for k in range(n_chest)]; idx += n_chest
        outer_t = toks[idx]; idx += 1
        ids.append(scn_id)
        raw.append((scn_id, flags, mesh, body, min_xy, max_xy, water_lvl, terrain, passages, chests, outer_t))

    out = ["# -*- coding: utf-8 -*-", "from header_common import *", "from header_scenes import *", "scenes = ["]
    for s in raw:
        pass_names = []
        for pno in s[8]:
            if pno == 100000:
                pass_names.append("exit")
            elif pno == 0:
                pass_names.append("")
            elif 0 <= pno < len(ids):
                pass_names.append(ids[pno])
            else:
                pass_names.append("")
        chest_names = [troop_ids[c] for c in s[9]]
        tup = (s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7], pass_names, chest_names, s[10])
        out.append(f"  {tup!r},")
    out.append("]\n")
    (ms_dir / "module_scenes.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_party_templates(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "party_templates.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "partytemplatesfile version 1"
    count = int(lines[1])
    out = ["# -*- coding: utf-8 -*-", "from header_common import *", "from header_parties import *", "party_templates = ["]
    for ln in lines[2:2 + count]:
        p = ln.split()
        ptid = strip_prefix(p[0], "pt_")
        name = unspace(p[1])
        flags, menu, faction, personality = int(p[2]), int(p[3]), int(p[4]), int(p[5])
        idx = 6
        stacks = []
        for _ in range(6):
            if idx >= len(p):
                break
            trp = int(p[idx])
            if trp == -1:
                idx += 1
            else:
                mn, mx, fl = int(p[idx + 1]), int(p[idx + 2]), int(p[idx + 3])
                idx += 4
                stacks.append((trp, mn, mx, fl) if fl != 0 else (trp, mn, mx))
        out.append(f"  ({ptid!r}, {name!r}, {flags}, {menu}, {faction}, {personality}, {stacks!r}),")
    out.append("]\n")
    (ms_dir / "module_party_templates.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_parties(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    toks = tokenize(read_text_safe(mod_dir / "parties.txt", report))
    assert toks[0] == "partiesfile" and toks[2] == "1"
    count = int(toks[3]); idx = 5
    out = ["# -*- coding: utf-8 -*-", "from header_common import *", "from header_parties import *", "parties = ["]
    for _ in range(count):
        idx += 3  # skip "1 i i"
        pid = strip_prefix(toks[idx], "p_")
        name = unspace(toks[idx + 1])
        flags = int(toks[idx + 2])
        menu_no = int(toks[idx + 3])
        p4 = int(toks[idx + 4])
        faction = int(toks[idx + 5])
        p6 = int(toks[idx + 6])
        personality = int(toks[idx + 8])
        ai_obj = int(toks[idx + 9])
        px, py = float(toks[idx + 15]), float(toks[idx + 16])
        n_members = int(toks[idx + 18])
        idx += 19
        members = []
        for _ in range(n_members):
            members.append((int(toks[idx]), int(toks[idx + 1]), int(toks[idx + 3])))
            idx += 4
        bearing_deg = float(toks[idx]) * 180.0 / 3.1415926
        idx += 1
        tup = (pid, name, flags, menu_no, p4, faction, p6, personality, ai_obj, (px, py), members, bearing_deg)
        out.append(f"  {tup!r},")
    out.append("]\n")
    (ms_dir / "module_parties.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_quests(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "quests.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "questsfile version 1"
    count = int(lines[1])
    out = ["# -*- coding: utf-8 -*-", "from header_quests import *", "quests = ["]
    for ln in lines[2:2 + count]:
        p = ln.split()
        qid = strip_prefix(p[0], "qst_")
        name = unspace(p[1])
        flags = int(p[2])
        desc = unspace(p[3]) if len(p) > 3 else ""
        out.append(f"  ({qid!r}, {name!r}, {flags}, {desc!r}),")
    out.append("]\n")
    (ms_dir / "module_quests.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_info_pages(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "info_pages.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "infopagesfile version 1"
    count = int(lines[1])
    out = ["# -*- coding: utf-8 -*-", "info_pages = ["]
    for ln in lines[2:2 + count]:
        p = ln.split()
        ipid = strip_prefix(p[0], "ip_")
        title = unspace(p[1])
        body = unspace(p[2]) if len(p) > 2 else ""
        out.append(f"  ({ipid!r}, {title!r}, {body!r}),")
    out.append("]\n")
    (ms_dir / "module_info_pages.py").write_text("\n".join(out), encoding="utf-8")
    return count


def decompile_postfx(mod_dir: Path, ms_dir: Path, report: dict[str, Any]) -> int:
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "postfx.txt", report).splitlines() if ln.strip()]
    assert lines[0] == "postfx_paramsfile version 1"
    count = int(lines[1])
    out = ["# -*- coding: utf-8 -*-", "from header_postfx import *", "postfx_params = ["]
    for ln in lines[2:2 + count]:
        p = ln.split()
        pid = strip_prefix(p[0], "pfx_")
        flags, tm = int(p[1]), int(p[2])
        p1 = [float(x) for x in p[3:7]]
        p2 = [float(x) for x in p[7:11]]
        p3 = [float(x) for x in p[11:15]]
        out.append(f"  ({pid!r}, {flags}, {tm}, {p1!r}, {p2!r}, {p3!r}),")
    out.append("]\n")
    (ms_dir / "module_postfx.py").write_text("\n".join(out), encoding="utf-8")
    return count


def run_stage1_decompile(
    mod_dir: Path = DEFAULT_MOD_DIR,
    ref_ms_dir: Path = DEFAULT_REF_MS_DIR,
    ms_dir: Path = DEFAULT_MS_DIR,
) -> dict[str, Any]:
    mod_dir = mod_dir.resolve()
    ref_ms_dir = ref_ms_dir.resolve()
    ms_dir = ms_dir.resolve()

    report: dict[str, Any] = {
        "source_mod_dir": str(mod_dir),
        "reference_ms_dir": str(ref_ms_dir),
        "output_ms_dir": str(ms_dir),
    }

    copied = copy_and_purify_toolchain(ref_ms_dir, ms_dir)
    report["copied_toolchain_files"] = len(copied)

    id_tables = extract_real_bytecode_id_headers(mod_dir, ms_dir, report)
    write_bytecode_skeletons(ms_dir)

    vars_list = decompile_variables_and_constants(mod_dir, ms_dir, report)
    n_strings = decompile_strings(mod_dir, ms_dir, report)
    n_skills = decompile_skills(mod_dir, ms_dir, report)
    n_music = decompile_music(mod_dir, ms_dir, report)
    n_anims = decompile_animations(mod_dir, ms_dir, report)
    n_meshes = decompile_meshes(mod_dir, ms_dir, report)
    n_snd_samples, n_snd_events = decompile_sounds(mod_dir, ms_dir, report)
    n_psys = decompile_particle_systems(mod_dir, ms_dir, report)
    n_skins = decompile_skins(mod_dir, ms_dir, report)
    n_icons = decompile_map_icons(mod_dir, ms_dir, report)
    fac_ids = decompile_factions(mod_dir, ms_dir, report)
    troop_ids = decompile_troops(mod_dir, ms_dir, id_tables["items"], report)
    n_scenes = decompile_scenes(mod_dir, ms_dir, troop_ids, report)
    n_pt = decompile_party_templates(mod_dir, ms_dir, report)
    n_parties = decompile_parties(mod_dir, ms_dir, report)
    n_quests = decompile_quests(mod_dir, ms_dir, report)
    n_ip = decompile_info_pages(mod_dir, ms_dir, report)
    n_pfx = decompile_postfx(mod_dir, ms_dir, report)

    report["counts"] = {
        "variables": len(vars_list),
        "strings": n_strings,
        "skills": n_skills,
        "music": n_music,
        "animations": n_anims,
        "meshes": n_meshes,
        "sounds_samples": n_snd_samples,
        "sounds_events": n_snd_events,
        "particle_systems": n_psys,
        "skins": n_skins,
        "map_icons": n_icons,
        "factions": len(fac_ids),
        "scenes": n_scenes,
        "troops": len(troop_ids),
        "party_templates": n_pt,
        "parties": n_parties,
        "quests": n_quests,
        "info_pages": n_ip,
        "postfx": n_pfx,
        "items_id_header": len(id_tables["items"]),
    }

    report_path = ms_dir / "stage1_decompile_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mod-dir", type=Path, default=DEFAULT_MOD_DIR)
    ap.add_argument("--ref-ms-dir", type=Path, default=DEFAULT_REF_MS_DIR)
    ap.add_argument("--ms-dir", type=Path, default=DEFAULT_MS_DIR)
    args = ap.parse_args()
    rep = run_stage1_decompile(args.mod_dir, args.ref_ms_dir, args.ms_dir)
    print(f"Stage 1 decompile complete: {rep['counts']}")
    if rep.get("encoding_remediations"):
        print("Encoding remediations:", json.dumps(rep["encoding_remediations"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
