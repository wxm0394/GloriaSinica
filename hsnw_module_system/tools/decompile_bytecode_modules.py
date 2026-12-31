#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage 2 Deterministic 64-bit Symbolic Bytecode Decompiler for GloriaSinica_HSNW.

Decompiles all 10 bytecode-carrying `.txt` files from
`Mount Blade Warband/game/Modules/GloriaSinica_HSNW/` into readable, compilable
Python 3 `module_*.py` sources under `hsnw_module_system/module_system/`, plus
upgrades the 3 embedded triggers in `module_map_icons.py` to symbolic operations:

  1. module_items.py             (1,000 items)
  2. module_scene_props.py       (2,064 scene props)
  3. module_tableau_materials.py (57 tableaus)
  4. module_presentations.py     (95 presentations)
  5. module_scripts.py           (1,386 scripts)
  6. module_mission_templates.py (95 mission templates)
  7. module_game_menus.py        (471 game menus)
  8. module_triggers.py          (124 triggers)
  9. module_simple_triggers.py   (159 simple triggers)
 10. module_dialogs.py           (5,163 dialogs using 2,792 dialog_states.txt)
  +  module_map_icons.py         (252 map icons, 3 with symbolic triggers)

Strictly read-only on `GloriaSinica_HSNW/`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TOOLS_DIR.parent
DEFAULT_MS_DIR = ROOT_DIR / "module_system"
WORKSPACE_ROOT = ROOT_DIR.parent.parent
DEFAULT_MOD_DIR = WORKSPACE_ROOT / "Mount Blade Warband" / "game" / "Modules" / "GloriaSinica_HSNW"

OP_NUM_VALUE_BITS = 56
VALUE_MASK_56 = (1 << OP_NUM_VALUE_BITS) - 1
TAG_MASK = 0xFF
MOD_MASK = ~0x0FFFFFFF
BASE_MASK = 0x0FFFFFFF
NEG_FLAG = 0x80000000
THIS_OR_NEXT_FLAG = 0x40000000

# Standard Warband 1.171 tag numbers (header_common.py)
TAG_REGISTER = 1
TAG_VARIABLE = 2
TAG_STRING = 3
TAG_ITEM = 4
TAG_TROOP = 5
TAG_FACTION = 6
TAG_QUEST = 7
TAG_PARTY_TPL = 8
TAG_PARTY = 9
TAG_SCENE = 10
TAG_MISSION_TPL = 11
TAG_MENU = 12
TAG_SCRIPT = 13
TAG_PARTICLE_SYS = 14
TAG_SCENE_PROP = 15
TAG_SOUND = 16
TAG_LOCAL_VARIABLE = 17
TAG_MAP_ICON = 18
TAG_SKILL = 19
TAG_MESH = 20
TAG_PRESENTATION = 21
TAG_QUICK_STRING = 22
TAG_TRACK = 23
TAG_TABLEAU = 24
TAG_ANIMATION = 25

TAG_PREFIX = {
    TAG_STRING: "str",
    TAG_ITEM: "itm",
    TAG_TROOP: "trp",
    TAG_FACTION: "fac",
    TAG_QUEST: "qst",
    TAG_PARTY_TPL: "pt",
    TAG_PARTY: "p",
    TAG_SCENE: "scn",
    TAG_MISSION_TPL: "mt",
    TAG_MENU: "mnu",
    TAG_SCRIPT: "script",
    TAG_PARTICLE_SYS: "psys",
    TAG_SCENE_PROP: "spr",
    TAG_SOUND: "snd",
    TAG_MAP_ICON: "icon",
    TAG_SKILL: "skl",
    TAG_MESH: "mesh",
    TAG_PRESENTATION: "prsnt",
    TAG_TRACK: "track",
    TAG_TABLEAU: "tableau",
    TAG_ANIMATION: "anim",
}

# Troop-slot opcodes -> 0-based argument index of the slot number
TROOP_SLOT_ARG_IDX = {
    500: 1,  # troop_set_slot(troop_id, slot_no, value)
    520: 2,  # troop_get_slot(dest, troop_id, slot_no)
    540: 1,  # troop_slot_eq(troop_id, slot_no, value)
    541: 1,  # troop_slot_ge(troop_id, slot_no, value)
}
SLOT_HX_VIRTUAL_LEVEL = 790

TOKEN_RE = re.compile(r"\S+")


