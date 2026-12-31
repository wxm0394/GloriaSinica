#!/usr/bin/env python3
"""Read-only full-coverage private opcode context-slicing & dataflow audit
for Gloria Sinica: Han Xiongnu Wars (HSNW v2.725 + DLC Online Mod v1048).

Strictly read-only on all game assets, configs, and built Mod artifacts.
Outputs:
  - warband_mod_port/private_opcode_slice_audit.json
  - warband_mod_port/private_opcode_slice_audit.md
"""
from __future__ import annotations

import ast
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

PORT_DIR = Path(__file__).resolve().parent
WORKSPACE = PORT_DIR.parent
SRC_HSNW = WORKSPACE / "Modules" / "GloriaSinica Han Xiongnu Wars"
SRC_DLC = WORKSPACE / "Modules" / "DLC Online Mod"

OUT_JSON = PORT_DIR / "private_opcode_slice_audit.json"
OUT_MD = PORT_DIR / "private_opcode_slice_audit.md"

OPCODE_REMAP = {6: 12, 7: 11, 11: 6, 12: 7}
PRIVATE_OPCODES = {617, 1032, 1102, 1497, 1498, 1499, 1500, 2502}
BASE_MASK = 0x0FFFFFFF
NEG_FLAG = 0x80000000
THIS_OR_NEXT_FLAG = 0x40000000

OP_NUM_VALUE_BITS = 56
VALUE_MASK = (1 << OP_NUM_VALUE_BITS) - 1

TAG_NAMES = {
    0: "immediate",
    1: "reg",
    2: "global",
    3: "string",
    4: "item",
    5: "troop",
    6: "faction",
    7: "quest",
    8: "party_tpl",
    9: "party",
    10: "scene",
    11: "mission_tpl",
    12: "menu",
    13: "script",
    14: "particle_sys",
    15: "scene_prop",
    16: "sound",
    17: "local",
    18: "map_icon",
    19: "skill",
    20: "mesh",
    21: "presentation",
    22: "quick_string",
    23: "track",
    24: "tableau",
    25: "animation",
}

BYTECODE_FILES = [
    "scripts.txt",
    "mission_templates.txt",
    "menus.txt",
    "simple_triggers.txt",
    "triggers.txt",
    "presentations.txt",
    "conversation.txt",
    "item_kinds1.txt",
    "scene_props.txt",
    "tableau_materials.txt",
]

_TOKEN_RE = re.compile(rb"\S+")


def _tokenize(raw: bytes) -> list[tuple[int, int, bytes]]:
    return [(m.start(), m.end(), m.group()) for m in _TOKEN_RE.finditer(raw)]


def _parse_int(tok: bytes) -> int:
    return int(tok)


def _decode_tok(tok: bytes) -> str:
    return tok.decode("utf-8", errors="replace")


def _parse_block(toks: list[tuple[int, int, bytes]], start_idx: int) -> tuple[list[dict[str, Any]], int]:
    if start_idx >= len(toks):
        return [], start_idx
    num_ops = _parse_int(toks[start_idx][2])
    stmts: list[dict[str, Any]] = []
    idx = start_idx + 1
    for stmt_i in range(num_ops):
        if idx >= len(toks):
            break
        raw_op = _parse_int(toks[idx][2])
        argc = _parse_int(toks[idx + 1][2]) if idx + 1 < len(toks) else 0
        args: list[int] = []
        for a in range(argc):
            if idx + 2 + a < len(toks):
                args.append(_parse_int(toks[idx + 2 + a][2]))
        stmts.append({
            "stmt_idx": stmt_i,
            "raw_op": raw_op,
            "argc": argc,
            "args": args,
        })
        idx += 2 + argc
    return stmts, idx


# ---------------------------------------------------------------------------
# Load standard Warband header_operations.py (AST-safe, with fallback)
# ---------------------------------------------------------------------------
def load_warband_opcodes() -> tuple[dict[int, str], set[int], set[int], set[int]]:
    """Return (op_id -> name, lhs_ops, global_lhs_ops, can_fail_ops)."""
    candidates = [
        WORKSPACE.parent / "Mount Blade Warband" / "game" / "mod_source" / "1867_source" / "header_operations.py",
        WORKSPACE.parent / "Mount Blade Warband" / "game" / "Modules" / "SnS_remake" / "module_system" / "header_operations.py",
        WORKSPACE.parent / "Mount Blade Warband" / "game" / "Modules" / "SolidAndShade_Rebuilt" / "SnS_ModuleSystem" / "header_operations.py",
    ]
    deprecated = {"end_try", "else_try_begin", "try_for_prop_instances_deprecated"}
    for path in candidates:
        if not path.is_file():
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src, filename=str(path))
        except SyntaxError:
            continue
        name_to_val: dict[str, int] = {}
        id_to_name: dict[int, str] = {}
        list_sets: dict[str, set[int]] = {
            "lhs_operations": set(),
            "global_lhs_operations": set(),
            "can_fail_operations": set(),
        }
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                var_name = node.targets[0].id
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
                    val = node.value.value
                    name_to_val[var_name] = val
                    if 0 <= val < 0x10000 and var_name not in deprecated:
                        if val not in id_to_name:
                            id_to_name[val] = var_name
                elif var_name in list_sets and isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                    for elt in node.value.elts:
                        if isinstance(elt, ast.Name) and elt.id in name_to_val:
                            list_sets[var_name].add(name_to_val[elt.id])
                        elif isinstance(elt, ast.Constant) and isinstance(elt.value, int):
                            list_sets[var_name].add(elt.value)
        if len(id_to_name) > 200:
            # Ensure canonical control-flow names
            id_to_name[1] = "call_script"
            id_to_name[3] = "try_end"
            id_to_name[4] = "try_begin"
            id_to_name[5] = "else_try"
            id_to_name[6] = "try_for_range"
            id_to_name[7] = "try_for_range_backwards"
            id_to_name[11] = "try_for_parties"
            id_to_name[12] = "try_for_agents"
            return (
                id_to_name,
                list_sets["lhs_operations"],
                list_sets["global_lhs_operations"],
                list_sets["can_fail_operations"],
            )

    # Minimal fallback if no external header_operations.py is present
    fallback_names = {
        1: "call_script", 3: "try_end", 4: "try_begin", 5: "else_try",
        6: "try_for_range", 7: "try_for_range_backwards", 11: "try_for_parties",
        12: "try_for_agents", 16: "try_for_prop_instances", 17: "try_for_players",
        21: "store_script_param_1", 22: "store_script_param_2", 23: "store_script_param",
        30: "ge", 31: "eq", 32: "gt", 33: "is_between",
        500: "troop_set_slot", 502: "party_set_slot", 505: "agent_set_slot", 509: "team_set_slot",
        520: "troop_get_slot", 522: "party_get_slot", 525: "agent_get_slot", 529: "team_get_slot",
        2105: "val_add", 2106: "val_sub", 2107: "val_mul", 2108: "val_div",
        2120: "store_add", 2121: "store_sub", 2122: "store_mul", 2123: "store_div",
        2133: "assign",
    }
    return fallback_names, {21, 22, 23, 520, 522, 525, 529, 2120, 2121, 2122, 2123, 2133}, {2105, 2106, 2107, 2108}, {30, 31, 32, 33}