def read_text_safe(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        out = []
        for ln in raw.splitlines(keepends=True):
            try:
                out.append(ln.decode("utf-8"))
            except UnicodeDecodeError:
                try:
                    out.append(ln.decode("gb18030"))
                except UnicodeDecodeError:
                    out.append(ln.decode("latin-1"))
        return "".join(out)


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


def parse_full_triggers_tokens(toks: list[str], idx: int) -> tuple[list[tuple[float, float, float, list, list]], int]:
    count = int(toks[idx])
    idx += 1
    out = []
    for _ in range(count):
        ci = float(toks[idx])
        di = float(toks[idx + 1])
        ri = float(toks[idx + 2])
        idx += 3
        conds, idx = parse_block_tokens(toks, idx)
        conseqs, idx = parse_block_tokens(toks, idx)
        out.append((ci, di, ri, conds, conseqs))
    return out, idx


class SymbolicDecompiler:
    """Full 64-bit Warband operand & opcode symbolic formatter."""

    def __init__(self, ms_dir: Path, mod_dir: Path) -> None:
        if str(ms_dir) not in sys.path:
            sys.path.insert(0, str(ms_dir))
        import header_common as hc  # type: ignore
        import header_operations as ho  # type: ignore

        self.lhs_operations: set[int] = set(ho.lhs_operations)
        self.op_names: dict[int, str] = {}
        preferred_skip = {"end_try", "else_try_begin"}
        for name, val in vars(ho).items():
            if isinstance(val, int) and not name.startswith("_") and 0 <= val < 10000:
                if name in preferred_skip and val in self.op_names:
                    continue
                if val not in self.op_names or self.op_names[val] in preferred_skip:
                    self.op_names[val] = name

        # Detect which regN names actually exist in header_common.py (reg0..reg63 + reg65)
        self.defined_regs: set[int] = set()
        for name, val in vars(hc).items():
            if name.startswith("reg") and name[3:].isdigit() and isinstance(val, int):
                self.defined_regs.add(int(name[3:]))

        self.variables: list[str] = [
            ln.strip() for ln in read_text_safe(mod_dir / "variables.txt").splitlines() if ln.strip()
        ]
        self.variable_set: set[str] = set(self.variables)

        q_lines = [ln.strip() for ln in read_text_safe(mod_dir / "quick_strings.txt").splitlines() if ln.strip()]
        self.quick_strings: list[tuple[str, str]] = []
        for ln in q_lines[1:]:
            p = ln.split(" ", 1)
            self.quick_strings.append((p[0], p[1] if len(p) > 1 else ""))

        self.dialog_states: list[str] = [
            ln.strip() for ln in read_text_safe(mod_dir / "dialog_states.txt").splitlines() if ln.strip()
        ]

        # Object ID tables & first-index maps (to protect against duplicate ID collisions)
        self.tables: dict[int, list[str]] = {}
        self.first_idx: dict[int, dict[str, int]] = {}

        # Diagnostics
        self.unknown_opcodes: set[int] = set()
        self.max_reg_seen: int = 0
        self.high_reg_fallbacks: int = 0
        self.unassigned_local_fallbacks: int = 0
        self.duplicate_id_fallbacks: int = 0
        self.slot_790_symbolized: int = 0
        self.empty_qstr_fallbacks: int = 0

    def register_table(self, tag: int, ids: list[str]) -> None:
        self.tables[tag] = ids
        fmap: dict[str, int] = {}
        for idx, oid in enumerate(ids):
            key = convert_to_identifier(oid).lower()
            if key not in fmap:
                fmap[key] = idx
        self.first_idx[tag] = fmap

    def load_stage1_tables(self, ms_dir: Path) -> None:
        """Load already-decompiled Stage 1 object ID tables from module_system/."""
        import importlib

        specs = [
            (TAG_STRING, "module_strings", "strings"),
            (TAG_SKILL, "module_skills", "skills"),
            (TAG_TRACK, "module_music", "tracks"),
            (TAG_ANIMATION, "module_animations", "animations"),
            (TAG_MESH, "module_meshes", "meshes"),
            (TAG_SOUND, "module_sounds", "sounds"),
            (TAG_PARTICLE_SYS, "module_particle_systems", "particle_systems"),
            (TAG_FACTION, "module_factions", "factions"),
            (TAG_SCENE, "module_scenes", "scenes"),
            (TAG_TROOP, "module_troops", "troops"),
            (TAG_PARTY_TPL, "module_party_templates", "party_templates"),
            (TAG_PARTY, "module_parties", "parties"),
            (TAG_QUEST, "module_quests", "quests"),
        ]
        for tag, mod_name, attr in specs:
            mod = importlib.import_module(mod_name)
            rows = getattr(mod, attr)
            self.register_table(tag, [str(r[0]) for r in rows])

    def format_opcode(self, raw_op: int) -> str:
        mod_bits = raw_op & MOD_MASK
        base = raw_op & BASE_MASK
        op_name = self.op_names.get(base)
        if op_name is None:
            self.unknown_opcodes.add(base)
            op_expr = str(base)
        else:
            op_expr = op_name

        parts: list[str] = []
        rem_mod = mod_bits
        if rem_mod & THIS_OR_NEXT_FLAG:
            parts.append("this_or_next")
            rem_mod &= ~THIS_OR_NEXT_FLAG
        if rem_mod & NEG_FLAG:
            parts.append("neg")
            rem_mod &= ~NEG_FLAG
        if rem_mod != 0:
            parts.append(hex(rem_mod))
        parts.append(op_expr)
        return "|".join(parts)

    def _local_name(self, val: int) -> str:
        base = f"lvar_{val}"
        if base in self.variable_set:
            base = f"hsnw_lvar_{val}"
        return ":" + base

    def format_operand(self, base_op: int, arg_idx: int, arg: int, defined_locals: set[int]) -> str:
        # Symbolize slot 790 on troop slot ops
        if base_op in TROOP_SLOT_ARG_IDX and arg_idx == TROOP_SLOT_ARG_IDX[base_op] and arg == SLOT_HX_VIRTUAL_LEVEL:
            self.slot_790_symbolized += 1
            return "slot_hx_virtual_level"

        if arg < 0:
            return str(arg)

        tag = (arg >> OP_NUM_VALUE_BITS) & TAG_MASK
        val = arg & VALUE_MASK_56
        if tag == 0:
            return str(arg)

        if tag == TAG_REGISTER:
            if val > self.max_reg_seen:
                self.max_reg_seen = val
            if val in self.defined_regs:
                return f"reg{val}"
            self.high_reg_fallbacks += 1
            return f"(opmask_register | {val})"

        if tag == TAG_VARIABLE:
            if 0 <= val < len(self.variables):
                return repr("$" + self.variables[val])
            return f"(opmask_variable | {val})"

        if tag == TAG_LOCAL_VARIABLE:
            if val in defined_locals:
                return repr(self._local_name(val))
            self.unassigned_local_fallbacks += 1
            return f"(opmask_local_variable | {val})"

        if tag == TAG_QUICK_STRING:
            if 0 <= val < len(self.quick_strings):
                qtext_raw = self.quick_strings[val][1]
                if not qtext_raw:
                    self.empty_qstr_fallbacks += 1
                    return f"(opmask_quick_string | {val})"
                return repr("@" + qtext_raw.replace("_", " "))
            return f"(opmask_quick_string | {val})"

        if tag in TAG_PREFIX:
            table = self.tables.get(tag)
            fmap = self.first_idx.get(tag)
            prefix = TAG_PREFIX[tag]
            if table is not None and fmap is not None and 0 <= val < len(table):
                oid = table[val]
                key = convert_to_identifier(oid).lower()
                if fmap.get(key) == val:
                    return repr(f"{prefix}_{oid}")
                self.duplicate_id_fallbacks += 1
            return f"(({tag} << op_num_value_bits) | {val})"

        return str(arg)

    def format_block(self, stmts: list[tuple[int, list[int]]], indent: str = "    ") -> str:
        if not stmts:
            return "[]"

        defined_locals: set[int] = set()
        lines = ["["]
        depth = 0
        for raw_op, args in stmts:
            base = raw_op & BASE_MASK
            if base in (3, 5):  # try_end / else_try
                depth = max(0, depth - 1)

            # Match process_operations.py:save_statement(): register LHS local before formatting args
            if base in self.lhs_operations and args:
                a0 = args[0]
                if a0 >= 0 and ((a0 >> OP_NUM_VALUE_BITS) & TAG_MASK) == TAG_LOCAL_VARIABLE:
                    defined_locals.add(a0 & VALUE_MASK_56)

            pad = indent + ("  " * depth)
            op_s = self.format_opcode(raw_op)
            if args:
                arg_s = ", ".join(
                    self.format_operand(base, i, a, defined_locals)
                    for i, a in enumerate(args)
                )
                lines.append(f"{pad}({op_s}, {arg_s}),")
            else:
                lines.append(f"{pad}({op_s}),")

            if base in (4, 5, 6, 7, 11, 12, 16, 17):
                depth += 1

        close_indent = indent[:-2] if len(indent) >= 2 else ""
        lines.append(f"{close_indent}]")
        return "\n".join(lines)


def prescan_all_bytecode_files(mod_dir: Path, dec: SymbolicDecompiler) -> dict[str, Any]:
    parsed: dict[str, Any] = {}

    # 0. map_icons.txt (for upgrading 3 embedded triggers to symbolic operations)
    toks = tokenize(read_text_safe(mod_dir / "map_icons.txt"))
    assert toks[0] == "map_icons_file" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    map_icons = []
    mi_ids = []
    for _ in range(count):
        mid = toks[idx]
        flags = int(toks[idx + 1])
        mesh = toks[idx + 2]
        scale = float(toks[idx + 3])
        sound = int(toks[idx + 4])
        ox, oy, oz = float(toks[idx + 5]), float(toks[idx + 6]), float(toks[idx + 7])
        idx += 8
        trigs, idx = parse_simple_triggers_tokens(toks, idx)
        mi_ids.append(mid)
        map_icons.append((mid, flags, mesh, scale, sound, ox, oy, oz, trigs))
    dec.register_table(TAG_MAP_ICON, mi_ids)
    parsed["map_icons"] = map_icons

    # 1. item_kinds1.txt (line-aware parser)
    lines = [ln.strip() for ln in read_text_safe(mod_dir / "item_kinds1.txt").splitlines() if ln.strip()]
    assert lines[0] == "itemsfile version 3"
    count = int(lines[1])
    li = 2
    items = []
    itm_ids = []
    for _ in range(count):
        p = lines[li].split()
        li += 1
        iid = strip_prefix(p[0], "itm_")
        name = unspace(p[1])
        n_meshes = int(p[3])
        meshes_list = []
        k = 4
        for _ in range(n_meshes):
            meshes_list.append((p[k], int(p[k + 1])))
            k += 2
        itp_flags = int(p[k])
        itc_caps = int(p[k + 1])
        price = int(p[k + 2])
        imodbits = int(p[k + 3])
        w_f = float(p[k + 4])
        abnd = int(p[k + 5])
        h_arm = int(p[k + 6])
        b_arm = int(p[k + 7])
        l_arm = int(p[k + 8])
        diff = int(p[k + 9])
        hp = int(p[k + 10])
        spd = int(p[k + 11])
        mspd = int(p[k + 12])
        wlen = int(p[k + 13])
        ammo = int(p[k + 14])
        tdmg = int(p[k + 15])
        sdmg = int(p[k + 16])

        w_q = int(round(w_f * 4.0)) & 0xFF
        # hit_points (bits 40..55) overlaps swing_damage (bits 50..59) on bits 50..55
        hp_bits = (hp & 0x3FF) if sdmg != 0 else (hp & 0xFFFF)
        stats = (
            (h_arm & 0xFF)
            | ((b_arm & 0xFF) << 8)
            | ((l_arm & 0xFF) << 16)
            | (w_q << 24)
            | ((diff & 0xFF) << 32)
            | (hp_bits << 40)
            | ((sdmg & 0x3FF) << 50)
            | ((tdmg & 0x3FF) << 60)
            | ((wlen & 0x3FF) << 70)
            | ((spd & 0xFF) << 80)
            | ((mspd & 0x3FF) << 90)
            | ((ammo & 0xFF) << 100)
            | ((abnd & 0xFF) << 110)
        )

        n_fac = int(lines[li]); li += 1
        facs: list[int] = []
        if n_fac > 0:
            while len(facs) < n_fac:
                facs.extend(int(x) for x in lines[li].split())
                li += 1

        n_trig = int(lines[li]); li += 1
        trigs = []
        for _ in range(n_trig):
            ttoks = lines[li].split()
            li += 1
            interval = float(ttoks[0])
            stmts, _ = parse_block_tokens(ttoks, 1)
            trigs.append((interval, stmts))

        itm_ids.append(iid)
        items.append((iid, name, meshes_list, itp_flags, itc_caps, price, stats, imodbits, trigs, facs))
    dec.register_table(TAG_ITEM, itm_ids)
    parsed["items"] = items

    # 2. scene_props.txt
    toks = tokenize(read_text_safe(mod_dir / "scene_props.txt"))
    assert toks[0] == "scene_propsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    sprops = []
    sp_ids = []
    for _ in range(count):
        spid = strip_prefix(toks[idx], "spr_")
        flags = int(toks[idx + 1])
        mesh = toks[idx + 3]
        phys = toks[idx + 4]
        idx += 5
        trigs, idx = parse_simple_triggers_tokens(toks, idx)
        sp_ids.append(spid)
        sprops.append((spid, flags, mesh, phys, trigs))
    dec.register_table(TAG_SCENE_PROP, sp_ids)
    parsed["scene_props"] = sprops

    # 3. tableau_materials.txt
    toks = tokenize(read_text_safe(mod_dir / "tableau_materials.txt"))
    count = int(toks[0]); idx = 1
    tableaus = []
    tb_ids = []
    for _ in range(count):
        tid = strip_prefix(toks[idx], "tab_")
        flags = int(toks[idx + 1])
        mat = toks[idx + 2]
        w, h = int(toks[idx + 3]), int(toks[idx + 4])
        min_x, min_y = int(toks[idx + 5]), int(toks[idx + 6])
        max_x, max_y = int(toks[idx + 7]), int(toks[idx + 8])
        idx += 9
        stmts, idx = parse_block_tokens(toks, idx)
        tb_ids.append(tid)
        tableaus.append((tid, flags, mat, w, h, min_x, min_y, max_x, max_y, stmts))
    dec.register_table(TAG_TABLEAU, tb_ids)
    parsed["tableaus"] = tableaus

    # 4. presentations.txt
    toks = tokenize(read_text_safe(mod_dir / "presentations.txt"))
    assert toks[0] == "presentationsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    prsnts = []
    pr_ids = []
    for _ in range(count):
        pid = strip_prefix(toks[idx], "prsnt_")
        flags = int(toks[idx + 1])
        mesh_id = int(toks[idx + 2])
        idx += 3
        trigs, idx = parse_simple_triggers_tokens(toks, idx)
        pr_ids.append(pid)
        prsnts.append((pid, flags, mesh_id, trigs))
    dec.register_table(TAG_PRESENTATION, pr_ids)
    parsed["presentations"] = prsnts

    # 5. scripts.txt
    toks = tokenize(read_text_safe(mod_dir / "scripts.txt"))
    assert toks[0] == "scriptsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    scripts = []
    sc_ids = []
    for _ in range(count):
        sname = toks[idx]
        sval = toks[idx + 1]
        idx += 2
        stmts, idx = parse_block_tokens(toks, idx)
        sc_ids.append(sname)
        scripts.append((sname, sval, stmts))
    dec.register_table(TAG_SCRIPT, sc_ids)
    parsed["scripts"] = scripts

    # 6. mission_templates.txt
    toks = tokenize(read_text_safe(mod_dir / "mission_templates.txt"))
    assert toks[0] == "missionsfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    mts = []
    mt_ids = []
    for _ in range(count):
        mtid = strip_prefix(toks[idx], "mst_")
        flags = int(toks[idx + 2])
        mtype = int(toks[idx + 3])
        desc = unspace(toks[idx + 4])
        n_groups = int(toks[idx + 5])
        idx += 6
        groups = []
        for _ in range(n_groups):
            g0, g1, g2, g3, g4 = (int(toks[idx + k]) for k in range(5))
            n_ovr = int(toks[idx + 5])
            idx += 6
            ovrs = [int(toks[idx + k]) for k in range(n_ovr)]
            idx += n_ovr
            groups.append((g0, g1, g2, g3, g4, ovrs))
        trigs, idx = parse_full_triggers_tokens(toks, idx)
        mt_ids.append(mtid)
        mts.append((mtid, flags, mtype, desc, groups, trigs))
    dec.register_table(TAG_MISSION_TPL, mt_ids)
    parsed["mission_templates"] = mts

    # 7. menus.txt
    toks = tokenize(read_text_safe(mod_dir / "menus.txt"))
    assert toks[0] == "menusfile" and toks[2] == "1"
    count = int(toks[3]); idx = 4
    menus = []
    mn_ids = []
    for _ in range(count):
        mid = strip_prefix(toks[idx], "menu_")
        flags = int(toks[idx + 1])
        text = unspace(toks[idx + 2])
        mesh = toks[idx + 3]
        idx += 4
        ops, idx = parse_block_tokens(toks, idx)
        n_opts = int(toks[idx]); idx += 1
        opts = []
        for _ in range(n_opts):
            oid = strip_prefix(toks[idx], "mno_")
            idx += 1
            oconds, idx = parse_block_tokens(toks, idx)
            otext = unspace(toks[idx]); idx += 1
            oconseqs, idx = parse_block_tokens(toks, idx)
            door = unspace(toks[idx]); idx += 1
            opts.append((oid, oconds, otext, oconseqs, door))
        mn_ids.append(mid)
        menus.append((mid, flags, text, mesh, ops, opts))
    dec.register_table(TAG_MENU, mn_ids)
    parsed["menus"] = menus

    # 8. triggers.txt
    toks = tokenize(read_text_safe(mod_dir / "triggers.txt"))
    assert toks[0] == "triggersfile" and toks[2] == "1"
    t_list, _ = parse_full_triggers_tokens(toks, 3)
    parsed["triggers"] = t_list

    # 9. simple_triggers.txt
    toks = tokenize(read_text_safe(mod_dir / "simple_triggers.txt"))
    assert toks[0] == "simple_triggers_file" and toks[2] == "1"
    st_list, _ = parse_simple_triggers_tokens(toks, 3)
    parsed["simple_triggers"] = st_list

    # 10. conversation.txt
    toks = tokenize(read_text_safe(mod_dir / "conversation.txt"))
    assert toks[0] == "dialogsfile" and toks[2] == "2"
    count = int(toks[3]); idx = 4
    dialogs = []
    for _ in range(count):
        speaker = int(toks[idx + 1])
        in_state = int(toks[idx + 2])
        idx += 3
        conds, idx = parse_block_tokens(toks, idx)
        text_tok = toks[idx]; idx += 1
        text = "" if text_tok == "NO_TEXT" else unspace(text_tok)
        out_state = int(toks[idx]); idx += 1
        conseqs, idx = parse_block_tokens(toks, idx)
        voice = toks[idx]; idx += 1
        dialogs.append((speaker, in_state, conds, text, out_state, conseqs, voice))
    parsed["dialogs"] = dialogs

    return parsed


def emit_all_bytecode_modules(ms_dir: Path, dec: SymbolicDecompiler, parsed: dict[str, Any]) -> None:
    hdr = (
        "# -*- coding: utf-8 -*-\n"
        "from header_common import *\n"
        "from header_operations import *\n"
        "from module_constants import *\n"
    )

    # 0. Upgrade module_map_icons.py (3 icons with symbolic triggers)
    out = [hdr, "from header_map_icons import *", "map_icons = ["]
    for mid, flags, mesh, scale, sound, ox, oy, oz, trigs in parsed["map_icons"]:
        if trigs:
            t_strs = [f"({iv!r}, {dec.format_block(st, '      ')})" for iv, st in trigs]
            out.append(
                f"  ({mid!r}, {flags}, {mesh!r}, {scale!r}, {sound}, {ox!r}, {oy!r}, {oz!r}, [\n    "
                + ",\n    ".join(t_strs)
                + "\n  ]),"
            )
        else:
            out.append(f"  ({mid!r}, {flags}, {mesh!r}, {scale!r}, {sound}, {ox!r}, {oy!r}, {oz!r}),")
    out.append("]\n")
    (ms_dir / "module_map_icons.py").write_text("\n".join(out), encoding="utf-8")

    # 1. module_items.py
    out = [hdr, "from header_items import *", "items = ["]
    for iid, name, meshes_list, itp, itc, price, stats, imod, trigs, facs in parsed["items"]:
        if trigs:
            t_strs = [f"({iv!r}, {dec.format_block(st, '      ')})" for iv, st in trigs]
            trig_s = "[\n    " + ",\n    ".join(t_strs) + "\n  ]"
        else:
            trig_s = "[]"
        if facs:
            out.append(f"  [{iid!r}, {name!r}, {meshes_list!r}, {itp}, {itc}, {price}, {stats}, {imod}, {trig_s}, {facs!r}],")
        elif trigs:
            out.append(f"  [{iid!r}, {name!r}, {meshes_list!r}, {itp}, {itc}, {price}, {stats}, {imod}, {trig_s}],")
        else:
            out.append(f"  [{iid!r}, {name!r}, {meshes_list!r}, {itp}, {itc}, {price}, {stats}, {imod}],")
    out.append("]\n")
    (ms_dir / "module_items.py").write_text("\n".join(out), encoding="utf-8")

    # 2. module_scene_props.py
    out = [hdr, "from header_scene_props import *", "scene_props = ["]
    for spid, flags, mesh, phys, trigs in parsed["scene_props"]:
        if trigs:
            t_strs = [f"({iv!r}, {dec.format_block(st, '      ')})" for iv, st in trigs]
            trig_s = "[\n    " + ",\n    ".join(t_strs) + "\n  ]"
        else:
            trig_s = "[]"
        out.append(f"  ({spid!r}, {flags}, {mesh!r}, {phys!r}, {trig_s}),")
    out.append("]\n")
    (ms_dir / "module_scene_props.py").write_text("\n".join(out), encoding="utf-8")

    # 3. module_tableau_materials.py
    out = [hdr, "from header_tableau_materials import *", "tableaus = ["]
    for tid, flags, mat, w, h, min_x, min_y, max_x, max_y, stmts in parsed["tableaus"]:
        blk = dec.format_block(stmts, "    ")
        out.append(f"  ({tid!r}, {flags}, {mat!r}, {w}, {h}, {min_x}, {min_y}, {max_x}, {max_y}, {blk}),")
    out.append("]\n")
    (ms_dir / "module_tableau_materials.py").write_text("\n".join(out), encoding="utf-8")

    # 4. module_presentations.py
    out = [hdr, "from header_presentations import *", "presentations = ["]
    for pid, flags, mesh_id, trigs in parsed["presentations"]:
        t_strs = [f"({iv!r}, {dec.format_block(st, '      ')})" for iv, st in trigs]
        trig_s = "[\n    " + ",\n    ".join(t_strs) + "\n  ]" if t_strs else "[]"
        out.append(f"  ({pid!r}, {flags}, {mesh_id}, {trig_s}),")
    out.append("]\n")
    (ms_dir / "module_presentations.py").write_text("\n".join(out), encoding="utf-8")

    # 5. module_scripts.py
    out = [hdr, "scripts = ["]
    for sname, sval, stmts in parsed["scripts"]:
        blk = dec.format_block(stmts, "    ")
        if sval == "-1":
            out.append(f"  ({sname!r}, {blk}),")
        else:
            out.append(f"  ({sname!r}, {float(sval)!r}, {blk}),")
    out.append("]\n")
    (ms_dir / "module_scripts.py").write_text("\n".join(out), encoding="utf-8")

    # 6. module_mission_templates.py
    out = [hdr, "from header_mission_templates import *", "mission_templates = ["]
    for mtid, flags, mtype, desc, groups, trigs in parsed["mission_templates"]:
        t_strs = []
        for ci, di, ri, conds, conseqs in trigs:
            c1 = dec.format_block(conds, "        ")
            c2 = dec.format_block(conseqs, "        ")
            t_strs.append(f"({ci!r}, {di!r}, {ri!r}, {c1}, {c2})")
        trig_s = "[\n      " + ",\n      ".join(t_strs) + "\n    ]" if t_strs else "[]"
        out.append(f"  ({mtid!r}, {flags}, {mtype}, {desc!r}, {groups!r}, {trig_s}),")
    out.append("]\n")
    (ms_dir / "module_mission_templates.py").write_text("\n".join(out), encoding="utf-8")

    # 7. module_game_menus.py
    out = [hdr, "from header_game_menus import *", "game_menus = ["]
    for mid, flags, text, mesh, ops, opts in parsed["menus"]:
        ops_s = dec.format_block(ops, "    ")
        opt_strs = []
        for oid, oconds, otext, oconseqs, door in opts:
            c1 = dec.format_block(oconds, "        ")
            c2 = dec.format_block(oconseqs, "        ")
            if door == ".":
                opt_strs.append(f"({oid!r}, {c1}, {otext!r}, {c2})")
            else:
                opt_strs.append(f"({oid!r}, {c1}, {otext!r}, {c2}, {door!r})")
        opts_s = "[\n      " + ",\n      ".join(opt_strs) + "\n    ]" if opt_strs else "[]"
        out.append(f"  ({mid!r}, {flags}, {text!r}, {mesh!r}, {ops_s}, {opts_s}),")
    out.append("]\n")
    (ms_dir / "module_game_menus.py").write_text("\n".join(out), encoding="utf-8")

    # 8. module_triggers.py
    out = [hdr, "from header_triggers import *", "triggers = ["]
    for ci, di, ri, conds, conseqs in parsed["triggers"]:
        c1 = dec.format_block(conds, "    ")
        c2 = dec.format_block(conseqs, "    ")
        out.append(f"  ({ci!r}, {di!r}, {ri!r}, {c1}, {c2}),")
    out.append("]\n")
    (ms_dir / "module_triggers.py").write_text("\n".join(out), encoding="utf-8")

    # 9. module_simple_triggers.py
    out = [hdr, "from header_triggers import *", "simple_triggers = ["]
    for iv, stmts in parsed["simple_triggers"]:
        blk = dec.format_block(stmts, "    ")
        out.append(f"  ({iv!r}, {blk}),")
    out.append("]\n")
    (ms_dir / "module_simple_triggers.py").write_text("\n".join(out), encoding="utf-8")

    # 10. module_dialogs.py
    out = [hdr, "from header_dialogs import *", "dialogs = ["]
    dstates = dec.dialog_states
    for speaker, in_s, conds, text, out_s, conseqs, voice in parsed["dialogs"]:
        in_tok = dstates[in_s] if 0 <= in_s < len(dstates) else f"state_{in_s}"
        out_tok = dstates[out_s] if 0 <= out_s < len(dstates) else f"state_{out_s}"
        c1 = dec.format_block(conds, "    ")
        c2 = dec.format_block(conseqs, "    ")
        if voice == "NO_VOICEOVER":
            out.append(f"  [{speaker}, {in_tok!r}, {c1}, {text!r}, {out_tok!r}, {c2}],")
        else:
            out.append(f"  [{speaker}, {in_tok!r}, {c1}, {text!r}, {out_tok!r}, {c2}, {voice!r}],")
    out.append("]\n")
    (ms_dir / "module_dialogs.py").write_text("\n".join(out), encoding="utf-8")


def run_stage2_decompile(
    mod_dir: Path = DEFAULT_MOD_DIR,
    ms_dir: Path = DEFAULT_MS_DIR,
) -> dict[str, Any]:
    mod_dir = mod_dir.resolve()
    ms_dir = ms_dir.resolve()

    dec = SymbolicDecompiler(ms_dir, mod_dir)
    dec.load_stage1_tables(ms_dir)
    parsed = prescan_all_bytecode_files(mod_dir, dec)
    emit_all_bytecode_modules(ms_dir, dec, parsed)

    # Check dialog_states parity: verify every input_state is reachable from built-in 0..14 or output_states
    out_state_set = set(range(15)) | {d[4] for d in parsed["dialogs"]}
    orphan_in_states = sorted({d[1] for d in parsed["dialogs"] if d[1] not in out_state_set})

    report: dict[str, Any] = {
        "source_mod_dir": str(mod_dir),
        "output_ms_dir": str(ms_dir),
        "counts": {
            "items": len(parsed["items"]),
            "scene_props": len(parsed["scene_props"]),
            "tableaus": len(parsed["tableaus"]),
            "presentations": len(parsed["presentations"]),
            "scripts": len(parsed["scripts"]),
            "mission_templates": len(parsed["mission_templates"]),
            "game_menus": len(parsed["menus"]),
            "triggers": len(parsed["triggers"]),
            "simple_triggers": len(parsed["simple_triggers"]),
            "dialogs": len(parsed["dialogs"]),
            "map_icons": len(parsed["map_icons"]),
            "dialog_states_src": len(dec.dialog_states),
            "quick_strings_src": len(dec.quick_strings),
        },
        "diagnostics": {
            "unknown_opcodes": sorted(dec.unknown_opcodes),
            "max_reg_seen": dec.max_reg_seen,
            "high_reg_fallbacks": dec.high_reg_fallbacks,
            "unassigned_local_fallbacks": dec.unassigned_local_fallbacks,
            "duplicate_id_fallbacks": dec.duplicate_id_fallbacks,
            "slot_790_symbolized": dec.slot_790_symbolized,
            "empty_qstr_fallbacks": dec.empty_qstr_fallbacks,
            "orphan_dialog_input_states": orphan_in_states,
        },
    }
    (ms_dir / "stage2_decompile_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mod-dir", type=Path, default=DEFAULT_MOD_DIR)
    ap.add_argument("--ms-dir", type=Path, default=DEFAULT_MS_DIR)
    args = ap.parse_args()
    rep = run_stage2_decompile(args.mod_dir, args.ms_dir)
    print("Stage 2 bytecode decompile complete:", json.dumps(rep["counts"], ensure_ascii=False))
    print("Diagnostics:", json.dumps(rep["diagnostics"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