# ---------------------------------------------------------------------------
# Symbol table loader per source Mod
# ---------------------------------------------------------------------------
class ModSymbols:
    def __init__(self, mod_dir: Path) -> None:
        self.mod_dir = mod_dir
        self.tables: dict[int, list[str]] = {}
        self._load_all()

    def _read_lines(self, fname: str) -> list[str]:
        p = self.mod_dir / fname
        if not p.is_file():
            return []
        return p.read_bytes().decode("utf-8-sig", errors="replace").splitlines()

    def _load_simple_header(self, fname: str, skip_lines: int) -> list[str]:
        lines = self._read_lines(fname)
        out: list[str] = []
        for line in lines[skip_lines:]:
            s = line.strip()
            if s:
                out.append(s.split()[0])
        return out

    def _load_all(self) -> None:
        # 2: variables.txt (1 per line, no header)
        self.tables[2] = [l.strip() for l in self._read_lines("variables.txt") if l.strip()]
        # 3: strings.txt (2 header lines)
        self.tables[3] = self._load_simple_header("strings.txt", 2)
        # 4: item_kinds1.txt (lines starting with itm_)
        self.tables[4] = [
            l.strip().split()[0]
            for l in self._read_lines("item_kinds1.txt")
            if l.lstrip().startswith("itm_")
        ]
        # 5: troops.txt (lines starting with trp_)
        self.tables[5] = [
            l.strip().split()[0]
            for l in self._read_lines("troops.txt")
            if l.lstrip().startswith("trp_")
        ]
        # 6: factions.txt (lines starting with fac_)
        self.tables[6] = [
            l.strip().split()[0]
            for l in self._read_lines("factions.txt")
            if l.lstrip().startswith("fac_")
        ]
        # 7: quests.txt (lines starting with qst_)
        self.tables[7] = [
            l.strip().split()[0]
            for l in self._read_lines("quests.txt")
            if l.lstrip().startswith("qst_")
        ]
        # 8: party_templates.txt (lines starting with pt_)
        self.tables[8] = [
            l.strip().split()[0]
            for l in self._read_lines("party_templates.txt")
            if l.lstrip().startswith("pt_")
        ]
        # 9: parties.txt (tokens containing p_)
        parties: list[str] = []
        for l in self._read_lines("parties.txt"):
            parts = l.strip().split()
            if len(parts) >= 4 and parts[3].startswith("p_"):
                parties.append(parts[3])
        self.tables[9] = parties
        # 10: scenes.txt (lines starting with scn_)
        self.tables[10] = [
            l.strip().split()[0]
            for l in self._read_lines("scenes.txt")
            if l.lstrip().startswith("scn_")
        ]
        # 11: mission_templates.txt (lines starting with mst_)
        self.tables[11] = [
            l.strip().split()[0]
            for l in self._read_lines("mission_templates.txt")
            if l.lstrip().startswith("mst_")
        ]
        # 12: menus.txt (lines starting with menu_)
        self.tables[12] = [
            l.strip().split()[0]
            for l in self._read_lines("menus.txt")
            if l.lstrip().startswith("menu_")
        ]
        # 13: scripts.txt (every 2 lines after 2 header lines)
        s_lines = self._read_lines("scripts.txt")
        self.tables[13] = [
            s_lines[i].strip().split()[0]
            for i in range(2, len(s_lines), 2)
            if s_lines[i].strip()
        ]
        # 14: particle_systems.txt
        self.tables[14] = [
            l.strip().split()[0]
            for l in self._read_lines("particle_systems.txt")
            if l.lstrip().startswith("psys_")
        ]
        # 15: scene_props.txt
        self.tables[15] = [
            l.strip().split()[0]
            for l in self._read_lines("scene_props.txt")
            if l.lstrip().startswith("spr_")
        ]
        # 16: sounds.txt (after sound files list)
        snd_lines = self._read_lines("sounds.txt")
        snd_names: list[str] = []
        if len(snd_lines) >= 2:
            try:
                n_files = int(snd_lines[1].strip())
                for l in snd_lines[2 + n_files + 1 :]:
                    parts = l.strip().split()
                    if parts and parts[0].startswith("snd_"):
                        snd_names.append(parts[0])
            except ValueError:
                pass
        self.tables[16] = snd_names
        # 18: map_icons.txt
        self.tables[18] = [
            l.strip().split()[0]
            for l in self._read_lines("map_icons.txt")[2:]
            if l.strip() and not l.strip()[0].isdigit() and not l.strip().startswith("-")
        ]
        # 19: skills.txt
        self.tables[19] = [
            l.strip().split()[0]
            for l in self._read_lines("skills.txt")
            if l.lstrip().startswith("skl_")
        ]
        # 20: meshes.txt
        self.tables[20] = [
            l.strip().split()[0]
            for l in self._read_lines("meshes.txt")
            if l.lstrip().startswith("mesh_")
        ]
        # 21: presentations.txt
        self.tables[21] = [
            l.strip().split()[0]
            for l in self._read_lines("presentations.txt")
            if l.lstrip().startswith("prsnt_")
        ]
        # 22: quick_strings.txt (1 header line)
        self.tables[22] = self._load_simple_header("quick_strings.txt", 1)
        # 23: music.txt (1 header line)
        self.tables[23] = self._load_simple_header("music.txt", 1)
        # 24: tableau_materials.txt
        self.tables[24] = [
            l.strip().split()[0]
            for l in self._read_lines("tableau_materials.txt")
            if l.lstrip().startswith("tab_")
        ]
        # 25: actions.txt
        self.tables[25] = [
            l.strip().split()[0]
            for l in self._read_lines("actions.txt")[1:]
            if l.strip() and not l.strip()[0].isdigit() and not l.strip().startswith("-")
        ]

    def decode_arg(self, raw_val: int) -> dict[str, Any]:
        if raw_val < 0:
            return {"raw": raw_val, "tag": 0, "kind": "immediate", "index": raw_val, "sym": str(raw_val)}
        tag = raw_val >> OP_NUM_VALUE_BITS
        idx = raw_val & VALUE_MASK
        kind = TAG_NAMES.get(tag, f"tag{tag}")
        if tag == 0:
            sym = str(idx)
        elif tag == 1:
            sym = f"reg{idx}"
        elif tag == 2:
            tbl = self.tables.get(2, [])
            name = tbl[idx] if 0 <= idx < len(tbl) else f"g_{idx}"
            sym = f"${name}"
        elif tag == 17:
            sym = f":local{idx}"
        elif tag in self.tables:
            tbl = self.tables[tag]
            sym = tbl[idx] if 0 <= idx < len(tbl) else f"{kind}_{idx}"
        else:
            sym = f"{kind}_{idx}"
        return {"raw": raw_val, "tag": tag, "kind": kind, "index": idx, "sym": sym}


# ---------------------------------------------------------------------------
# Metadata-preserving parsers for all 10 bytecode files
# ---------------------------------------------------------------------------
def parse_scripts_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    s_idx = 0
    while idx < len(toks):
        if idx + 1 >= len(toks):
            break
        name = _decode_tok(toks[idx][2])
        idx += 2
        stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": f"script_{name}",
            "container_index": s_idx,
            "subblock": "body",
            "is_condition_block": False,
            "stmts": stmts,
        })
        s_idx += 1
    if idx != len(toks):
        raise ValueError(f"scripts.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_mission_templates_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    mt_idx = 0
    while idx < len(toks):
        if idx + 3 >= len(toks):
            break
        mst_name = _decode_tok(toks[idx][2])
        idx += 4
        if idx >= len(toks):
            break
        idx += 1  # description
        if idx >= len(toks):
            break
        num_spawn = _parse_int(toks[idx][2])
        idx += 1
        for _ in range(num_spawn):
            num_override = _parse_int(toks[idx + 5][2])
            idx += 6 + num_override
        num_triggers = _parse_int(toks[idx][2])
        idx += 1
        for t_idx in range(num_triggers):
            if idx + 2 >= len(toks):
                break
            t_check = _decode_tok(toks[idx][2])
            t_delay = _decode_tok(toks[idx + 1][2])
            t_rearm = _decode_tok(toks[idx + 2][2])
            idx += 3
            trig_label = f"trigger[{t_idx}]({t_check},{t_delay},{t_rearm})"
            cond_stmts, idx = _parse_block(toks, idx)
            out.append({
                "container": mst_name,
                "container_index": mt_idx,
                "subblock": f"{trig_label}.cond",
                "is_condition_block": True,
                "stmts": cond_stmts,
            })
            conseq_stmts, idx = _parse_block(toks, idx)
            out.append({
                "container": mst_name,
                "container_index": mt_idx,
                "subblock": f"{trig_label}.conseq",
                "is_condition_block": False,
                "stmts": conseq_stmts,
            })
        mt_idx += 1
    if idx != len(toks):
        raise ValueError(f"mission_templates.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_triggers_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    t_idx = 0
    while idx < len(toks):
        t_check = _decode_tok(toks[idx][2])
        t_delay = _decode_tok(toks[idx + 1][2])
        t_rearm = _decode_tok(toks[idx + 2][2])
        idx += 3
        name = f"trigger[{t_idx}]({t_check},{t_delay},{t_rearm})"
        cond_stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": name,
            "container_index": t_idx,
            "subblock": "cond",
            "is_condition_block": True,
            "stmts": cond_stmts,
        })
        conseq_stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": name,
            "container_index": t_idx,
            "subblock": "conseq",
            "is_condition_block": False,
            "stmts": conseq_stmts,
        })
        t_idx += 1
    if idx != len(toks):
        raise ValueError(f"triggers.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_simple_triggers_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    t_idx = 0
    while idx < len(toks):
        interval = _decode_tok(toks[idx][2])
        idx += 1
        stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": f"simple_trigger[{t_idx}](interval={interval})",
            "container_index": t_idx,
            "subblock": "body",
            "is_condition_block": False,
            "stmts": stmts,
        })
        t_idx += 1
    if idx != len(toks):
        raise ValueError(f"simple_triggers.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_menus_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    m_idx = 0
    while idx < len(toks):
        if idx + 3 >= len(toks):
            break
        menu_id = _decode_tok(toks[idx][2])
        idx += 4
        cond_stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": menu_id,
            "container_index": m_idx,
            "subblock": "menu_cond",
            "is_condition_block": False,  # menu top block executes on enter
            "stmts": cond_stmts,
        })
        if idx >= len(toks):
            break
        num_choices = _parse_int(toks[idx][2])
        idx += 1
        for o_idx in range(num_choices):
            mno_id = _decode_tok(toks[idx][2])
            idx += 1
            opt_cond, idx = _parse_block(toks, idx)
            out.append({
                "container": menu_id,
                "container_index": m_idx,
                "subblock": f"option[{o_idx}]:{mno_id}.cond",
                "is_condition_block": True,
                "stmts": opt_cond,
            })
            idx += 1  # text
            opt_conseq, idx = _parse_block(toks, idx)
            out.append({
                "container": menu_id,
                "container_index": m_idx,
                "subblock": f"option[{o_idx}]:{mno_id}.conseq",
                "is_condition_block": False,
                "stmts": opt_conseq,
            })
            idx += 1  # door name
        m_idx += 1
    if idx != len(toks):
        raise ValueError(f"menus.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_conversation_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    d_idx = 0
    while idx < len(toks):
        if idx + 2 >= len(toks):
            break
        dlga_id = _decode_tok(toks[idx][2])
        speaker = _decode_tok(toks[idx + 1][2])
        start_state = _decode_tok(toks[idx + 2][2])
        idx += 3
        cond_stmts, idx = _parse_block(toks, idx)
        text_tok = _decode_tok(toks[idx][2])[:80] if idx < len(toks) else ""
        idx += 1
        end_state = _decode_tok(toks[idx][2]) if idx < len(toks) else ""
        idx += 1
        conseq_stmts, idx = _parse_block(toks, idx)
        idx += 1  # voiceover
        container = f"dialog[{d_idx}]:{dlga_id}(spk={speaker},{start_state}->{end_state})"
        out.append({
            "container": container,
            "container_index": d_idx,
            "subblock": f"cond(text={text_tok})",
            "is_condition_block": True,
            "stmts": cond_stmts,
        })
        out.append({
            "container": container,
            "container_index": d_idx,
            "subblock": f"conseq(text={text_tok})",
            "is_condition_block": False,
            "stmts": conseq_stmts,
        })
        d_idx += 1
    if idx != len(toks):
        raise ValueError(f"conversation.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_presentations_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    p_idx = 0
    while idx < len(toks):
        if idx + 3 >= len(toks):
            break
        prsnt_id = _decode_tok(toks[idx][2])
        num_triggers = _parse_int(toks[idx + 3][2])
        idx += 4
        for t_idx in range(num_triggers):
            ev = _decode_tok(toks[idx][2])
            idx += 1
            stmts, idx = _parse_block(toks, idx)
            out.append({
                "container": prsnt_id,
                "container_index": p_idx,
                "subblock": f"trigger[{t_idx}](event={ev})",
                "is_condition_block": False,
                "stmts": stmts,
            })
        p_idx += 1
    if idx != len(toks):
        raise ValueError(f"presentations.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_item_kinds_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 3
    total_items = _parse_int(toks[idx][2])
    idx += 1
    out: list[dict[str, Any]] = []
    for item_idx in range(total_items):
        while idx < len(toks) and not toks[idx][2].lstrip().startswith(b"itm_"):
            idx += 1
        itm_id = _decode_tok(toks[idx][2])
        item_line_start = toks[idx][0]
        nl = raw.find(b"\n", item_line_start)
        if nl == -1:
            nl = len(raw)
        while idx < len(toks) and toks[idx][0] < nl:
            idx += 1
        some_flag = _parse_int(toks[idx][2])
        idx += 1
        if some_flag > 0:
            idx += some_flag
        num_triggers = _parse_int(toks[idx][2])
        idx += 1
        for t_idx in range(num_triggers):
            ev = _decode_tok(toks[idx][2])
            idx += 1
            stmts, idx = _parse_block(toks, idx)
            out.append({
                "container": itm_id,
                "container_index": item_idx,
                "subblock": f"trigger[{t_idx}](event={ev})",
                "is_condition_block": False,
                "stmts": stmts,
            })
    if idx != len(toks):
        raise ValueError(f"item_kinds1.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_scene_props_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 4
    out: list[dict[str, Any]] = []
    sp_idx = 0
    while idx < len(toks):
        if idx + 5 >= len(toks):
            break
        spr_id = _decode_tok(toks[idx][2])
        num_triggers = _parse_int(toks[idx + 5][2])
        idx += 6
        for t_idx in range(num_triggers):
            ev = _decode_tok(toks[idx][2])
            idx += 1
            stmts, idx = _parse_block(toks, idx)
            out.append({
                "container": spr_id,
                "container_index": sp_idx,
                "subblock": f"trigger[{t_idx}](event={ev})",
                "is_condition_block": False,
                "stmts": stmts,
            })
        sp_idx += 1
    if idx != len(toks):
        raise ValueError(f"scene_props.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


def parse_tableau_meta(raw: bytes) -> list[dict[str, Any]]:
    toks = _tokenize(raw)
    idx = 1
    out: list[dict[str, Any]] = []
    tb_idx = 0
    while idx < len(toks):
        if idx + 8 >= len(toks):
            break
        tb_id = _decode_tok(toks[idx][2])
        idx += 9
        stmts, idx = _parse_block(toks, idx)
        out.append({
            "container": tb_id,
            "container_index": tb_idx,
            "subblock": "body",
            "is_condition_block": False,
            "stmts": stmts,
        })
        tb_idx += 1
    if idx != len(toks):
        raise ValueError(f"tableau_materials.txt unconsumed tokens: {idx}/{len(toks)}")
    return out


META_PARSERS = {
    "scripts.txt": parse_scripts_meta,
    "mission_templates.txt": parse_mission_templates_meta,
    "triggers.txt": parse_triggers_meta,
    "simple_triggers.txt": parse_simple_triggers_meta,
    "menus.txt": parse_menus_meta,
    "conversation.txt": parse_conversation_meta,
    "presentations.txt": parse_presentations_meta,
    "item_kinds1.txt": parse_item_kinds_meta,
    "scene_props.txt": parse_scene_props_meta,
    "tableau_materials.txt": parse_tableau_meta,
}


# ---------------------------------------------------------------------------
# Instruction formatting & dataflow helpers
# ---------------------------------------------------------------------------
OPEN_BLOCK_OPS = {4, 6, 7, 11, 12, 16, 17}
ELSE_OP = 5
CLOSE_OP = 3

# Opcodes whose arg0 is a string register sN (write) or read
STR_WRITE_PREFIXES = ("str_store_", "str_clear")
STR_READ_PREFIXES = ("str_is_empty", "display_message", "display_log_message", "tutorial_box", "question_box", "dialog_box", "overlay_set_text", "create_text_overlay", "set_result_string")
POS_WRITE_PREFIXES = ("init_position", "copy_position", "agent_get_position", "agent_get_look_position", "prop_instance_get_position", "party_get_position", "entry_point_get_position", "mission_cam_get_position", "mouse_get_position", "get_scene_boundaries", "map_get_random_position_around_position", "map_get_land_position_around_position")
POS_READ_PREFIXES = ("position_", "get_distance_between_positions", "get_sq_distance_between_positions", "agent_set_scripted_destination", "agent_set_position", "set_spawn_position", "prop_instance_set_position", "prop_instance_animate_to_position", "particle_system_burst", "particle_system_emit", "play_sound_at_position", "mission_cam_set_position", "mission_cam_animate_to_position", "add_missile", "cast_ray", "team_give_order")


def resolve_std_op(raw_op: int, op_names: dict[int, str]) -> tuple[int, str, list[str]]:
    base = raw_op & BASE_MASK
    std_base = OPCODE_REMAP.get(base, base)
    mods: list[str] = []
    if raw_op & NEG_FLAG:
        mods.append("neg")
    if raw_op & THIS_OR_NEXT_FLAG:
        mods.append("this_or_next")
    if base in PRIVATE_OPCODES:
        name = f"PRIVATE_OP_{base}"
    else:
        name = op_names.get(std_base, f"op_{std_base}")
    return std_base, name, mods


def format_stmt(stmt: dict[str, Any], op_names: dict[int, str], syms: ModSymbols) -> str:
    std_base, name, mods = resolve_std_op(stmt["raw_op"], op_names)
    prefix = "|".join(mods) + "|" if mods else ""
    arg_strs: list[str] = []
    for i, a in enumerate(stmt["args"]):
        d = syms.decode_arg(a)
        s = d["sym"]
        # Annotate small immediate arg0 as sN or posN when opcode clearly uses them
        if d["tag"] == 0 and 0 <= d["index"] <= 63:
            if i == 0 and (name.startswith("str_") or name in ("set_result_string",)):
                s = f"s{d['index']}"
            elif (
                (i == 0 and (name.startswith("position_") or name in ("init_position", "copy_position", "agent_get_position", "agent_get_look_position", "prop_instance_get_position", "party_get_position", "entry_point_get_position", "mouse_get_position", "mission_cam_get_position", "mission_cam_set_position", "mission_cam_animate_to_position", "set_spawn_position")))
                or (i == 1 and name in ("copy_position", "agent_set_scripted_destination", "agent_set_position", "prop_instance_set_position", "prop_instance_animate_to_position", "get_distance_between_positions", "get_sq_distance_between_positions", "position_copy_origin", "position_copy_rotation", "position_transform_position_to_parent", "position_transform_position_to_local", "position_has_line_of_sight_to_position", "position_is_behind_position"))
                or (i == 2 and name in ("get_distance_between_positions", "get_sq_distance_between_positions", "position_transform_position_to_parent", "position_transform_position_to_local"))
            ):
                s = f"pos{d['index']}"
        arg_strs.append(s)
    args_joined = ", ".join(arg_strs)
    return f"({prefix}{name}{', ' + args_joined if args_joined else ''})"


def get_stmt_rw(
    stmt: dict[str, Any],
    op_names: dict[int, str],
    lhs_ops: set[int],
    global_lhs_ops: set[int],
    syms: ModSymbols,
) -> tuple[set[str], set[str]]:
    """Return (reads, writes) sets of symbolic variable keys like 'reg0', ':local1', '$foo', 's0', 'pos0'."""
    std_base, name, _ = resolve_std_op(stmt["raw_op"], op_names)
    reads: set[str] = set()
    writes: set[str] = set()
    decoded = [syms.decode_arg(a) for a in stmt["args"]]

    def var_key(d: dict[str, Any]) -> str | None:
        if d["tag"] in (1, 2, 17):
            return d["sym"]
        return None

    # Standard LHS write / read-write
    is_lhs = std_base in lhs_ops or name.startswith(("store_", "val_")) or "_get_" in name or name in ("assign", "try_for_range", "try_for_range_backwards", "try_for_parties", "try_for_agents", "try_for_prop_instances", "try_for_players")
    is_rw_lhs = std_base in global_lhs_ops or name.startswith("val_")

    for i, d in enumerate(decoded):
        vk = var_key(d)
        if vk is not None:
            if i == 0 and is_lhs:
                writes.add(vk)
                if is_rw_lhs:
                    reads.add(vk)
            else:
                reads.add(vk)

    # Implicit / explicit s0 & pos0 tracking
    if name == "call_script":
        # Scripts frequently clobber reg0/s0/pos0; don't mark as read, mark nothing forced
        pass
    if any(name.startswith(p) for p in STR_WRITE_PREFIXES) and decoded and decoded[0]["tag"] == 0 and 0 <= decoded[0]["index"] <= 63:
        writes.add(f"s{decoded[0]['index']}")
    if any(name.startswith(p) for p in STR_READ_PREFIXES):
        for d in decoded:
            if d["tag"] == 0 and 0 <= d["index"] <= 63:
                reads.add(f"s{d['index']}")
                break
    if any(name.startswith(p) for p in POS_WRITE_PREFIXES) and decoded and decoded[0]["tag"] == 0 and 0 <= decoded[0]["index"] <= 63:
        writes.add(f"pos{decoded[0]['index']}")
    if any(name.startswith(p) for p in POS_READ_PREFIXES):
        for d in decoded:
            if d["tag"] == 0 and 0 <= d["index"] <= 63:
                reads.add(f"pos{d['index']}")
    # Quick strings / strings may reference {reg0} / {s0} in display/str ops, but we track explicit register reads cleanly
    return reads, writes


def compute_depths(stmts: list[dict[str, Any]], op_names: dict[int, str]) -> list[int]:
    depths: list[int] = []
    d = 0
    for st in stmts:
        std_base, _, _ = resolve_std_op(st["raw_op"], op_names)
        if std_base == CLOSE_OP:
            d = max(0, d - 1)
            depths.append(d)
        elif std_base == ELSE_OP:
            depths.append(max(0, d - 1))
        elif std_base in OPEN_BLOCK_OPS:
            depths.append(d)
            d += 1
        else:
            depths.append(d)
    return depths


def analyze_hit(
    mod_label: str,
    fname: str,
    block_meta: dict[str, Any],
    hit_idx: int,
    op_names: dict[int, str],
    lhs_ops: set[int],
    global_lhs_ops: set[int],
    can_fail_ops: set[int],
    syms: ModSymbols,
) -> dict[str, Any]:
    stmts = block_meta["stmts"]
    hit_stmt = stmts[hit_idx]
    raw_op = hit_stmt["raw_op"]
    base = raw_op & BASE_MASK
    mods = []
    if raw_op & NEG_FLAG:
        mods.append("neg")
    if raw_op & THIS_OR_NEXT_FLAG:
        mods.append("this_or_next")

    decoded_args = [syms.decode_arg(a) for a in hit_stmt["args"]]
    depths = compute_depths(stmts, op_names)
    hit_depth = depths[hit_idx]

    # Build context slice [-10, +15]
    lo = max(0, hit_idx - 10)
    hi = min(len(stmts), hit_idx + 16)
    slice_lines: list[str] = []
    for i in range(lo, hi):
        marker = ">>>" if i == hit_idx else "   "
        indent = "  " * depths[i]
        text = format_stmt(stmts[i], op_names, syms)
        slice_lines.append(f"{marker} [{i:4d}] {indent}{text}")

    # Track variables written BEFORE hit_idx in this block
    written_before: set[str] = set()
    for i in range(0, hit_idx):
        _, w = get_stmt_rw(stmts[i], op_names, lhs_ops, global_lhs_ops, syms)
        written_before |= w

    # Candidate tracked vars from private op's args
    arg_vars: list[dict[str, Any]] = []
    tracked_arg_keys: set[str] = set()
    for pos_i, d in enumerate(decoded_args):
        if d["tag"] in (1, 2, 17):
            k = d["sym"]
            tracked_arg_keys.add(k)
            arg_vars.append({
                "arg_pos": pos_i,
                "sym": k,
                "kind": d["kind"],
                "written_before_hit": k in written_before,
            })

    # Scan AFTER hit_idx for dataflow reads before overwrite
    overwritten: set[str] = set()
    arg_reads_after: list[dict[str, Any]] = []
    implicit_reads_after: list[dict[str, Any]] = []
    implicit_keys = {"reg0", "s0", "pos0"}
    implicit_overwritten: set[str] = set()

    for j in range(hit_idx + 1, len(stmts)):
        # If we exit the enclosing try block completely, we still scan remaining block
        # because locals/regs/globals live across try_end in Warband.
        r_set, w_set = get_stmt_rw(stmts[j], op_names, lhs_ops, global_lhs_ops, syms)
        std_j, name_j, _ = resolve_std_op(stmts[j]["raw_op"], op_names)

        # Check explicit arg var reads before overwrite
        for k in sorted(tracked_arg_keys):
            if k not in overwritten and k in r_set:
                arg_reads_after.append({
                    "stmt_idx": j,
                    "offset": j - hit_idx,
                    "var": k,
                    "written_before_hit": k in written_before,
                    "consumer_op": name_j,
                    "consumer_line": format_stmt(stmts[j], op_names, syms),
                })

        # Check implicit reg0 / s0 / pos0 reads before overwrite
        for ik in sorted(implicit_keys - tracked_arg_keys):
            if ik not in implicit_overwritten and ik in r_set:
                implicit_reads_after.append({
                    "stmt_idx": j,
                    "offset": j - hit_idx,
                    "var": ik,
                    "written_before_hit": ik in written_before,
                    "consumer_op": name_j,
                    "consumer_line": format_stmt(stmts[j], op_names, syms),
                })

        overwritten |= w_set
        implicit_overwritten |= (w_set & implicit_keys)
        if std_j == 1:  # call_script can overwrite reg0/s0/pos0
            implicit_overwritten |= implicit_keys

    # Control-flow check
    prev_has_this_or_next = False
    if hit_idx > 0 and (stmts[hit_idx - 1]["raw_op"] & THIS_OR_NEXT_FLAG):
        prev_has_this_or_next = True

    in_condition_block = bool(block_meta["is_condition_block"])
    adjacent_to_cond = False
    for adj in (hit_idx - 1, hit_idx + 1):
        if 0 <= adj < len(stmts):
            adj_std, _, adj_mods = resolve_std_op(stmts[adj]["raw_op"], op_names)
            if adj_std in can_fail_ops or adj_mods:
                adjacent_to_cond = True

    prev_is_try_or_else = False
    if hit_idx > 0:
        prev_std, _, _ = resolve_std_op(stmts[hit_idx - 1]["raw_op"], op_names)
        if prev_std in (4, 5):
            prev_is_try_or_else = True

    in_try_condition_position = in_condition_block or bool(mods) or prev_has_this_or_next or (prev_is_try_or_else and adjacent_to_cond)

    # Risk assessment
    uninit_arg_consumed = [x for x in arg_reads_after if not x["written_before_hit"]]
    any_arg_consumed = len(arg_reads_after) > 0
    uninit_implicit_consumed = [x for x in implicit_reads_after if not x["written_before_hit"]]

    risk_reasons: list[str] = []
    if mods or prev_has_this_or_next:
        risk_reasons.append(f"has_control_modifier({mods}, prev_or={prev_has_this_or_next})")
    if in_condition_block:
        risk_reasons.append("inside_condition_block")
    if uninit_arg_consumed:
        risk_reasons.append(f"uninit_arg_read_after({sorted({x['var'] for x in uninit_arg_consumed})})")
    elif any_arg_consumed:
        risk_reasons.append(f"arg_read_after({sorted({x['var'] for x in arg_reads_after})})")
    if uninit_implicit_consumed:
        risk_reasons.append(f"uninit_implicit_read_after({sorted({x['var'] for x in uninit_implicit_consumed})})")

    # Deterministic severity classification
    if mods or prev_has_this_or_next or uninit_arg_consumed or (in_condition_block and base in (1102, 1497, 1498, 1499, 1500)):
        severity = "CRITICAL"
    elif in_condition_block or uninit_implicit_consumed or base == 2502:
        severity = "HIGH"
    elif any_arg_consumed or base == 617:
        severity = "MEDIUM"
    else:
        severity = "LOW"

    return {
        "mod": mod_label,
        "file": fname,
        "opcode": base,
        "raw_op": raw_op,
        "modifiers": mods,
        "argc": hit_stmt["argc"],
        "args": decoded_args,
        "container": block_meta["container"],
        "container_index": block_meta["container_index"],
        "subblock": block_meta["subblock"],
        "stmt_idx": hit_idx,
        "block_len": len(stmts),
        "nesting_depth": hit_depth,
        "is_condition_block": in_condition_block,
        "in_try_condition_position": in_try_condition_position,
        "arg_vars": arg_vars,
        "arg_reads_after": arg_reads_after[:10],
        "implicit_reads_after": implicit_reads_after[:10],
        "severity": severity,
        "risk_reasons": risk_reasons,
        "slice": slice_lines,
    }


def scan_mod(
    mod_label: str,
    mod_dir: Path,
    op_names: dict[int, str],
    lhs_ops: set[int],
    global_lhs_ops: set[int],
    can_fail_ops: set[int],
) -> list[dict[str, Any]]:
    syms = ModSymbols(mod_dir)
    hits: list[dict[str, Any]] = []
    for fname in BYTECODE_FILES:
        p = mod_dir / fname
        if not p.is_file():
            continue
        raw = p.read_bytes()
        blocks = META_PARSERS[fname](raw)
        for bmeta in blocks:
            for s_idx, stmt in enumerate(bmeta["stmts"]):
                base = stmt["raw_op"] & BASE_MASK
                if base in PRIVATE_OPCODES:
                    hits.append(
                        analyze_hit(
                            mod_label,
                            fname,
                            bmeta,
                            s_idx,
                            op_names,
                            lhs_ops,
                            global_lhs_ops,
                            can_fail_ops,
                            syms,
                        )
                    )
    return hits


OPCODE_NEIGHBORHOOD: dict[int, dict[str, str]] = {
    617: {
        "warband_slot_context": "紧邻 Warband 音频通道指令 `615 = store_last_sound_channel`、`616 = stop_sound_channel`（600-699 音频/音乐段末尾）",
        "inferred_role": "大概率为专有音频通道/战场音效控制指令（如设置通道音量/循环/3D 衰减或停止指定声道），集中在 `mission_templates.txt` 战场触发器中。",
        "remediation_base": "若数据流审计显示 0 处未初始化寄存器被后续消费且不在条件块中，可在 `build_dual_mods.py` 中直接安全剥离（视觉/音频级无断流降级）；若存在条件或音频状态依赖，可在 WSE2 下评估映射至 WSE2 扩展音频指令或以 `stop_sound_channel` / 无副作用占位替换。",
    },
    1032: {
        "warband_slot_context": "紧邻 `1030 = rest_for_hours`、`1031 = rest_for_hours_interactive`（1000-1099 大地图休整/事件段）",
        "inferred_role": "未在 HSNW 或 DLC 任何字节码文件中命中（0 次），属于引擎保留但 Mod 未调用的私有指令。",
        "remediation_base": "无需处理，保留在 `PRIVATE_OPCODES` 防御性清单中即可。",
    },
    1102: {
        "warband_slot_context": "位于 `1100 = spawn_around_party` 与 `1103 = set_spawn_radius` 之间（1100-1107 部队刷出与消息提示段）",
        "inferred_role": "大地图部队生成/位置锚定或窗口提示相关私有指令，命中于 `menus.txt` 与 `scripts.txt`。",
        "remediation_base": "结合下方切片核查是否写入 `reg0` 或修改生成点参数：若后续指令读取 `reg0`（新刷出部队 ID）或参数寄存器，裸删会导致部队引用失效，需在 `build_dual_mods.py` 中注入标准 `spawn_around_party` / `(assign, <dst>, 0)` 微补丁（shim）；若纯属辅助提示/开关则可安全剥离。",
    },
    1497: {
        "warband_slot_context": "位于 `1493 = set_item_probability_in_merchandise` 与 `1501 = troop_set_name` 之间（1497-1500 连续 4 指令组）",
        "inferred_role": "与 `1498`/`1499`/`1500` 组成 4 指令私有引擎功能簇（常见于商店/物品/兵种/成就或自定义 UI 状态接口），横跨 `scripts.txt` 与 `conversation.txt`。",
        "remediation_base": "若该指令族存在写回寄存器/局部变量供后续条件分支消费（CRITICAL），严禁裸删，必须在 `build_dual_mods.py` 中替换为安全的默认值赋值 shim（如 `(assign, <dst>, 0)`）或映射至 WSE2 对应扩展；若无数据流消费且不在条件块中，可降级剥离。",
    },
    1498: {
        "warband_slot_context": "位于 `1497..1500` 连续私有指令组第 2 位（`1493` 商品概率与 `1501` 兵种操作之间）",
        "inferred_role": "与 `1497`/`1499`/`1500` 协同工作的专有引擎子系统指令（见下方真实上下文切片与前后相邻指令）。",
        "remediation_base": "与 `1497`/`1499`/`1500` 作为整体统一处置：优先根据数据流审计结果决定采用寄存器安全置零 shim、WSE2 映射或安全剥离。",
    },
    1499: {
        "warband_slot_context": "位于 `1497..1500` 连续私有指令组第 3 位（`1493` 商品概率与 `1501` 兵种操作之间）",
        "inferred_role": "与 `1497`/`1498`/`1500` 协同工作的专有引擎子系统指令（见下方真实上下文切片与前后相邻指令）。",
        "remediation_base": "与 `1497`/`1498`/`1500` 作为整体统一处置：若写入目标寄存器被后续消费，注入 `(assign, <dst>, <safe_default>)` 微补丁；否则可剥离。",
    },
    1500: {
        "warband_slot_context": "位于 `1497..1500` 连续私有指令组末位（紧邻 `1501 = troop_set_name`）",
        "inferred_role": "1497-1500 私有指令组中分布最广（覆盖 `scripts.txt`、`conversation.txt`、`presentations.txt`），疑似查询/触发专有引擎状态或界面/兵种扩展属性。",
        "remediation_base": "重点核查 `presentations.txt` 与 `conversation.txt` 切片：若参与条件判断或写回 `reg0`/参数，必须在 `build_dual_mods.py` 中注入标准 Warband 字节码 shim（显式赋安全默认值），不可直接删除。",
    },
    2502: {
        "warband_slot_context": "超出标准 Warband 1.174 指令上限（~2400），属于《汉匈决战》C++ 引擎在 `2500+` 段新增的专有指令",
        "inferred_role": "跨 5 个文件（`mission_templates.txt`、`menus.txt`、`simple_triggers.txt`、`presentations.txt`、`scripts.txt`）高频出现，且已实锤位于野战 AI `bf_fieldai_assign_team_control` 末尾（紧随 `team_set_slot(..., 101, 1)` 之后，单参数 `immediate`），疑似引擎级阵型/AI 接管开关、Steam 成就或底层状态同步通知。",
        "remediation_base": "若全部命中均为单 immediate 入参且不写回寄存器/不在条件块中，在标准战团引擎下无对应 C++ 回调时可剥离（但对应专有引擎特性将降级失效）；若某处处于关键控制流或需在 WSE2 恢复特性，应在 `build_dual_mods.py` 中按容器白名单区分：非关键点安全剥离，关键战场/AI 点补充日志或标准 `team_give_order` 降级 shim。",
    },
}


def build_opcode_profiles(all_hits: list[dict[str, Any]]) -> dict[str, Any]:
    profiles: dict[str, Any] = {}
    for op in sorted(PRIVATE_OPCODES):
        op_hits = [h for h in all_hits if h["opcode"] == op]
        hsnw_hits = [h for h in op_hits if h["mod"] == "HSNW"]
        dlc_hits = [h for h in op_hits if h["mod"] == "DLC"]
        argc_dist = Counter(h["argc"] for h in op_hits)
        max_argc = max(argc_dist.keys()) if argc_dist else 0
        pos_sigs: list[dict[str, int]] = []
        for p_i in range(max_argc):
            c = Counter(h["args"][p_i]["kind"] for h in op_hits if p_i < len(h["args"]))
            pos_sigs.append(dict(c))
        sev_hsnw = Counter(h["severity"] for h in hsnw_hits)
        sev_dlc = Counter(h["severity"] for h in dlc_hits)
        files_hsnw = Counter(h["file"] for h in hsnw_hits)
        files_dlc = Counter(h["file"] for h in dlc_hits)
        containers_hsnw = Counter(f"{h['file']}::{h['container']}" for h in hsnw_hits)
        containers_dlc = Counter(f"{h['file']}::{h['container']}" for h in dlc_hits)
        hsnw_only_containers = sorted(set(containers_hsnw.keys()) - set(containers_dlc.keys()))
        dlc_only_containers = sorted(set(containers_dlc.keys()) - set(containers_hsnw.keys()))
        arg_patterns = Counter(
            "(" + ", ".join(f"{a['kind']}:{a['sym']}" for a in h["args"]) + ")"
            for h in op_hits
        ).most_common(8)
        cond_count = sum(1 for h in op_hits if h["is_condition_block"])
        uninit_arg_count = sum(
            1 for h in op_hits if any(not r["written_before_hit"] for r in h["arg_reads_after"])
        )
        arg_read_count = sum(1 for h in op_hits if h["arg_reads_after"])
        implicit_read_count = sum(1 for h in op_hits if h["implicit_reads_after"])
        profiles[str(op)] = {
            "opcode": op,
            "hsnw_count": len(hsnw_hits),
            "dlc_count": len(dlc_hits),
            "argc_distribution": {str(k): v for k, v in sorted(argc_dist.items())},
            "arg_type_signature": pos_sigs,
            "top_arg_patterns": [{"pattern": p, "count": c} for p, c in arg_patterns],
            "files_hsnw": dict(files_hsnw),
            "files_dlc": dict(files_dlc),
            "hsnw_only_containers": hsnw_only_containers,
            "dlc_only_containers": dlc_only_containers,
            "severity_hsnw": dict(sev_hsnw),
            "severity_dlc": dict(sev_dlc),
            "in_condition_block_count": cond_count,
            "uninit_arg_consumed_count": uninit_arg_count,
            "any_arg_consumed_count": arg_read_count,
            "implicit_reg0_s0_pos0_read_count": implicit_read_count,
        }
    return profiles


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines: list[str] = []
    lines.append("# 《汉匈决战》私有 Opcode 全量上下文切片与数据流副作用审计报告")
    lines.append("")
    lines.append("## 1. 审计总览与 HSNW vs DLC 统计矩阵")
    lines.append(f"- **HSNW 命中总数**: `{s['hsnw_total']}`（预期 `85`，匹配=`{s['hsnw_total'] == 85}`）")
    lines.append(f"- **DLC 命中总数**: `{s['dlc_total']}`（预期 `84`，匹配=`{s['dlc_total'] == 84}`）")
    lines.append(f"- **标准战团 Opcode 字典加载数**: `{s['opcodes_loaded']}`（已自动应用 `OPCODE_REMAP = {{6:12, 7:11, 11:6, 12:7}}` 还原真实控制流指令）")
    lines.append(f"- **风险等级分布 (HSNW)**: `{s['severity_hsnw']}`")
    lines.append(f"- **风险等级分布 (DLC)**: `{s['severity_dlc']}`")
    lines.append("")
    lines.append("| Opcode | HSNW | DLC | Argc 分布 | 参数类型签名 | 条件块命中 | 未初始化参数被读 | 隐式 reg0/s0/pos0 被读 | HSNW 风险分布 | DLC 风险分布 |")
    lines.append("| :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- | :--- |")
    for op_str, prof in report["opcode_profiles"].items():
        sig = ", ".join(f"arg{i}:{list(d.keys())}" for i, d in enumerate(prof["arg_type_signature"])) or "(0 args)"
        lines.append(
            f"| `{op_str}` | {prof['hsnw_count']} | {prof['dlc_count']} | `{prof['argc_distribution']}` | `{sig}` | "
            f"{prof['in_condition_block_count']} | {prof['uninit_arg_consumed_count']} | "
            f"{prof['implicit_reg0_s0_pos0_read_count']} | `{prof['severity_hsnw']}` | `{prof['severity_dlc']}` |"
        )
    lines.append("")
    lines.append("## 2. 逐个私有 Opcode 深度剖析、上下文实锤与处置建议")
    for op in sorted(PRIVATE_OPCODES):
        prof = report["opcode_profiles"][str(op)]
        note = OPCODE_NEIGHBORHOOD.get(op, {})
        lines.append("")
        lines.append(f"### 2.{op} `PRIVATE_OP_{op}` (HSNW={prof['hsnw_count']}, DLC={prof['dlc_count']})")
        lines.append(f"- **Warband 编号邻域定位**: {note.get('warband_slot_context', 'N/A')}")
        lines.append(f"- **文件分布**: HSNW=`{prof['files_hsnw']}`, DLC=`{prof['files_dlc']}`")
        lines.append(f"- **HSNW vs DLC 容器差异**: 仅 HSNW=`{prof['hsnw_only_containers'][:5]}`, 仅 DLC=`{prof['dlc_only_containers'][:5]}`")
        lines.append(f"- **参数签名**: argc=`{prof['argc_distribution']}`, types=`{prof['arg_type_signature']}`")
        if prof["top_arg_patterns"]:
            top_pats = "; ".join(f"`{x['pattern']}`×{x['count']}" for x in prof["top_arg_patterns"][:5])
            lines.append(f"- **高频实参模式**: {top_pats}")
        lines.append(
            f"- **数据流/控制流统计**: 条件块内=`{prof['in_condition_block_count']}`, "
            f"未初始化参数后续被读=`{prof['uninit_arg_consumed_count']}`, "
            f"任意参数后续被读=`{prof['any_arg_consumed_count']}`, "
            f"隐式 `reg0/s0/pos0` 后续被读=`{prof['implicit_reg0_s0_pos0_read_count']}`"
        )
        lines.append(f"- **推断 C++ 引擎含义**: {note.get('inferred_role', '')}")
        # Dynamic remediation synthesis
        crit_n = prof["severity_hsnw"].get("CRITICAL", 0) + prof["severity_dlc"].get("CRITICAL", 0)
        high_n = prof["severity_hsnw"].get("HIGH", 0) + prof["severity_dlc"].get("HIGH", 0)
        if prof["hsnw_count"] == 0 and prof["dlc_count"] == 0:
            verdict = "【无需处置】0 命中。"
        elif crit_n > 0:
            verdict = f"【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 {crit_n} 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。"
        elif high_n > 0:
            verdict = f"【谨慎降级 / 建议按场景评估 Shim】检出 {high_n} 处 HIGH（涉及条件块、隐式 reg0/s0/pos0 读取或关键 AI 状态）。"
        else:
            verdict = "【可安全剥离（有损降级）】无 CRITICAL/HIGH 阻断项，裸删不破坏控制流与显式寄存器数据流。"
        lines.append(f"- **自动化处置判定**: {verdict} {note.get('remediation_base', '')}")

        # Show up to 3 representative slices (preferring CRITICAL/HIGH and distinct files)
        op_hits = [h for h in report["hits"] if h["opcode"] == op and h["mod"] == "HSNW"]
        if not op_hits:
            continue
        seen_files: set[str] = set()
        samples: list[dict[str, Any]] = []
        for h in sorted(op_hits, key=lambda x: ({"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}[x["severity"]], x["file"], x["stmt_idx"])):
            if h["file"] not in seen_files:
                samples.append(h)
                seen_files.add(h["file"])
            if len(samples) >= 3:
                break
        if len(samples) < 3:
            for h in sorted(op_hits, key=lambda x: ({"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}[x["severity"]], x["file"], x["stmt_idx"])):
                if h not in samples:
                    samples.append(h)
                if len(samples) >= 3:
                    break
        for idx_s, h in enumerate(samples, start=1):
            lines.append(
                f"\n**典型切片 #{idx_s}** (`{h['mod']}` / `{h['file']}` / `{h['container']}` / `{h['subblock']}` / stmt `{h['stmt_idx']}/{h['block_len']}` / **{h['severity']}**):"
            )
            if h["risk_reasons"]:
                lines.append(f"- 风险证据: `{', '.join(h['risk_reasons'])}`")
            if h["arg_reads_after"]:
                consumers = "; ".join(f"+{r['offset']}:{r['var']}->{r['consumer_op']}" for r in h["arg_reads_after"][:4])
                lines.append(f"- 后续参数读取: `{consumers}`")
            if h["implicit_reads_after"]:
                imp = "; ".join(f"+{r['offset']}:{r['var']}->{r['consumer_op']}" for r in h["implicit_reads_after"][:4])
                lines.append(f"- 后续隐式读取: `{imp}`")
            lines.append("```text")
            lines.extend(h["slice"])
            lines.append("```")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    op_names, lhs_ops, global_lhs_ops, can_fail_ops = load_warband_opcodes()
    hsnw_hits = scan_mod("HSNW", SRC_HSNW, op_names, lhs_ops, global_lhs_ops, can_fail_ops)
    dlc_hits = scan_mod("DLC", SRC_DLC, op_names, lhs_ops, global_lhs_ops, can_fail_ops)

    all_hits = hsnw_hits + dlc_hits
    profiles = build_opcode_profiles(all_hits)

    summary = {
        "hsnw_total": len(hsnw_hits),
        "dlc_total": len(dlc_hits),
        "total_hits": len(all_hits),
        "expected_hsnw": 85,
        "expected_dlc": 84,
        "count_matches_expected": (len(hsnw_hits) == 85 and len(dlc_hits) == 84),
        "severity_hsnw": dict(Counter(h["severity"] for h in hsnw_hits)),
        "severity_dlc": dict(Counter(h["severity"] for h in dlc_hits)),
        "opcodes_loaded": len(op_names),
    }

    report = {
        "summary": summary,
        "opcode_profiles": profiles,
        "hits": all_hits,
    }

    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_markdown(report), encoding="utf-8")

    print(f"Audit complete: HSNW={summary['hsnw_total']}, DLC={summary['dlc_total']}, opcodes_loaded={summary['opcodes_loaded']}")
    print(f"  HSNW severity: {summary['severity_hsnw']}")
    print(f"  DLC  severity: {summary['severity_dlc']}")
    print(f"  JSON: {OUT_JSON}")
    print(f"  MD:   {OUT_MD}")

    if not summary["count_matches_expected"]:
        print(f"ERROR: Count mismatch! HSNW={summary['hsnw_total']} (expected 85), DLC={summary['dlc_total']} (expected 84)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
