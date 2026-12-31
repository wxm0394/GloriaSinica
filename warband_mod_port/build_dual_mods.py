#!/usr/bin/env python3
"""Route 2 Dual-Mod Builder for Gloria Sinica: Han Xiongnu Wars
(HSNW v2.725 + DLC Online Mod v1048 -> Standard Mount & Blade: Warband).

Builds two clean, standalone Warband Mod directories under:
  <target-modules-dir>/<hsnw-name>/   (default: GloriaSinica_HSNW)
  <target-modules-dir>/<dlc-name>/    (default: GloriaSinica_DLC)

Features:
  - Zero modification / zero pollution to the host Warband root directory
  - Strictly read-only on all source workspace game assets
  - Explicit allowlist for stock CommonRes BRFs (never relies on polluted host CommonRes)
  - Same-filesystem hard links (os.link) for heavy assets; if source and target
    are on different filesystems (EXDEV), copies once into HSNW and hard-links
    from HSNW into DLC so both Mods still share 100% of common heavy assets
  - Automatic patching of module.ini, music.txt, sounds.txt
  - Automatic CSV transcoding (GB18030 / Big5 / CP1251 -> UTF-8) + BOM removal + U+FFFD guard
  - Case-sensitivity fixes for Linux native mb_warband_linux
  - Self-contained switch_shader_profile.py inside each built Mod (wse2 / linux_1hx / linux_full)
  - --dry-run full validation & build_plan_preview.json output with 0 external writes
  - --verify-only full static verification on built Mod directories

Usage:
  python3 warband_mod_port/build_dual_mods.py --dry-run
  python3 warband_mod_port/build_dual_mods.py --warband-dir /path/to/Warband --force
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# =============================================================================
# Opcode Deobfuscation & Private-Instruction Stripping Module
# =============================================================================
# Warband bytecode .txt files use a token stream where each statement is:
#   raw_op argc arg1 arg2 ... arg_argc
# Statement blocks are: num_ops  statement1  statement2  ...  statementN
#
# Opcodes are 32-bit integers with high modifier bits:
#   mod_bits = raw_op & ~0x0fffffff
#   base     = raw_op &  0x0fffffff
#   this_or_next flag = 0x40000000
#
# Deobfuscation remap (Han-Xiongnu bytecode swaps):
#   6 <-> 12, 7 <-> 11
#   new_base = {6:12, 7:11, 11:6, 12:7}.get(base, base)
#   new_raw_op = mod_bits | new_base
#
# Private opcodes to strip (C++ engine internals, not valid in scripts):
#   {617, 1032, 1102, 1497, 1498, 1499, 1500, 2502}
# Strip safety: only strip if mod_bits == 0 AND previous statement
# does NOT have this_or_next flag (prev_raw_op & 0x40000000 == 0).
# =============================================================================

# Opcode remap for deobfuscation
OPCODE_REMAP = {6: 12, 7: 11, 11: 6, 12: 7}

# Private opcodes to strip
PRIVATE_OPCODES = {617, 1032, 1102, 1497, 1498, 1499, 1500, 2502}

# Modifier bit mask
MOD_MASK = ~0x0fffffff
BASE_MASK = 0x0fffffff
THIS_OR_NEXT_FLAG = 0x40000000

TAG_TROOP = 5 << 56
TAG_SCENE = 10 << 56
TAG_LOCAL = 17 << 56
VALUE_MASK_56 = (1 << 56) - 1
SLOT_HX_VIRTUAL_LEVEL = 790
WATER_GUARD_TARGET_SCRIPTS = ("dive_soldier", "dive_player", "agent_underwater_check")

# The 10 bytecode files that contain statement blocks
BYTECODE_FILES = {
    "scripts.txt",
    "mission_templates.txt",
    "triggers.txt",
    "simple_triggers.txt",
    "menus.txt",
    "conversation.txt",
    "presentations.txt",
    "item_kinds1.txt",
    "scene_props.txt",
    "tableau_materials.txt",
}

# Tokenizer: returns list of (start, end, token_bytes) for each non-whitespace token
_TOKEN_RE = re.compile(rb"\S+")

def _tokenize(raw: bytes):
    """Return list of (start, end, token_bytes) for each token in raw bytes."""
    return [(m.start(), m.end(), m.group()) for m in _TOKEN_RE.finditer(raw)]

def _parse_int(tok: bytes) -> int:
    """Parse token as int (handles negative, hex not expected)."""
    return int(tok)

def _parse_block(toks, start_idx):
    """
    Parse a statement block starting at toks[start_idx].
    Returns (list_of_statements, next_index).
    Each statement is a dict: {'raw_op': int, 'argc': int, 'args': list[int], 'tok_idx': int}
    where tok_idx is the index in toks of the raw_op token.
    """
    if start_idx >= len(toks):
        return [], start_idx
    num_ops = _parse_int(toks[start_idx][2])
    statements = []
    idx = start_idx + 1
    for _ in range(num_ops):
        if idx >= len(toks):
            break
        raw_op = _parse_int(toks[idx][2])
        argc = _parse_int(toks[idx + 1][2]) if idx + 1 < len(toks) else 0
        args = []
        for a in range(argc):
            if idx + 2 + a < len(toks):
                args.append(_parse_int(toks[idx + 2 + a][2]))
        statements.append({
            'raw_op': raw_op,
            'argc': argc,
            'args': args,
            'tok_idx': idx,
        })
        idx += 2 + argc
    return statements, idx

def extract_custom_troop_range(troops_txt_path: Path) -> tuple[int, int]:
    """Extract contiguous [start, end) 0-based troop indices for non-hero trp_hx_custom_toop*."""
    if not troops_txt_path.is_file():
        raise FileNotFoundError(f"Missing troops.txt: {troops_txt_path}")
    lines = troops_txt_path.read_bytes().decode("latin-1", errors="replace").splitlines()
    idx = 0
    first_idx: int | None = None
    last_idx: int | None = None
    for ln in lines:
        if ln.startswith("trp_"):
            parts = ln.split()
            tid = parts[0]
            if tid == "trp_hx_custom_toop1":
                first_idx = idx
            elif tid == "trp_hx_custom_toop_traning_end":
                last_idx = idx
            idx += 1
    if first_idx is None or last_idx is None or last_idx < first_idx:
        raise AssertionError(
            f"Failed to resolve trp_hx_custom_toop1..trp_hx_custom_toop_traning_end in {troops_txt_path}"
        )
    return first_idx, last_idx + 1


def _build_op1500_levelup_shim(
    troop_arg: int,
    target_lv_arg: int,
    cur_lv: int,
    loop_i: int,
    xp_step: int,
    already_muted: bool,
    custom_troop_range: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Build standard Warband 1.174 shim for PRIVATE_OP_1500:
    1) For non-hero trp_hx_custom_toop* troops, persist target level into SLOT_HX_VIRTUAL_LEVEL.
    2) For hero troops, level up via native add_xp_to_troop (1062) upward loop.
    """
    stmts: list[dict[str, Any]] = []
    if custom_troop_range is not None:
        c_lo, c_hi = custom_troop_range
        stmts.extend([
            {'raw_op': 4, 'argc': 0, 'args': [], 'tok_idx': -1},
            {'raw_op': 33, 'argc': 3, 'args': [troop_arg, TAG_TROOP | c_lo, TAG_TROOP | c_hi], 'tok_idx': -1},
            {'raw_op': 500, 'argc': 3, 'args': [troop_arg, SLOT_HX_VIRTUAL_LEVEL, target_lv_arg], 'tok_idx': -1},
            {'raw_op': 3, 'argc': 0, 'args': [], 'tok_idx': -1},
        ])
    stmts.extend([
        {'raw_op': 4, 'argc': 0, 'args': [], 'tok_idx': -1},
        {'raw_op': 1507, 'argc': 1, 'args': [troop_arg], 'tok_idx': -1},
        {'raw_op': 2171, 'argc': 2, 'args': [cur_lv, troop_arg], 'tok_idx': -1},
        {'raw_op': 32, 'argc': 2, 'args': [target_lv_arg, cur_lv], 'tok_idx': -1},
    ])
    if not already_muted:
        stmts.append({'raw_op': 1107, 'argc': 1, 'args': [0], 'tok_idx': -1})
    stmts.extend([
        {'raw_op': 6, 'argc': 3, 'args': [loop_i, 0, 250], 'tok_idx': -1},
        {'raw_op': 2171, 'argc': 2, 'args': [cur_lv, troop_arg], 'tok_idx': -1},
        {'raw_op': 32, 'argc': 2, 'args': [target_lv_arg, cur_lv], 'tok_idx': -1},
        {'raw_op': 2122, 'argc': 3, 'args': [xp_step, cur_lv, cur_lv], 'tok_idx': -1},
        {'raw_op': 2107, 'argc': 2, 'args': [xp_step, 25], 'tok_idx': -1},
        {'raw_op': 2111, 'argc': 2, 'args': [xp_step, 250], 'tok_idx': -1},
        {'raw_op': 1062, 'argc': 2, 'args': [xp_step, troop_arg], 'tok_idx': -1},
        {'raw_op': 3, 'argc': 0, 'args': [], 'tok_idx': -1},
    ])
    if not already_muted:
        stmts.append({'raw_op': 1107, 'argc': 1, 'args': [1], 'tok_idx': -1})
    stmts.append({'raw_op': 3, 'argc': 0, 'args': [], 'tok_idx': -1})
    return stmts


def _build_virtual_level_read_hook(
    dst_arg: int,
    troop_arg: int,
    tmp_vlv: int,
    custom_troop_range: tuple[int, int],
) -> list[dict[str, Any]]:
    """After store_character_level(dst, trp), override dst with SLOT_HX_VIRTUAL_LEVEL if trp is a custom troop with slot > 0."""
    c_lo, c_hi = custom_troop_range
    return [
        {'raw_op': 4, 'argc': 0, 'args': [], 'tok_idx': -1},
        {'raw_op': 33, 'argc': 3, 'args': [troop_arg, TAG_TROOP | c_lo, TAG_TROOP | c_hi], 'tok_idx': -1},
        {'raw_op': 520, 'argc': 3, 'args': [tmp_vlv, troop_arg, SLOT_HX_VIRTUAL_LEVEL], 'tok_idx': -1},
        {'raw_op': 32, 'argc': 2, 'args': [tmp_vlv, 0], 'tok_idx': -1},
        {'raw_op': 2133, 'argc': 2, 'args': [dst_arg, tmp_vlv], 'tok_idx': -1},
        {'raw_op': 3, 'argc': 0, 'args': [], 'tok_idx': -1},
    ]


def _transform_statements(
    statements,
    mode,
    custom_troop_range: tuple[int, int] | None = None,
):
    """
    Transform statements according to mode.
    Returns (new_statements, stats_dict).
    stats_dict contains remap_counts, strip_counts, shimmed_1500, and virtual_level_hooks.
    Each statement dict has 'raw_op', 'argc', 'args', 'tok_idx' (index into toks).
    """
    remap_counts = Counter()
    strip_counts = Counter()
    shimmed_1500 = 0
    virtual_level_hooks = 0
    new_statements = []
    prev_raw_op = None
    next_local = max(0, _max_local_index(statements) + 1)
    tmp_vlv_local: int | None = None
    last_show_messages = None

    for stmt in statements:
        raw_op = stmt['raw_op']
        base = raw_op & BASE_MASK
        mod_bits = raw_op & MOD_MASK

        # Deobfuscation
        if base in OPCODE_REMAP:
            new_base = OPCODE_REMAP[base]
            new_raw_op = mod_bits | new_base
            remap_counts[f"{base}->{new_base}"] += 1
        else:
            new_raw_op = raw_op

        # PRIVATE_OP_1500 (troop_set_level) -> virtual level slot + standard Warband 1.174 hero level-up shim
        if mode != "raw" and base == 1500 and len(stmt['args']) == 2:
            if mod_bits != 0:
                raise RuntimeError(
                    f"Cannot shim private opcode 1500: has modifier bits {mod_bits:#x}"
                )
            if prev_raw_op is not None and (prev_raw_op & THIS_OR_NEXT_FLAG):
                raise RuntimeError(
                    "Cannot shim private opcode 1500: previous statement has this_or_next flag"
                )
            cur_lv = TAG_LOCAL | next_local
            loop_i = TAG_LOCAL | (next_local + 1)
            xp_step = TAG_LOCAL | (next_local + 2)
            next_local += 3
            shim = _build_op1500_levelup_shim(
                troop_arg=stmt['args'][0],
                target_lv_arg=stmt['args'][1],
                cur_lv=cur_lv,
                loop_i=loop_i,
                xp_step=xp_step,
                already_muted=(last_show_messages == 0),
                custom_troop_range=custom_troop_range,
            )
            new_statements.extend(shim)
            prev_raw_op = shim[-1]['raw_op']
            shimmed_1500 += 1
            continue

        # Private opcode stripping (only in standard mode)
        should_strip = False
        if mode == "standard" and base in PRIVATE_OPCODES:
            # Safety checks
            if mod_bits != 0:
                raise RuntimeError(
                    f"Cannot strip private opcode {base}: has modifier bits {mod_bits:#x}"
                )
            if prev_raw_op is not None and (prev_raw_op & THIS_OR_NEXT_FLAG):
                raise RuntimeError(
                    f"Cannot strip private opcode {base}: previous statement has this_or_next flag"
                )
            should_strip = True
            strip_counts[base] += 1

        if not should_strip:
            # Hook store_character_level (2171) on non-player troop args to read SLOT_HX_VIRTUAL_LEVEL
            if (
                mode != "raw"
                and custom_troop_range is not None
                and base == 2171
                and mod_bits == 0
                and len(stmt['args']) == 2
                and stmt['args'][1] not in (0, TAG_TROOP)
                and (prev_raw_op is None or (prev_raw_op & THIS_OR_NEXT_FLAG) == 0)
            ):
                dst_arg, trp_arg = stmt['args'][0], stmt['args'][1]
                if tmp_vlv_local is None:
                    tmp_vlv_local = TAG_LOCAL | next_local
                    next_local += 1
                if dst_arg == trp_arg:
                    # Preserve troop_arg in a scratch local if destination aliases troop operand
                    saved_trp = TAG_LOCAL | next_local
                    next_local += 1
                    new_statements.append({'raw_op': 2133, 'argc': 2, 'args': [saved_trp, trp_arg], 'tok_idx': -1})
                    trp_for_hook = saved_trp
                else:
                    trp_for_hook = trp_arg
                new_statements.append({
                    'raw_op': new_raw_op,
                    'argc': stmt['argc'],
                    'args': stmt['args'],
                    'tok_idx': stmt['tok_idx'],
                })
                hook = _build_virtual_level_read_hook(dst_arg, trp_for_hook, tmp_vlv_local, custom_troop_range)
                new_statements.extend(hook)
                prev_raw_op = hook[-1]['raw_op']
                virtual_level_hooks += 1
                continue

            new_statements.append({
                'raw_op': new_raw_op,
                'argc': stmt['argc'],
                'args': stmt['args'],
                'tok_idx': stmt['tok_idx'],
            })
            prev_raw_op = new_raw_op
            if (new_raw_op & BASE_MASK) == 1107 and len(stmt['args']) >= 1:
                last_show_messages = stmt['args'][0]
        # If stripped, prev_raw_op stays the same (the previous kept statement)

    return new_statements, {
        'remap': dict(remap_counts),
        'strip': dict(strip_counts),
        'shimmed_1500': shimmed_1500,
        'virtual_level_hooks': virtual_level_hooks,
    }

# =============================================================================
# File-specific parsers
# Each parser returns (blocks, start_indices)
# where blocks is a list of statement-block lists, and start_indices is a list
# of the token index (into the full token stream) where each block's num_ops
# token begins. This lets transform_bytecode_file apply in-place byte edits.
# =============================================================================

def _parse_scripts(raw: bytes):
    """Parse scripts.txt: header + count + (name -1 block)*"""
    toks = _tokenize(raw)
    # Header: "scriptsfile version 1" (3 tokens) + count (1 token) = 4 tokens
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # script name (1 token) + -1 (1 token)
        if idx + 1 >= len(toks):
            break
        idx += 2  # skip name and -1
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"scripts.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_mission_templates(raw: bytes):
    """Parse mission_templates.txt"""
    toks = _tokenize(raw)
    # Header: "missionsfile version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # Template header: mst_name name2 flags type (4 tokens)
        if idx + 3 >= len(toks):
            break
        idx += 4
        # Description (1 token, can be empty string but still a token)
        if idx >= len(toks):
            break
        idx += 1
        # num_spawn_records (1 token)
        if idx >= len(toks):
            break
        num_spawn = _parse_int(toks[idx][2])
        idx += 1
        # Spawn records: each is 6 tokens + num_override_items tokens.
        for _ in range(num_spawn):
            if idx + 5 >= len(toks):
                raise ValueError(f"Unexpected EOF in spawn record for {toks[idx][2]}")
            num_override_items = _parse_int(toks[idx + 5][2])
            idx += 6 + num_override_items
        
        # Now idx points at num_triggers (small int)
        if idx >= len(toks):
            raise ValueError(f"Unexpected EOF before num_triggers for {toks[idx-1][2]}")
        num_triggers = _parse_int(toks[idx][2])
        idx += 1
        for _ in range(num_triggers):
            # 3 interval tokens (check_interval, delay, rearm)
            if idx + 2 >= len(toks):
                break
            idx += 3
            # Trigger: condition block + consequence block
            if idx >= len(toks):
                break
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"mission_templates.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_triggers(raw: bytes):
    """Parse triggers.txt"""
    toks = _tokenize(raw)
    # Header: "triggersfile version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # 3 intervals (check_interval, delay, rearm) = 3 tokens
        if idx + 2 >= len(toks):
            raise ValueError(f"Unexpected EOF in triggers.txt before intervals")
        idx += 3
        # Condition block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
        # Consequence block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"triggers.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_simple_triggers(raw: bytes):
    """Parse simple_triggers.txt"""
    toks = _tokenize(raw)
    # Header: "simple_triggers_file version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # 1 interval
        if idx >= len(toks):
            raise ValueError(f"Unexpected EOF in simple_triggers.txt before interval")
        idx += 1
        # Consequence block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"simple_triggers.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_menus(raw: bytes):
    """Parse menus.txt"""
    toks = _tokenize(raw)
    # Header: "menusfile version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # Menu header: mno_id name flags type (4 tokens)
        if idx + 3 >= len(toks):
            break
        idx += 4
        # Condition block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
        # num_choices
        if idx >= len(toks):
            break
        num_choices = _parse_int(toks[idx][2])
        idx += 1
        for _ in range(num_choices):
            # mno_id (1 token)
            if idx >= len(toks):
                break
            idx += 1
            # Condition block
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
            # Text (1 token)
            if idx >= len(toks):
                break
            idx += 1
            # Consequence block
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
            # Door name (1 token, always present)
            if idx >= len(toks):
                break
            idx += 1
    if idx != len(toks):
        raise ValueError(
            f"menus.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_conversation(raw: bytes):
    """Parse conversation.txt"""
    toks = _tokenize(raw)
    # Header: "dialogsfile version 2" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # Dialog header: speaker_id listener_id state (3 tokens)
        if idx + 2 >= len(toks):
            break
        idx += 3
        # Condition block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
        # Text (1 token)
        if idx >= len(toks):
            break
        idx += 1
        # End state (1 token)
        if idx >= len(toks):
            break
        idx += 1
        # Consequence block
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
        # Voiceover (1 token)
        if idx >= len(toks):
            break
        idx += 1
    if idx != len(toks):
        raise ValueError(
            f"conversation.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_presentations(raw: bytes):
    """Parse presentations.txt"""
    toks = _tokenize(raw)
    # Header: "presentationsfile version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # Presentation header: prsnt_id name flags num_triggers (4 tokens)
        if idx + 3 >= len(toks):
            break
        num_triggers = _parse_int(toks[idx + 3][2])
        idx += 4
        for _ in range(num_triggers):
            # Trigger: interval (1 token) + statement block
            if idx >= len(toks):
                break
            idx += 1  # skip interval
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"presentations.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_item_kinds(raw: bytes):
    """Parse item_kinds1.txt using deterministic line-aware token stream parsing.
    Structure per item:
      - Item definition line (variable tokens, starts with itm_, may contain non-integer tokens)
      - some_flag (1 token, integer)
      - if some_flag > 0: some_flag tokens (number of tokens is some_flag)
      - num_triggers (1 token)
      - num_triggers blocks (each is interval + block)
    """
    toks = _tokenize(raw)
    # Header: "itemsfile version 3" (3 tokens) + count (1 token)
    if len(toks) < 4:
        raise ValueError("item_kinds1.txt: Unexpected EOF in header")
    idx = 3  # After "itemsfile version 3"
    total_items = _parse_int(toks[idx][2])
    idx += 1

    blocks = []
    starts = []

    for item_idx in range(total_items):
        # Find item line (starts with itm_)
        while idx < len(toks) and not toks[idx][2].lstrip().startswith(b"itm_"):
            idx += 1
        if idx >= len(toks):
            raise ValueError(f"item_kinds1.txt: Unexpected EOF before item definition (item {item_idx})")
        
        # Item definition line: skip ALL tokens on the same line (may contain non-integer tokens like INVALID_ITEM)
        item_line_start = toks[idx][0]
        # Find the end of this line (next \n after the item line start)
        newline_pos = raw.find(b"\n", item_line_start)
        if newline_pos == -1:
            newline_pos = len(raw)
        # Skip all tokens whose start is before the newline
        while idx < len(toks) and toks[idx][0] < newline_pos:
            idx += 1
        
        # some_flag (1 token, integer)
        if idx >= len(toks):
            raise ValueError(f"item_kinds1.txt: Unexpected EOF before some_flag (item {item_idx})")
        some_flag = _parse_int(toks[idx][2])
        idx += 1
        
        # If some_flag > 0, skip the some_flag values line
        if some_flag > 0:
            if idx + some_flag - 1 >= len(toks):
                raise ValueError(f"item_kinds1.txt: Unexpected EOF in some_flag values (item {item_idx})")
            idx += some_flag
        
        # num_triggers (1 token)
        if idx >= len(toks):
            raise ValueError(f"item_kinds1.txt: Unexpected EOF before num_triggers (item {item_idx})")
        num_triggers = _parse_int(toks[idx][2])
        idx += 1
        
        for trigger_idx in range(num_triggers):
            # interval (1 token)
            if idx >= len(toks):
                raise ValueError(f"item_kinds1.txt: Unexpected EOF before trigger interval (item {item_idx}, trigger {trigger_idx})")
            idx += 1
            # block
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
    
    if idx != len(toks):
        raise ValueError(
            f"item_kinds1.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_scene_props(raw: bytes):
    """Parse scene_props.txt"""
    toks = _tokenize(raw)
    # Header: "scene_propsfile version 1" (3) + count (1) = 4
    idx = 4
    blocks = []
    starts = []
    while idx < len(toks):
        # Sprite header: spr_id name flags min_scale max_scale num_triggers (6 tokens)
        if idx + 5 >= len(toks):
            break
        num_triggers = _parse_int(toks[idx + 5][2])
        idx += 6
        for _ in range(num_triggers):
            # Trigger: interval (1 token) + statement block
            if idx >= len(toks):
                break
            idx += 1  # skip interval
            block_start = idx
            stmts, idx = _parse_block(toks, idx)
            blocks.append(stmts)
            starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"scene_props.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

def _parse_tableau(raw: bytes):
    """Parse tableau_materials.txt"""
    toks = _tokenize(raw)
    # Header: count (1 token) on line 1
    idx = 1
    blocks = []
    starts = []
    while idx < len(toks):
        # Tableau: skip 9 tokens (name, width, height, flags, etc.) + statement block
        if idx + 8 >= len(toks):
            break
        idx += 9
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        blocks.append(stmts)
        starts.append(block_start)
    if idx != len(toks):
        raise ValueError(
            f"tableau_materials.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return blocks, starts

# Parser registry
PARSERS = {
    "scripts.txt": _parse_scripts,
    "mission_templates.txt": _parse_mission_templates,
    "triggers.txt": _parse_triggers,
    "simple_triggers.txt": _parse_simple_triggers,
    "menus.txt": _parse_menus,
    "conversation.txt": _parse_conversation,
    "presentations.txt": _parse_presentations,
    "item_kinds1.txt": _parse_item_kinds,
    "scene_props.txt": _parse_scene_props,
    "tableau_materials.txt": _parse_tableau,
}

def transform_bytecode_file(
    raw: bytes,
    filename: str,
    mode: str,
    custom_troop_range: tuple[int, int] | None = None,
):
    """
    Transform a single bytecode file.
    Returns (new_raw_bytes, stats_dict).
    stats_dict contains per-file remap/strip/shimmed_1500/virtual_level_hooks counts.
    """
    if mode == "raw":
        return raw, {'remap': {}, 'strip': {}, 'shimmed_1500': 0, 'virtual_level_hooks': 0}
    
    parser = PARSERS.get(filename)
    if not parser:
        return raw, {'remap': {}, 'strip': {}, 'shimmed_1500': 0, 'virtual_level_hooks': 0}
    
    # Parse all statement blocks and their start token indices
    blocks, starts = parser(raw)
    
    # Tokenize the full file for byte-offset resolution
    toks = _tokenize(raw)
    
    all_stats = {'remap': Counter(), 'strip': Counter(), 'shimmed_1500': 0, 'virtual_level_hooks': 0}
    
    # Build a list of (byte_start, byte_end, new_block_text) edits
    edits = []
    for block, start_idx in zip(blocks, starts):
        new_block, stats = _transform_statements(block, mode, custom_troop_range=custom_troop_range)
        all_stats['remap'].update(stats['remap'])
        all_stats['strip'].update(stats['strip'])
        all_stats['shimmed_1500'] += stats.get('shimmed_1500', 0)
        all_stats['virtual_level_hooks'] += stats.get('virtual_level_hooks', 0)
        
        # Resolve the byte range of this block
        # start_idx is the token index of the num_ops token
        if start_idx >= len(toks):
            continue
        block_start_byte = toks[start_idx][0]
        # Find the end of the block
        num_ops = _parse_int(toks[start_idx][2])
        idx = start_idx + 1
        for _ in range(num_ops):
            if idx >= len(toks):
                break
            argc = _parse_int(toks[idx + 1][2]) if idx + 1 < len(toks) else 0
            idx += 2 + argc
        block_end_byte = toks[idx - 1][1] if idx > start_idx + 1 else toks[start_idx][1]
        
        # Build new block text
        new_block_parts = [str(len(new_block)).encode('latin1')]
        for stmt in new_block:
            new_block_parts.append(str(stmt['raw_op']).encode('latin1'))
            new_block_parts.append(str(stmt['argc']).encode('latin1'))
            for arg in stmt['args']:
                new_block_parts.append(str(arg).encode('latin1'))
        new_block_text = b" ".join(new_block_parts)
        
        edits.append((block_start_byte, block_end_byte, new_block_text))
    
    # Single-pass join: sort edits by byte_start, then walk through raw
    # copying non-edited regions and inserting edited regions.
    edits.sort(key=lambda e: e[0])
    parts = []
    pos = 0
    for block_start_byte, block_end_byte, new_block_text in edits:
        if block_start_byte > pos:
            parts.append(raw[pos:block_start_byte])
        parts.append(new_block_text)
        pos = block_end_byte
    if pos < len(raw):
        parts.append(raw[pos:])
    
    new_raw = b"".join(parts)
    
    return new_raw, {
        'remap': dict(all_stats['remap']),
        'strip': dict(all_stats['strip']),
        'shimmed_1500': all_stats['shimmed_1500'],
        'virtual_level_hooks': all_stats['virtual_level_hooks'],
    }

def verify_bytecode_file(raw: bytes, filename: str, mode: str):
    """
    Verify a bytecode file after transformation.
    Returns (passed: bool, details: dict).
    """
    parser = PARSERS.get(filename)
    if not parser:
        raise ValueError(f"Unsupported bytecode file: {filename}")
    
    blocks, _ = parser(raw)
    
    # Check private opcode residue
    private_residue = Counter()
    for block in blocks:
        for stmt in block:
            base = stmt['raw_op'] & BASE_MASK
            if base in PRIVATE_OPCODES:
                private_residue[base] += 1
    
    # Check opcode argument counts: count VIOLATIONS (deobfuscation failures)
    arg_violations = {
        'op6_args_lt_3': 0,
        'op7_args_lt_3': 0,
        'op11_args_ne_1': 0,
        'op12_args_not_1_or_3': 0,
    }
    for block in blocks:
        for stmt in block:
            base = stmt['raw_op'] & BASE_MASK
            argc = stmt['argc']
            if base == 6 and argc < 3:
                arg_violations['op6_args_lt_3'] += 1
            elif base == 7 and argc < 3:
                arg_violations['op7_args_lt_3'] += 1
            elif base == 11 and argc != 1:
                arg_violations['op11_args_ne_1'] += 1
            elif base == 12 and argc not in (1, 3):
                arg_violations['op12_args_not_1_or_3'] += 1
    
    passed = True
    if mode in ("standard", "deobf_only"):
        if sum(arg_violations.values()) > 0:
            passed = False
    if mode == "standard":
        if sum(private_residue.values()) > 0:
            passed = False
    
    return passed, {
        'private_residue': dict(private_residue),
        'arg_violations': arg_violations,
    }


def parse_scripts_named_blocks(raw: bytes) -> tuple[list[dict[str, Any]], int]:
    """Parse scripts.txt returning [{'index': int, 'name': str, 'stmts': list[dict], 'block_tok_start': int}, ...]."""
    toks = _tokenize(raw)
    if len(toks) < 4:
        raise ValueError("scripts.txt: Unexpected EOF in header")
    idx = 4
    out: list[dict[str, Any]] = []
    s_idx = 0
    while idx < len(toks):
        if idx + 1 >= len(toks):
            break
        name = toks[idx][2].decode("latin-1", errors="replace")
        idx += 2
        block_start = idx
        stmts, idx = _parse_block(toks, idx)
        out.append({
            "index": s_idx,
            "name": name,
            "stmts": stmts,
            "block_tok_start": block_start,
        })
        s_idx += 1
    if idx != len(toks):
        raise ValueError(
            f"scripts.txt parse did not consume all tokens "
            f"(idx={idx}, len={len(toks)}, tail={toks[idx][2]!r})"
        )
    return out, len(toks)


def extract_water_scene_ranges(scenes_txt_path: Path, threshold: float = -50.0) -> tuple[list[int], list[tuple[int, int]]]:
    """Extract 0-based water scene indices with water_level > threshold and merge into [lo, hi) intervals."""
    if not scenes_txt_path.is_file():
        raise FileNotFoundError(f"Missing scenes.txt: {scenes_txt_path}")
    lines = scenes_txt_path.read_bytes().decode("latin-1", errors="replace").splitlines()
    water_indices: list[int] = []
    scn_idx = 0
    for ln in lines:
        parts = ln.strip().split()
        if len(parts) >= 10 and parts[0].startswith("scn_"):
            scn_name = parts[0]
            water_level = float(parts[9])
            if water_level > threshold:
                if scn_name.endswith("_center"):
                    raise AssertionError(
                        f"Town center scene unexpectedly has water_level > {threshold}: {scn_name} (idx={scn_idx}, wl={water_level})"
                    )
                water_indices.append(scn_idx)
            scn_idx += 1
    if not water_indices:
        raise AssertionError(f"No water scenes found with water_level > {threshold} in {scenes_txt_path}")

    ranges: list[tuple[int, int]] = []
    start = prev = water_indices[0]
    for cur in water_indices[1:]:
        if cur == prev + 1:
            prev = cur
        else:
            ranges.append((start, prev + 1))
            start = prev = cur
    ranges.append((start, prev + 1))
    return water_indices, ranges


def _max_local_index(stmts: list[dict[str, Any]]) -> int:
    max_loc = -1
    for st in stmts:
        for a in st.get("args", ()):
            if isinstance(a, int) and a >= 0 and (a >> 56) == 17:
                lnum = a & VALUE_MASK_56
                if lnum > max_loc:
                    max_loc = lnum
    return max_loc


def build_water_guard_stmts(ranges: list[tuple[int, int]], local_var_raw: int) -> list[dict[str, Any]]:
    """Build store_current_scene + merged water-scene range condition statements."""
    if not ranges:
        raise ValueError("ranges must be non-empty for build_water_guard_stmts")
    stmts: list[dict[str, Any]] = [
        {"raw_op": 2211, "argc": 1, "args": [local_var_raw], "tok_idx": -1}
    ]
    last_i = len(ranges) - 1
    for idx_r, (lo, hi) in enumerate(ranges):
        flag = 0 if idx_r == last_i else THIS_OR_NEXT_FLAG
        if hi - lo == 1:
            stmts.append({
                "raw_op": flag | 31,
                "argc": 2,
                "args": [local_var_raw, TAG_SCENE | lo],
                "tok_idx": -1,
            })
        elif hi - lo > 1:
            stmts.append({
                "raw_op": flag | 33,
                "argc": 3,
                "args": [local_var_raw, TAG_SCENE | lo, TAG_SCENE | hi],
                "tok_idx": -1,
            })
        else:
            raise ValueError(f"Invalid scene range ({lo}, {hi})")
    return stmts


def _validate_block_nesting(stmts: list[dict[str, Any]], label: str, allow_unclosed_tail: bool = False) -> None:
    """Assert statement block nesting depth never goes negative (and ends at 0 unless allow_unclosed_tail)."""
    open_ops = {4, 6, 7, 11, 12, 16, 17}
    depth = 0
    for idx_s, st in enumerate(stmts):
        base = st["raw_op"] & BASE_MASK
        if base == 3:
            depth -= 1
            if depth < 0:
                raise ValueError(f"{label}: negative nesting depth at stmt[{idx_s}] (try_end)")
        elif base == 5:
            if depth <= 0:
                raise ValueError(f"{label}: else_try outside open block at stmt[{idx_s}]")
        elif base in open_ops:
            depth += 1
    if not allow_unclosed_tail and depth != 0:
        raise ValueError(f"{label}: unbalanced block nesting depth at end: {depth}")


def _find_matching_try_end(stmts: list[dict[str, Any]], open_idx: int) -> int:
    """Given stmt index of a block opener (e.g. try_begin=4), return index of its matching try_end=3."""
    open_ops = {4, 6, 7, 11, 12, 16, 17}
    depth = 0
    for i in range(open_idx, len(stmts)):
        base = stmts[i]["raw_op"] & BASE_MASK
        if base in open_ops:
            depth += 1
        elif base == 3:
            depth -= 1
            if depth == 0:
                return i
    raise ValueError(f"No matching try_end found for block opener at index {open_idx}")


def _insert_stmts(stmts: list[dict[str, Any]], pos: int, ins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return stmts[:pos] + ins + stmts[pos:]


def _inject_script_water_guard(
    script_name: str,
    stmts: list[dict[str, Any]],
    ranges: list[tuple[int, int]],
) -> tuple[list[dict[str, Any]], int]:
    """Inject scene water-level guard into dive_player, dive_soldier, or agent_underwater_check."""
    is_uw_check = script_name == "agent_underwater_check"
    _validate_block_nesting(stmts, f"{script_name} (before)", allow_unclosed_tail=is_uw_check)
    next_local = max(0, _max_local_index(stmts) + 1)
    guard = build_water_guard_stmts(ranges, TAG_LOCAL | next_local)

    if script_name == "dive_player":
        if not stmts or (stmts[0]["raw_op"] & BASE_MASK) != 4:
            raise ValueError("dive_player: expected try_begin (4) at stmt[0]")
        end_idx = _find_matching_try_end(stmts, 0)
        if end_idx >= len(stmts) or end_idx < 10:
            raise ValueError(f"dive_player: unexpected player-drowning try_end at {end_idx}")
        out = _insert_stmts(stmts, 1, guard)

    elif script_name == "dive_soldier":
        # Locate drowning check / damage block and spike-trap block without skipping spike traps.
        # In dive_soldier, spike trap block starts at try_begin whose subtree contains scene_prop_get_num_instances (1810).
        spike_try_idx = None
        for i, st in enumerate(stmts):
            if (st["raw_op"] & BASE_MASK) == 4:
                end_i = _find_matching_try_end(stmts, i)
                if any((stmts[k]["raw_op"] & BASE_MASK) == 1810 for k in range(i, end_i + 1)):
                    spike_try_idx = i
                    break
        if spike_try_idx is None:
            raise ValueError("dive_soldier: spike-trap try_begin block (with op 1810) not found")

        pos_z_idx = next((i for i, st in enumerate(stmts) if (st["raw_op"] & BASE_MASK) == 728), None)
        if pos_z_idx is None:
            raise ValueError("dive_soldier: position_get_z (728) not found")

        # Check if an enclosing try_begin wraps pos_z_idx and closes before spike_try_idx
        enclosing_try = None
        for i in range(pos_z_idx, -1, -1):
            if (stmts[i]["raw_op"] & BASE_MASK) == 4:
                end_i = _find_matching_try_end(stmts, i)
                if end_i > pos_z_idx:
                    enclosing_try = (i, end_i)
                    break

        if enclosing_try is not None and enclosing_try[1] < spike_try_idx:
            out = _insert_stmts(stmts, enclosing_try[0] + 1, guard)
        else:
            # Wrap drowning check/damage starting right before position_get_z (728) up to just before spike_try_idx
            try_open = {"raw_op": 4, "argc": 0, "args": [], "tok_idx": -1}
            try_close = {"raw_op": 3, "argc": 0, "args": [], "tok_idx": -1}
            out = _insert_stmts(stmts, spike_try_idx, [try_close])
            out = _insert_stmts(out, pos_z_idx, [try_open] + guard)

    elif script_name == "agent_underwater_check":
        # Insert after leading store_script_param (23) / store_script_param_1 (21) / store_script_param_2 (22)
        ins_pos = 0
        while ins_pos < len(stmts) and (stmts[ins_pos]["raw_op"] & BASE_MASK) in (21, 22, 23):
            ins_pos += 1
        out = _insert_stmts(stmts, ins_pos, guard)

    else:
        raise ValueError(f"Unsupported water-guard script target: {script_name}")

    _validate_block_nesting(out, f"{script_name} (after)", allow_unclosed_tail=is_uw_check)
    return out, len(guard)


def apply_water_scene_whitelist_to_scripts_bytes(
    scripts_raw: bytes,
    scenes_txt_path: Path,
    mode: str,
    threshold: float = -50.0,
) -> tuple[bytes, dict[str, Any]]:
    """Inject dynamic water-scene guard into dive_soldier, dive_player, and agent_underwater_check."""
    water_indices, ranges = extract_water_scene_ranges(scenes_txt_path, threshold=threshold)
    if mode == "raw":
        return scripts_raw, {
            "enabled": False,
            "threshold": threshold,
            "water_scene_count": len(water_indices),
            "water_ranges": [[lo, hi] for lo, hi in ranges],
            "patched_scripts": {},
        }

    named_blocks, total_toks = parse_scripts_named_blocks(scripts_raw)
    toks = _tokenize(scripts_raw)
    edits: list[tuple[int, int, bytes]] = []
    patched_summary: dict[str, int] = {}

    for sb in named_blocks:
        sname = sb["name"]
        if sname not in WATER_GUARD_TARGET_SCRIPTS:
            continue
        new_stmts, added_cnt = _inject_script_water_guard(sname, sb["stmts"], ranges)
        start_idx = sb["block_tok_start"]
        block_start_byte = toks[start_idx][0]
        num_ops = _parse_int(toks[start_idx][2])
        t_idx = start_idx + 1
        for _ in range(num_ops):
            if t_idx >= len(toks):
                break
            argc = _parse_int(toks[t_idx + 1][2]) if t_idx + 1 < len(toks) else 0
            t_idx += 2 + argc
        block_end_byte = toks[t_idx - 1][1] if t_idx > start_idx + 1 else toks[start_idx][1]

        parts_b: list[bytes] = [str(len(new_stmts)).encode("latin1")]
        for st in new_stmts:
            parts_b.append(str(st["raw_op"]).encode("latin1"))
            parts_b.append(str(st["argc"]).encode("latin1"))
            for a in st["args"]:
                parts_b.append(str(a).encode("latin1"))
        edits.append((block_start_byte, block_end_byte, b" ".join(parts_b)))
        patched_summary[sname] = added_cnt

    if set(patched_summary.keys()) != set(WATER_GUARD_TARGET_SCRIPTS):
        raise RuntimeError(
            f"Missing target scripts for water guard: expected {WATER_GUARD_TARGET_SCRIPTS}, got {list(patched_summary.keys())}"
        )

    edits.sort(key=lambda e: e[0])
    out_parts: list[bytes] = []
    pos = 0
    for b_start, b_end, b_text in edits:
        if b_start > pos:
            out_parts.append(scripts_raw[pos:b_start])
        out_parts.append(b_text)
        pos = b_end
    if pos < len(scripts_raw):
        out_parts.append(scripts_raw[pos:])
    new_raw = b"".join(out_parts)

    # Re-parse full transformed scripts.txt to verify complete token consumption & bytecode invariants
    _ = parse_scripts_named_blocks(new_raw)
    ok_v, v_det = verify_bytecode_file(new_raw, "scripts.txt", mode)
    if not ok_v:
        raise RuntimeError(f"Water-guard patched scripts.txt failed verification: {v_det}")

    return new_raw, {
        "enabled": True,
        "threshold": threshold,
        "water_scene_count": len(water_indices),
        "water_ranges": [[lo, hi] for lo, hi in ranges],
        "patched_scripts": patched_summary,
    }


def apply_custom_troop_slot_copy_to_scripts_bytes(
    scripts_raw: bytes,
    mode: str,
) -> tuple[bytes, int]:
    """In script `custom_troop_order_button`, when copying custom troop template slots to its
    `trp_hx_custom_toop_traning*` archive (slot 534 copy), also propagate SLOT_HX_VIRTUAL_LEVEL
    so archived training-tier custom troops retain their real virtual level & wage.
    """
    if mode == "raw":
        return scripts_raw, 0
    named_blocks, _ = parse_scripts_named_blocks(scripts_raw)
    toks = _tokenize(scripts_raw)
    edits: list[tuple[int, int, bytes]] = []
    copied_sites = 0

    for sb in named_blocks:
        if sb["name"] != "custom_troop_order_button":
            continue
        stmts = sb["stmts"]
        _validate_block_nesting(stmts, "custom_troop_order_button (before)")
        next_local = max(0, _max_local_index(stmts) + 1)
        tmp_lv = TAG_LOCAL | next_local
        new_stmts: list[dict[str, Any]] = []
        i = 0
        while i < len(stmts):
            st = stmts[i]
            new_stmts.append(st)
            if (
                i + 1 < len(stmts)
                and (st["raw_op"] & BASE_MASK) == 520
                and len(st["args"]) == 3
                and st["args"][2] == 534
            ):
                nxt = stmts[i + 1]
                if (
                    (nxt["raw_op"] & BASE_MASK) == 500
                    and len(nxt["args"]) == 3
                    and nxt["args"][1] == 534
                    and nxt["args"][2] == st["args"][0]
                ):
                    new_stmts.append(nxt)
                    src_trp = st["args"][1]
                    dst_trp = nxt["args"][0]
                    new_stmts.extend([
                        {"raw_op": 520, "argc": 3, "args": [tmp_lv, src_trp, SLOT_HX_VIRTUAL_LEVEL], "tok_idx": -1},
                        {"raw_op": 500, "argc": 3, "args": [dst_trp, SLOT_HX_VIRTUAL_LEVEL, tmp_lv], "tok_idx": -1},
                    ])
                    copied_sites += 1
                    i += 2
                    continue
            i += 1
        if copied_sites == 0:
            raise RuntimeError("custom_troop_order_button: slot-534 template copy pattern not found")
        _validate_block_nesting(new_stmts, "custom_troop_order_button (after)")

        start_idx = sb["block_tok_start"]
        block_start_byte = toks[start_idx][0]
        num_ops = _parse_int(toks[start_idx][2])
        t_idx = start_idx + 1
        for _ in range(num_ops):
            if t_idx >= len(toks):
                break
            argc = _parse_int(toks[t_idx + 1][2]) if t_idx + 1 < len(toks) else 0
            t_idx += 2 + argc
        block_end_byte = toks[t_idx - 1][1] if t_idx > start_idx + 1 else toks[start_idx][1]

        parts_b: list[bytes] = [str(len(new_stmts)).encode("latin1")]
        for st in new_stmts:
            parts_b.append(str(st["raw_op"]).encode("latin1"))
            parts_b.append(str(st["argc"]).encode("latin1"))
            for a in st["args"]:
                parts_b.append(str(a).encode("latin1"))
        edits.append((block_start_byte, block_end_byte, b" ".join(parts_b)))

    if not edits:
        return scripts_raw, 0
    edits.sort(key=lambda e: e[0])
    out_parts: list[bytes] = []
    pos = 0
    for b_start, b_end, b_text in edits:
        if b_start > pos:
            out_parts.append(scripts_raw[pos:b_start])
        out_parts.append(b_text)
        pos = b_end
    if pos < len(scripts_raw):
        out_parts.append(scripts_raw[pos:])
    new_raw = b"".join(out_parts)
    _ = parse_scripts_named_blocks(new_raw)
    ok_v, v_det = verify_bytecode_file(new_raw, "scripts.txt", mode)
    if not ok_v:
        raise RuntimeError(f"Custom-troop slot-copy patched scripts.txt failed verification: {v_det}")
    return new_raw, copied_sites

WORKSPACE = Path(__file__).resolve().parent.parent
PORT_DIR = Path(__file__).resolve().parent
SRC_COMMONRES = WORKSPACE / "CommonRes"
SRC_DATA = WORKSPACE / "Data"
SRC_TEXTURES = WORKSPACE / "Textures"
SRC_SOUNDS = WORKSPACE / "Sounds"
SRC_MUSIC = WORKSPACE / "music"
SRC_HSNW = WORKSPACE / "Modules" / "GloriaSinica Han Xiongnu Wars"
SRC_DLC = WORKSPACE / "Modules" / "DLC Online Mod"
COMPAT_REPORT_PATH = PORT_DIR / "compat_scan_report.json"
DEFAULT_WARBAND_DIR = Path(
    os.environ.get("WARBAND_DIR") or (WORKSPACE.parent / "Mount Blade Warband" / "game")
)
DEFAULT_DRY_RUN_JSON = PORT_DIR / "build_plan_preview.json"
DEFAULT_BUILD_REPORT = PORT_DIR / "build_dual_mods_report.json"

MTF_MODULE_TRACK = 0x10000000  # 268435456

# Explicit allowlist of unmodified stock Warband CommonRes BRF stems (lowercase)
# that remain via `load_resource` (never `load_mod_resource`).
# Note: `core_shaders` is ALWAYS kept as `load_resource = core_shaders`, and
# `core_shaders.brf` / `core_materials.brf` are NEVER patched.
STOCK_COMMONRES_STEMS_LOWER = {
    "core_shaders",
    "shaders",
    "test",
    "beards",
    "user_interface_c",
    "uimeshes",
    "ui_server_filter",
    "map_icon_meshes",
    "map_icons_c",
    "particle_meshes",
    "skeletons",
    "object_bodies",
    "goods_meshes",
    "food",
    "raw_materials",
    "dungeon",
    "scene_encounter_spot",
    "castle_c",
    "workshops",
    "barrier_primitives",
    "custom_banner",
    "simple_primitives",
    "helpers",
    "grooming_horse",
    "anim_b",
    # Stock ani_* except modified ani_attacks & ani_crouch_down
    "ani_walk",
    "ani_run",
    "ani_turn",
    "ani_stand",
    "ani_jump",
    "ani_fall",
    "ani_death",
    "ani_hit",
    "ani_horse",
    "ani_lancer",
    "ani_onehanded",
    "ani_twohanded",
    "ani_polearm",
    "ani_archery",
    "ani_crossbow",
    "ani_firearm",
    "ani_shield",
    "ani_equip",
    "ani_strike",
    "ani_defend",
    "ani_combat",
    "ani_cheer",
    "ani_gesture",
    "ani_poses",
    "ani_wedding",
    # Stock uni_* except uni_lord_stand (skipped as unloaded)
    "uni_lord_arms",
    "uni_lord_body",
    "uni_lord_legs",
    "uni_lord_head",
    "uni_lord_feet",
    "uni_lord_hands",
    "uni_lord_horses",
    "uni_common",
    "uni_lady",
    "uni_factions",
    "uni_items",
    "uni_weapons",
    "uni_shields",
    "uni_armors",
    "uni_helmets",
    "uni_boots",
    "uni_gloves",
    "uni_horses",
}

# 15 known modified CommonRes/*.brf files (all are bundled into <Mod>/Resource/
# and loaded via `load_mod_resource`)
MODIFIED_15_BRFS = {
    "core_materials.brf",
    "core_pictures.brf",
    "core_textures.brf",
    "core_ui_meshes.brf",
    "materials.brf",
    "textures.brf",
    "meshes_face_gen.brf",
    "ani_attacks.brf",
    "ani_crouch_down.brf",
    "arena.brf",
    "ccoop_extra_ui_meshes.brf",
    "dart.brf",
    "gauntlets_new.brf",
    "instruments.brf",
    "map_icons_b.brf",
}

# Unloaded or redundant BRF files to exclude cleanly
SKIP_BRFS_LOWER = {
    "ani_stand_guardsman.brf",
    "pilot_scenes3.brf",
    "rock.brf",
    "uni_lord_stand.brf",
    "reference.brf",
}

SKIP_SOUNDS_LOWER = {
    "readme.txt",
    "d_dog4 .ogg",
    "bow handle 3_3.ogg",
    "bow handle 3_4.ogg",
    "bow handle 3_5.ogg",
    "fire_loop18.ogg",
    "fire_small_crackle_slick_op.ogg",
    "fire_torch_loop3_new.ogg",
    # Unreferenced legacy DLC audio files
    "cart_moving.mp3",
    "effect_12.mp3",
    "effect_14.mp3",
    "fangun_h.mp3",
    "fangun_l.wav",
}

SKIP_MUSIC_LOWER = {
    "readme.txt",
    "wyseabattle.mp3",
    "wyfight_all.mp3",
    "tavern_other_01.mp3",
}

DUPLICATE_INI_STEMS_LOWER = {
    "gao_armors_central_asia",
    "gao_weapons_central_asia",
    "1yf_shields",
}

# Known case-mismatch rename map in CommonRes -> <Mod>/Resource
BRF_RENAME_MAP_LOWER = {
    "pilot_testtree.brf": "pilot_testtree.brf",
}

# Known missing tracks in source music/ (kept as index placeholders in music.txt)
KNOWN_MISSING_MUSIC = {
    "cant_find_this.ogg",
    "hx_aux_1_night.mp3",
    "wedding.mp3",
    "ZhangNaiSong_JiRang.mp3",
}

# Known missing sounds referenced in source sounds.txt but absent from the
# source Sounds/ dir (pre-existing in the original game; faithfully copied).
# The build cannot create sounds that do not exist in the source, so the
# static self-check must tolerate them just like KNOWN_MISSING_MUSIC.
KNOWN_MISSING_SOUNDS = {
    "quest_concluded.ogg",
    "s_swordClash2.ogg",
    "s_swordClash3.ogg",
    "footstep_horse_5.ogg",
    "footstep_horse_2.ogg",
    "footstep_horse_3.ogg",
    "footstep_horse_4.ogg",
    "body_fall_very_big_1.ogg",
    "en_g_1.ogg",
    "hahaha_g.ogg",
    "qingqiuzudui01.ogg",
    "qingqiuzudui02.ogg",
    "jianshoudm_woman05.ogg",
    "tuijinxd_woman03.ogg",
}

# Static non-GLSL fallback technique map for `linux_1hx` (patches ONLY the technique field
# inside 1hx_shader.brf while preserving the 4 shader names so materials resolve cleanly).
# Under `linux_full`, 1hx_shader.brf is kept unmodified and driven by Mod-local GLSL shaders
# in <Mod>/GLShaders/techniques.xml + <Mod>/GLShadersOptimized/{vs,fs}_*.glsl!
HX_TECHNIQUE_FALLBACK_MAP = {
    "banner_shader_narrow": "diffuse",
    "banner_shader": "diffuse",
    "half_banner_shader": "diffuse",
    "waterfall_shader": "watermap_high",
}

HX_CUSTOM_GLSL_TECHNIQUES = (
    "waterfall_shader",
    "banner_shader",
    "banner_shader_narrow",
    "half_banner_shader",
)
HX_GLSL_VARIANTS = ("", "_SHDW", "_ALPHATEST", "_ALPHATESTSHDW")


def _build_hx_glsl_vs(tech: str, with_shadow: bool) -> str:
    """Generate native Linux OpenGL GLSL vertex shader faithfully porting Han Xiongnu Wars'
    mb_2a.fxo DX9 vertex displacement / UV scroll math onto stock Warband vs_diffuse(_SHDW).glsl.
    """
    if tech == "waterfall_shader":
        pos_block = "  vec3 vPos = inPosition;"
        tex_expr = "vec2(inTexCoord.x, (inTexCoord.y - (0.15 * time_var)))"
    elif tech == "half_banner_shader":
        pos_block = (
            "  vec3 vPos = inPosition;\n"
            "  float wave_hx = abs((sin((vPos.x + (1.014 * time_var))) + cos(((vPos.z * 0.2) + (1.413 * time_var)))));\n"
            "  vPos.y = (vPos.y + ((0.5 * wave_hx) * vPos.z));\n"
            "  vPos.z = (vPos.z + (((0.06666667 * vPos.z) * vPos.z) * (wave_hx * wave_hx)));"
        )
        tex_expr = "inTexCoord"
    elif tech == "banner_shader":
        pos_block = (
            "  vec3 vPos = inPosition;\n"
            "  float xy_hx = (vPos.x + vPos.y);\n"
            "  float wave_hx = (cos((xy_hx + (2.413 * time_var))) + sin((xy_hx + (2.014 * time_var))));\n"
            "  float new_x_hx = (vPos.x - ((0.1 * vPos.x) * (wave_hx * wave_hx)));\n"
            "  float new_y_hx = (vPos.y - (new_x_hx * ((0.5 * wave_hx) + 0.4)));\n"
            "  float new_z_hx = (vPos.z + ((0.5 * vPos.x) * wave_hx));\n"
            "  vPos = vec3(new_x_hx, new_y_hx, new_z_hx);"
        )
        tex_expr = "inTexCoord"
    elif tech == "banner_shader_narrow":
        pos_block = (
            "  vec3 vPos = inPosition;\n"
            "  float xy_hx = (vPos.x + vPos.y);\n"
            "  float wave_hx = (cos((xy_hx + (2.413 * time_var))) + sin((xy_hx + (2.014 * time_var))));\n"
            "  float sway_hx = ((0.33333334 * sin(time_var)) + 0.4);\n"
            "  float tmp_x_hx = (vPos.x - ((0.1 * vPos.x) * (wave_hx * wave_hx)));\n"
            "  float new_x_hx = (tmp_x_hx - ((0.5 * tmp_x_hx) * sway_hx));\n"
            "  float new_y_hx = (vPos.y + (tmp_x_hx * sway_hx));\n"
            "  float new_z_hx = (vPos.z + ((0.5 * vPos.x) * wave_hx));\n"
            "  vPos = vec3(new_x_hx, new_y_hx, new_z_hx);"
        )
        tex_expr = "inTexCoord"
    else:
        raise ValueError(f"Unsupported custom GLSL technique: {tech}")

    sun_mat_decl = "uniform mat4 matSunViewProj;\n" if with_shadow else ""
    world_pos_calc = (
        "  vec4 tmpvar_4;\n  tmpvar_4 = (matWorld * tmpvar_1);\n"
        if with_shadow
        else "  vec4 tmpvar_4;\n"
    )
    vworldpos_assign = "  vWorldPos_7 = tmpvar_4;" if with_shadow else "  vWorldPos_7 = (matWorld * tmpvar_1);"
    shadow_out = "  ShadowTexCoord = (matSunViewProj * tmpvar_4);" if with_shadow else "  ShadowTexCoord = tmpvar_4;"

    return (
        "uniform vec4 vLightDiffuse[4];\n"
        "uniform vec4 vMaterialColor;\n"
        "uniform vec4 vSunDir;\n"
        "uniform vec4 vSunColor;\n"
        "uniform vec4 vAmbientColor;\n"
        "uniform vec4 vSkyLightDir;\n"
        "uniform vec4 vSkyLightColor;\n"
        "uniform float fFogDensity;\n"
        "uniform int iLightPointCount;\n"
        "uniform int iLightIndices[4];\n"
        "uniform mat4 matWorldViewProj;\n"
        "uniform mat4 matWorldView;\n"
        "uniform mat4 matWorld;\n"
        f"{sun_mat_decl}"
        "uniform vec4 vLightPosDir[4];\n"
        "uniform float time_var;\n"
        "attribute vec3 inPosition;\n"
        "attribute vec3 inNormal;\n"
        "attribute vec4 inColor0;\n"
        "attribute vec4 inColor1;\n"
        "attribute vec2 inTexCoord;\n"
        "varying float Fog;\n"
        "varying vec4 Color;\n"
        "varying vec2 Tex0;\n"
        "varying vec4 SunLight;\n"
        "varying vec4 ShadowTexCoord;\n"
        "void main ()\n"
        "{\n"
        f"{pos_block}\n"
        "  vec4 tmpvar_1;\n"
        "  tmpvar_1.w = 1.0;\n"
        "  tmpvar_1.xyz = vPos;\n"
        "  vec4 diffuse_light_2;\n"
        "  vec4 tmpvar_3;\n"
        "  tmpvar_3 = (matWorldViewProj * tmpvar_1);\n"
        f"{world_pos_calc}"
        "  vec4 tmpvar_5;\n"
        "  tmpvar_5.w = 0.0;\n"
        "  tmpvar_5.xyz = inNormal;\n"
        "  vec3 tmpvar_6;\n"
        "  tmpvar_6 = normalize((matWorld * tmpvar_5).xyz);\n"
        "  diffuse_light_2 = (vAmbientColor + inColor1.zyxw);\n"
        "  diffuse_light_2.xyz = (diffuse_light_2.xyz + (clamp (\n"
        "    dot (tmpvar_6, -(vSkyLightDir.xyz))\n"
        "  , 0.0, 1.0) * vSkyLightColor.xyz));\n"
        "  vec4 vWorldPos_7;\n"
        f"{vworldpos_assign}\n"
        "  vec3 vWorldN_8;\n"
        "  vWorldN_8 = tmpvar_6;\n"
        "  vec4 total_10;\n"
        "  total_10 = vec4(0.0, 0.0, 0.0, 0.0);\n"
        "  for (int j_9 = 0; j_9 < iLightPointCount; j_9++) {\n"
        "    int tmpvar_11;\n"
        "    tmpvar_11 = iLightIndices[j_9];\n"
        "    vec3 tmpvar_12;\n"
        "    tmpvar_12 = (vLightPosDir[tmpvar_11].xyz - vWorldPos_7.xyz);\n"
        "    total_10 = (total_10 + ((\n"
        "      clamp (dot (vWorldN_8, normalize(tmpvar_12)), 0.0, 1.0)\n"
        "     * vLightDiffuse[tmpvar_11]) * (1.0/(\n"
        "      dot (tmpvar_12, tmpvar_12)\n"
        "    ))));\n"
        "  };\n"
        "  diffuse_light_2 = (diffuse_light_2 + total_10);\n"
        "  vec4 tmpvar_13;\n"
        "  tmpvar_13.w = 1.0;\n"
        "  tmpvar_13.xyz = vSunColor.xyz;\n"
        "  vec3 tmpvar_14;\n"
        "  tmpvar_14 = (matWorldView * tmpvar_1).xyz;\n"
        "  gl_Position = tmpvar_3;\n"
        "  Fog = (1.0/(exp2((\n"
        "    sqrt(dot (tmpvar_14, tmpvar_14))\n"
        "   * fFogDensity))));\n"
        "  Color = ((vMaterialColor * inColor0.zyxw) * diffuse_light_2);\n"
        f"  Tex0 = {tex_expr};\n"
        "  SunLight = (((\n"
        "    clamp (dot (tmpvar_6, -(vSunDir.xyz)), 0.0, 1.0)\n"
        "   * tmpvar_13) * vMaterialColor) * inColor0.zyxw);\n"
        f"{shadow_out}\n"
        "}\n"
    )


def _build_hx_glsl_fs(with_shadow: bool, with_alphatest: bool) -> str:
    """Generate native Linux OpenGL GLSL fragment shader matching stock Warband fs_diffuse variants."""
    alpha_decl = "uniform float alpha_test_val;\n" if with_alphatest else ""
    alpha_discard = (
        "  if (((tmpvar_2.w - alpha_test_val) < 0.0)) {\n"
        "    discard;\n"
        "  };\n"
        if with_alphatest
        else ""
    )
    if not with_shadow:
        return (
            "uniform sampler2D diffuse_texture;\n"
            "uniform vec4 vFogColor;\n"
            "uniform vec4 output_gamma_inv;\n"
            f"{alpha_decl}"
            "varying float Fog;\n"
            "varying vec4 Color;\n"
            "varying vec2 Tex0;\n"
            "varying vec4 SunLight;\n"
            "void main ()\n"
            "{\n"
            "  vec4 tex_col_1;\n"
            "  vec4 tmpvar_2;\n"
            "  vec4 tmpvar_3;\n"
            "  tmpvar_3 = texture2D (diffuse_texture, Tex0);\n"
            "  tex_col_1.w = tmpvar_3.w;\n"
            "  tex_col_1.xyz = pow (max(tmpvar_3.xyz, vec3(0.0, 0.0, 0.0)), vec3(2.2, 2.2, 2.2));\n"
            "  tmpvar_2 = (tex_col_1 * (Color + SunLight));\n"
            f"{alpha_discard}"
            "  tmpvar_2.xyz = pow (max(tmpvar_2.xyz, vec3(0.0, 0.0, 0.0)), output_gamma_inv.xyz);\n"
            "  tmpvar_2.xyz = mix (vFogColor.xyz, tmpvar_2.xyz, Fog);\n"
            "  gl_FragColor = tmpvar_2;\n"
            "}\n"
        )
    return (
        "uniform sampler2D diffuse_texture;\n"
        "uniform sampler2D shadowmap_texture;\n"
        "uniform vec4 vFogColor;\n"
        "uniform vec4 output_gamma_inv;\n"
        f"{alpha_decl}"
        "uniform float fShadowMapNextPixel;\n"
        "uniform float fShadowMapSize;\n"
        "varying float Fog;\n"
        "varying vec4 Color;\n"
        "varying vec2 Tex0;\n"
        "varying vec4 SunLight;\n"
        "varying vec4 ShadowTexCoord;\n"
        "void main ()\n"
        "{\n"
        "  vec4 tex_col_1;\n"
        "  vec4 tmpvar_2;\n"
        "  vec4 tmpvar_3;\n"
        "  tmpvar_3 = texture2D (diffuse_texture, Tex0);\n"
        "  tex_col_1.w = tmpvar_3.w;\n"
        "  tex_col_1.xyz = pow (max(tmpvar_3.xyz, vec3(0.0, 0.0, 0.0)), vec3(2.2, 2.2, 2.2));\n"
        "  float sun_amount_4;\n"
        "  sun_amount_4 = 0.0;\n"
        "  vec2 tmpvar_5;\n"
        "  tmpvar_5 = fract((ShadowTexCoord.xy * fShadowMapSize));\n"
        "  vec4 tmpvar_6;\n"
        "  tmpvar_6 = texture2D (shadowmap_texture, ShadowTexCoord.xy);\n"
        "  float tmpvar_7;\n"
        "  if ((tmpvar_6.x < ShadowTexCoord.z)) {\n"
        "    tmpvar_7 = 0.0;\n"
        "  } else {\n"
        "    tmpvar_7 = 1.0;\n"
        "  };\n"
        "  vec2 tmpvar_8;\n"
        "  tmpvar_8.y = 0.0;\n"
        "  tmpvar_8.x = fShadowMapNextPixel;\n"
        "  vec4 tmpvar_9;\n"
        "  tmpvar_9 = texture2D (shadowmap_texture, (ShadowTexCoord.xy + tmpvar_8));\n"
        "  float tmpvar_10;\n"
        "  if ((tmpvar_9.x < ShadowTexCoord.z)) {\n"
        "    tmpvar_10 = 0.0;\n"
        "  } else {\n"
        "    tmpvar_10 = 1.0;\n"
        "  };\n"
        "  vec2 tmpvar_11;\n"
        "  tmpvar_11.x = 0.0;\n"
        "  tmpvar_11.y = fShadowMapNextPixel;\n"
        "  vec4 tmpvar_12;\n"
        "  tmpvar_12 = texture2D (shadowmap_texture, (ShadowTexCoord.xy + tmpvar_11));\n"
        "  float tmpvar_13;\n"
        "  if ((tmpvar_12.x < ShadowTexCoord.z)) {\n"
        "    tmpvar_13 = 0.0;\n"
        "  } else {\n"
        "    tmpvar_13 = 1.0;\n"
        "  };\n"
        "  vec4 tmpvar_14;\n"
        "  tmpvar_14 = texture2D (shadowmap_texture, (ShadowTexCoord.xy + vec2(fShadowMapNextPixel)));\n"
        "  float tmpvar_15;\n"
        "  if ((tmpvar_14.x < ShadowTexCoord.z)) {\n"
        "    tmpvar_15 = 0.0;\n"
        "  } else {\n"
        "    tmpvar_15 = 1.0;\n"
        "  };\n"
        "  sun_amount_4 = clamp (mix (mix (tmpvar_7, tmpvar_10, tmpvar_5.x), mix (tmpvar_13, tmpvar_15, tmpvar_5.x), tmpvar_5.y), 0.0, 1.0);\n"
        "  tmpvar_2 = (tex_col_1 * (Color + (SunLight * sun_amount_4)));\n"
        f"{alpha_discard}"
        "  tmpvar_2.xyz = pow (max(tmpvar_2.xyz, vec3(0.0, 0.0, 0.0)), output_gamma_inv.xyz);\n"
        "  tmpvar_2.xyz = mix (vFogColor.xyz, tmpvar_2.xyz, Fog);\n"
        "  gl_FragColor = tmpvar_2;\n"
        "}\n"
    )


def write_linux_glshaders(
    dst_mod_dir: Path,
    allowed_mod_roots: tuple[Path, ...],
    dry_run: bool,
) -> dict[str, Any]:
    """Deploy Mod-local Linux OpenGL GLSL techniques and shaders strictly inside <Mod>/
    (GLShaders/techniques.xml + GLShadersOptimized/{vs,fs}_*.glsl). Zero host pollution.
    """
    tech_names: list[str] = [
        f"{base}{suf}" for base in HX_CUSTOM_GLSL_TECHNIQUES for suf in HX_GLSL_VARIANTS
    ]
    if dry_run:
        return {
            "techniques_count": len(tech_names),
            "glsl_files_count": len(tech_names) * 2,
            "techniques": tech_names,
        }

    gl_dir = dst_mod_dir / "GLShaders"
    opt_dir = dst_mod_dir / "GLShadersOptimized"
    assert_confined_to_mods(gl_dir, allowed_mod_roots)
    assert_confined_to_mods(opt_dir, allowed_mod_roots)
    gl_dir.mkdir(parents=True, exist_ok=True)
    opt_dir.mkdir(parents=True, exist_ok=True)

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8" ?>',
        "<data>",
        "\t<techniques>",
    ]
    for base in HX_CUSTOM_GLSL_TECHNIQUES:
        for suf in HX_GLSL_VARIANTS:
            tname = f"{base}{suf}"
            with_shdw = "SHDW" in suf
            with_at = "ALPHATEST" in suf
            xml_lines.extend([
                f'\t\t<technique name="{tname}">',
                '\t\t\t<vertex_shader name="vs_main.glsl"/>',
                '\t\t\t<fragment_shader name="ps_main.glsl"/>',
                "\t\t</technique>",
            ])
            vs_path = opt_dir / f"vs_{tname}.glsl"
            fs_path = opt_dir / f"fs_{tname}.glsl"
            assert_confined_to_mods(vs_path, allowed_mod_roots)
            assert_confined_to_mods(fs_path, allowed_mod_roots)
            vs_path.write_text(_build_hx_glsl_vs(base, with_shadow=with_shdw), encoding="utf-8")
            fs_path.write_text(_build_hx_glsl_fs(with_shadow=with_shdw, with_alphatest=with_at), encoding="utf-8")
    xml_lines.extend(["\t</techniques>", "</data>", ""])
    tx_path = gl_dir / "techniques.xml"
    assert_confined_to_mods(tx_path, allowed_mod_roots)
    tx_path.write_text("\n".join(xml_lines), encoding="utf-8")
    return {
        "techniques_count": len(tech_names),
        "glsl_files_count": len(tech_names) * 2,
        "techniques": tech_names,
    }


def patch_shader_brf_techniques_only(data: bytes, technique_map: dict[str, str]) -> tuple[bytes, int]:
    """Parse a Warband shader BRF (e.g. 1hx_shader.brf) and remap ONLY the `technique` string
    field of each shader record while preserving shader `name` so material references stay valid.
    """
    def _r_str(buf: bytes, pos: int) -> tuple[str, int]:
        ln = struct.unpack_from("<I", buf, pos)[0]
        return buf[pos + 4 : pos + 4 + ln].decode("latin-1"), pos + 4 + ln

    def _p_str(s: str) -> bytes:
        b = s.encode("latin-1")
        return struct.pack("<I", len(b)) + b

    p = 0
    tag, p = _r_str(data, p)
    if tag != "shader":
        raise ValueError(f"Expected shader BRF chunk, got {tag!r}")
    count = struct.unpack_from("<I", data, p)[0]
    p += 4
    out = bytearray(_p_str(tag) + struct.pack("<I", count))
    replaced = 0
    for _ in range(count):
        name, p = _r_str(data, p)
        flags, req = struct.unpack_from("<II", data, p)
        p += 8
        tech, p = _r_str(data, p)
        if tech in technique_map:
            tech = technique_map[tech]
            replaced += 1
        has_fb = struct.unpack_from("<I", data, p)[0]
        p += 4
        fb = ""
        if has_fb:
            fb, p = _r_str(data, p)
        n_alt = struct.unpack_from("<I", data, p)[0]
        p += 4
        alts = data[p : p + 16 * n_alt]
        p += 16 * n_alt

        out.extend(_p_str(name))
        out.extend(struct.pack("<II", flags, req))
        out.extend(_p_str(tech))
        out.extend(struct.pack("<I", has_fb))
        if has_fb:
            out.extend(_p_str(fb))
        out.extend(struct.pack("<I", n_alt))
        out.extend(alts)

    out.extend(data[p:])
    patched = bytes(out)
    end_marker = struct.pack("<I", 3) + b"end"
    if len(patched) < 7 or patched[-7:] != end_marker:
        raise ValueError("Shader BRF technique patch failed trailing `end` alignment check")
    return patched, replaced

# Default technique fallback map for the 6 _Instanced shaders on Linux OpenGL
INSTANCED_TECHNIQUE_FALLBACK_MAP = {
    "agent_shader_Instanced": "agent_shader",
    "envmap_shader_Instanced": "envmap_shader",
    "specular_shader_Instanced": "specular_shader",
    "specular_shader_bump_Instanced": "specular_shader_bump",
    "specular_shader_noskin_bump_high_Instanced": "specular_shader_noskin_bump_high",
    "standart_shader_bump_nospec_high_Instanced": "standart_shader_bump_nospec_high",
}

SHADER_SWITCHER_SCRIPT = '''#!/usr/bin/env python3
"""Self-contained shader profile switcher for this built Warband Mod.

Profiles:
  wse2       : Restore original shared-inode BRFs from _wse2_orig_brf/ and clean empty backup dir
  linux_full : Native Linux OpenGL mode (recommended) — keeps 1hx_shader.brf intact so Mod-local
               GLShaders/ + GLShadersOptimized/ drive GPU waving banners & scrolling waterfalls
               with 0 missing-shader errors, and remaps 6 _Instanced shaders in non-core_* BRFs
  linux_1hx  : Static fallback mode — remaps ONLY the `technique` field inside 1hx_shader.brf
               (preserving shader names so materials never fail lookup) without touching _Instanced

Never touches core_shaders.brf or core_materials.brf.
Preserves shared hardlink inodes via os.link on backup, atomic os.replace on apply/restore,
and removes _wse2_orig_brf/ when restored to wse2.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

MOD_DIR = Path(__file__).resolve().parent
RES_DIR = MOD_DIR / "Resource"
ORIG_DIR = MOD_DIR / "_wse2_orig_brf"
META_FILE = MOD_DIR / "shader_profile_meta.json"

HX_TECHNIQUE_MAP = {
    "banner_shader_narrow": "diffuse",
    "banner_shader": "diffuse",
    "half_banner_shader": "diffuse",
    "waterfall_shader": "watermap_high",
}

INSTANCED_MAP = {
    "agent_shader_Instanced": "agent_shader",
    "envmap_shader_Instanced": "envmap_shader",
    "specular_shader_Instanced": "specular_shader",
    "specular_shader_bump_Instanced": "specular_shader_bump",
    "specular_shader_noskin_bump_high_Instanced": "specular_shader_noskin_bump_high",
    "standart_shader_bump_nospec_high_Instanced": "standart_shader_bump_nospec_high",
}

PROTECTED_BRFS = {"core_shaders.brf", "core_materials.brf"}

def _pack_str(s: str) -> bytes:
    raw = s.encode("latin-1")
    return struct.pack("<I", len(raw)) + raw

def patch_shader_brf_techniques_only(data: bytes, technique_map: dict[str, str]) -> tuple[bytes, int]:
    """Remap ONLY the technique field of shader entries inside a shader BRF (keeping shader names)."""
    def _r_str(buf: bytes, pos: int) -> tuple[str, int]:
        ln = struct.unpack_from("<I", buf, pos)[0]
        return buf[pos + 4 : pos + 4 + ln].decode("latin-1"), pos + 4 + ln

    p = 0
    tag, p = _r_str(data, p)
    if tag != "shader":
        raise RuntimeError(f"Expected shader BRF chunk, got {tag!r}")
    count = struct.unpack_from("<I", data, p)[0]
    p += 4
    out = bytearray(_pack_str(tag) + struct.pack("<I", count))
    replaced = 0
    for _ in range(count):
        name, p = _r_str(data, p)
        flags, req = struct.unpack_from("<II", data, p)
        p += 8
        tech, p = _r_str(data, p)
        if tech in technique_map:
            tech = technique_map[tech]
            replaced += 1
        has_fb = struct.unpack_from("<I", data, p)[0]
        p += 4
        fb = ""
        if has_fb:
            fb, p = _r_str(data, p)
        n_alt = struct.unpack_from("<I", data, p)[0]
        p += 4
        alts = data[p : p + 16 * n_alt]
        p += 16 * n_alt

        out.extend(_pack_str(name))
        out.extend(struct.pack("<II", flags, req))
        out.extend(_pack_str(tech))
        out.extend(struct.pack("<I", has_fb))
        if has_fb:
            out.extend(_pack_str(fb))
        out.extend(struct.pack("<I", n_alt))
        out.extend(alts)

    out.extend(data[p:])
    patched = bytes(out)
    end_marker = struct.pack("<I", 3) + b"end"
    if len(patched) < 7 or patched[-7:] != end_marker:
        raise RuntimeError("Shader BRF technique patch failed trailing `end` alignment check")
    return patched, replaced

def patch_brf_strings_length_prefixed(data: bytes, replacements: dict[str, str]) -> tuple[bytes, int]:
    """Safely replace matching length-prefixed strings inside a BRF while preserving
    all following binary offsets and verifying `end` sentinel alignment at EOF.
    """
    out = bytearray()
    pos = 0
    replaced_count = 0
    n = len(data)

    while pos < n:
        if pos + 4 <= n:
            ln = struct.unpack_from("<I", data, pos)[0]
            if 1 <= ln <= 256 and pos + 4 + ln <= n:
                s = data[pos + 4 : pos + 4 + ln].decode("latin-1")
                if s in replacements:
                    new_s = replacements[s]
                    out.extend(_pack_str(new_s))
                    pos += 4 + ln
                    replaced_count += 1
                    continue
        out.append(data[pos])
        pos += 1

    patched = bytes(out)
    end_marker = struct.pack("<I", 3) + b"end"
    if len(patched) < 7 or patched[-7:] != end_marker:
        raise RuntimeError("BRF length-prefixed patch failed trailing `end` alignment check")
    return patched, replaced_count

def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise

def ensure_backups(target_brfs: list[str]) -> None:
    if not target_brfs:
        return
    ORIG_DIR.mkdir(parents=True, exist_ok=True)
    for fname in target_brfs:
        if fname in PROTECTED_BRFS:
            continue
        src = RES_DIR / fname
        bak = ORIG_DIR / fname
        if src.is_file() and not bak.exists():
            try:
                os.link(src, bak)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    shutil.copy2(src, bak)
                else:
                    raise

def restore_wse2() -> dict[str, int]:
    restored = 0
    if not ORIG_DIR.is_dir():
        return {"restored": 0}
    for bak in sorted(ORIG_DIR.glob("*.brf")):
        if bak.name in PROTECTED_BRFS:
            continue
        dst = RES_DIR / bak.name
        os.replace(bak, dst)
        restored += 1
    try:
        ORIG_DIR.rmdir()
    except OSError:
        pass
    return {"restored": restored}

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("profile", choices=("wse2", "linux_1hx", "linux_full"))
    args = ap.parse_args(argv)

    meta = json.loads(META_FILE.read_text(encoding="utf-8")) if META_FILE.is_file() else {}
    instanced_brfs: list[str] = [
        b for b in meta.get("instanced_material_brfs", []) if b not in PROTECTED_BRFS
    ]

    restore_wse2()

    summary: dict[str, object] = {"profile": args.profile, "patched_files": {}}

    if args.profile == "wse2":
        print(json.dumps({"status": "ok", "profile": "wse2"}, indent=2))
        return 0

    if args.profile == "linux_1hx":
        ensure_backups(["1hx_shader.brf"])
        hx_path = RES_DIR / "1hx_shader.brf"
        hx_bak = ORIG_DIR / "1hx_shader.brf"
        if hx_bak.is_file():
            orig_bytes = hx_bak.read_bytes()
            patched, cnt = patch_shader_brf_techniques_only(orig_bytes, HX_TECHNIQUE_MAP)
            _atomic_write_bytes(hx_path, patched)
            summary["patched_files"]["1hx_shader.brf"] = cnt

    elif args.profile == "linux_full":
        # Keep 1hx_shader.brf intact: Mod-local GLShaders/ + GLShadersOptimized/ provide native
        # OpenGL GLSL implementations for waterfall_shader, banner_shader, banner_shader_narrow,
        # and half_banner_shader. Only remap 6 _Instanced shaders in non-core_* material BRFs.
        ensure_backups(sorted(set(instanced_brfs)))
        for fname in instanced_brfs:
            if fname in PROTECTED_BRFS:
                continue
            bak = ORIG_DIR / fname
            dst = RES_DIR / fname
            if not bak.is_file() or not dst.is_file():
                continue
            orig_bytes = bak.read_bytes()
            patched, cnt = patch_brf_strings_length_prefixed(orig_bytes, INSTANCED_MAP)
            if cnt > 0:
                _atomic_write_bytes(dst, patched)
                summary["patched_files"][fname] = cnt
        summary["custom_glsl_active"] = (MOD_DIR / "GLShaders" / "techniques.xml").is_file()

    print(json.dumps(summary, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''

def assert_confined_to_mods(target_path: Path, allowed_mod_roots: tuple[Path, ...]) -> None:
    """Hard path safety assertion: every write/link/mkdir must remain strictly
    inside one of the two target Mod directories (<target_modules_dir>/<mod_name>/).
    """
    resolved = target_path.resolve()
    for root in allowed_mod_roots:
        r_root = root.resolve()
        if resolved == r_root or r_root in resolved.parents:
            return
    raise PermissionError(
        f"Safety boundary violation: path {resolved} is outside allowed Mod roots {[str(r.resolve()) for r in allowed_mod_roots]}"
    )

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def files_identical(a: Path, b: Path) -> bool:
    if not a.is_file() or not b.is_file():
        return False
    if a.parent == SRC_COMMONRES and a.name.lower() == "mp_itmes.brf":
        return False
    if a.stat().st_size != b.stat().st_size:
        return False
    return sha256_file(a) == sha256_file(b)

def load_compat_metadata() -> dict[str, Any]:
    """Load exact _Instanced shader & BRF lists and non-UTF-8 CSV map from compat_scan_report.json."""
    instanced_shaders: list[str] = list(INSTANCED_TECHNIQUE_FALLBACK_MAP.keys())
    instanced_brfs: set[str] = set()
    hx_techniques: list[str] = list(HX_TECHNIQUE_FALLBACK_MAP.keys())
    known_csv_encodings: dict[str, str] = {}

    if COMPAT_REPORT_PATH.is_file():
        rep = json.loads(COMPAT_REPORT_PATH.read_text(encoding="utf-8"))
        std_refs = rep.get("step2_material_shader_refs", {}).get("b_standard_shaders", {})
        found_inst: list[str] = []
        for sh_name, info in sorted(std_refs.items()):
            if info.get("is_instanced"):
                found_inst.append(sh_name)
                for brf_name in info.get("brfs", []):
                    if brf_name not in ("core_shaders.brf", "core_materials.brf"):
                        instanced_brfs.add(brf_name)
        if found_inst:
            instanced_shaders = found_inst

        hx_defs = rep.get("step1_brf_shaders", {}).get("1hx_shader_definitions", [])
        if hx_defs:
            hx_techniques = [d["technique"] for d in hx_defs if "technique" in d]

        for entry in rep.get("step5_csv_encodings", {}).get("transcode_needed_files", []):
            rel_file = entry.get("file", "")
            enc = entry.get("detected_legacy") or entry.get("encoding")
            if rel_file and enc and enc != "other":
                known_csv_encodings[rel_file] = enc

    return {
        "report_loaded": COMPAT_REPORT_PATH.is_file(),
        "instanced_shaders": instanced_shaders,
        "instanced_brfs": sorted(instanced_brfs),
        "hx_techniques": hx_techniques,
        "known_csv_encodings": known_csv_encodings,
    }

class AssetLinker:
    """Manages hard-linking with automatic EXDEV fallback to copy-once + cross-Mod hard-link.
    Enforces strict path confinement to allowed target Mod directories.
    """

    def __init__(self, dry_run: bool, allowed_mod_roots: tuple[Path, ...]) -> None:
        self.dry_run = dry_run
        self.allowed_mod_roots = allowed_mod_roots
        self.copied_cache: dict[Path, Path] = {}
        self.stats: Counter[str] = Counter()

    def link(self, src: Path, dst: Path) -> None:
        assert_confined_to_mods(dst, self.allowed_mod_roots)
        if not src.is_file():
            self.stats["missing_sources"] += 1
            raise FileNotFoundError(f"Missing required source asset: {src}")

        if self.dry_run:
            self.stats["planned_links"] += 1
            return

        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            dst.unlink()

        cached = self.copied_cache.get(src)
        if cached is not None and cached.is_file():
            os.link(cached, dst)
            self.stats["hardlinked_from_peer"] += 1
            return

        try:
            os.link(src, dst)
            self.stats["hardlinked_from_source"] += 1
        except OSError as e:
            if e.errno == errno.EXDEV:
                shutil.copy2(src, dst)
                self.copied_cache[src] = dst
                self.stats["copied_exdev"] += 1
            else:
                raise

def patch_brf_bytes_length_prefixed(data: bytes, replacements: dict[str, str]) -> tuple[bytes, int]:
    """Replace matching 4-byte little-endian length-prefixed ASCII/Latin-1 strings in BRF."""
    out = bytearray()
    pos = 0
    replaced_count = 0
    n = len(data)
    while pos < n:
        if pos + 4 <= n:
            ln = struct.unpack_from("<I", data, pos)[0]
            if 1 <= ln <= 256 and pos + 4 + ln <= n:
                s = data[pos + 4 : pos + 4 + ln].decode("latin-1")
                if s in replacements:
                    new_s = replacements[s].encode("latin-1")
                    out.extend(struct.pack("<I", len(new_s)) + new_s)
                    pos += 4 + ln
                    replaced_count += 1
                    continue
        out.append(data[pos])
        pos += 1
    patched = bytes(out)
    end_marker = struct.pack("<I", 3) + b"end"
    if len(patched) < 7 or patched[-7:] != end_marker:
        raise ValueError("BRF patch failed trailing `end` alignment check")
    return patched, replaced_count

def select_mod_brfs() -> tuple[list[Path], list[str]]:
    """Select all custom/Han-Xiongnu BRFs + 15 modified BRFs using the explicit
    stock CommonRes allowlist (never relying on polluted host CommonRes).
    """
    selected: list[Path] = []
    skipped: list[str] = []

    for brf_path in sorted(SRC_COMMONRES.glob("*.brf"), key=lambda p: p.name.lower()):
        low = brf_path.name.lower()
        if low in SKIP_BRFS_LOWER:
            skipped.append(brf_path.name)
            continue

        stem_low = Path(brf_path.name).stem.lower()
        is_mod15 = low in MODIFIED_15_BRFS
        is_stock_allowlisted = stem_low in STOCK_COMMONRES_STEMS_LOWER and not is_mod15

        if is_stock_allowlisted:
            skipped.append(f"{brf_path.name} (stock_allowlisted)")
            continue

        if low == "mp_itmes.brf":
            selected.append(SRC_COMMONRES / "mp_itmes.brf")
        else:
            selected.append(brf_path)

    return selected, skipped

def select_filtered_files(
    src_dir: Path,
    skip_names_lower: set[str],
    skip_suffixes: tuple[str, ...] = (),
) -> tuple[list[Path], list[str]]:
    """Select files from a source asset directory applying explicit skip rules."""
    selected: list[Path] = []
    skipped: list[str] = []
    if not src_dir.is_dir():
        return selected, skipped
    for p in sorted(src_dir.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file():
            continue
        low = p.name.lower()
        if low in skip_names_lower:
            skipped.append(p.name)
            continue
        if skip_suffixes and low.endswith(skip_suffixes):
            skipped.append(f"{p.name} (suffix)")
            continue
        selected.append(p)
    return selected, skipped

# ---------------------------------------------------------------------------
# Config Patchers: module.ini, music.txt, sounds.txt (Independent Write Only)
# ---------------------------------------------------------------------------
LOAD_RES_RE = re.compile(r"^(\s*)(load_resource|load_mod_resource)\s*=\s*([^\s#]+)(.*)$")
NONSTANDARD_INI_DIRECTIVES = {"version_no", "version_no_string"}
HINTS_GLUED_RE = re.compile(r"[ \t]*\t\d+\t\+\t(?=hint_\d+\|)")

def patch_module_ini(
    src_path: Path,
    dst_path: Path,
    module_display_name: str,
    mod_brf_stems_lower: set[str],
    allowed_mod_roots: tuple[Path, ...],
    dry_run: bool,
) -> dict[str, Any]:
    if not src_path.is_file():
        raise FileNotFoundError(f"Missing module.ini: {src_path}")
    assert_confined_to_mods(dst_path, allowed_mod_roots)

    raw_text = src_path.read_text(encoding="utf-8-sig")
    out_lines: list[str] = []
    seen_stems_lower: set[str] = set()
    stats: dict[str, Any] = {
        "converted_to_load_mod_resource": 0,
        "kept_load_resource": 0,
        "core_shaders_kept_load_resource": False,
        "deduplicated_lines": [],
        "set_compatible_with_warband": False,
        "set_ini_flags": [],
        "commented_nonstandard_directives": [],
    }

    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key_name = stripped.split("=", 1)[0].strip()
            if key_name in NONSTANDARD_INI_DIRECTIVES:
                out_lines.append(f"# {stripped} # commented for Warband 1.174 compat")
                stats["commented_nonstandard_directives"].append(
                    {"line": lineno, "directive": key_name}
                )
                continue
        if stripped.startswith("module_name"):
            out_lines.append(f"module_name = {module_display_name}")
            continue
        if stripped.startswith("compatible_with_warband"):
            out_lines.append("compatible_with_warband = 1")
            stats["set_compatible_with_warband"] = True
            continue
        if stripped.startswith("scan_module_textures"):
            out_lines.append("scan_module_textures = 1")
            stats["set_ini_flags"].append("scan_module_textures = 1")
            continue
        if stripped.startswith("scan_module_sounds"):
            out_lines.append("scan_module_sounds = 1")
            stats["set_ini_flags"].append("scan_module_sounds = 1")
            continue
        if stripped.startswith("disable_moveable_flag_optimization"):
            out_lines.append("disable_moveable_flag_optimization = 1")
            stats["set_ini_flags"].append("disable_moveable_flag_optimization = 1")
            continue
        if stripped.startswith("reduce_texture_loader_memory_usage"):
            out_lines.append("reduce_texture_loader_memory_usage = 0")
            stats["set_ini_flags"].append("reduce_texture_loader_memory_usage = 0")
            continue

        m = LOAD_RES_RE.match(line)
        if m:
            indent, _directive, res_name, trailing = m.groups()
            norm_name = "pilot_testtree" if res_name.lower() == "pilot_testtree" else res_name
            key_low = norm_name.lower()
            if key_low in DUPLICATE_INI_STEMS_LOWER and key_low in seen_stems_lower:
                stats["deduplicated_lines"].append({"line": lineno, "resource": res_name})
                continue
            seen_stems_lower.add(key_low)

            if key_low == "core_shaders":
                out_lines.append(f"{indent}load_resource = {norm_name}{trailing}")
                stats["kept_load_resource"] += 1
                stats["core_shaders_kept_load_resource"] = True
            elif key_low in mod_brf_stems_lower:
                out_lines.append(f"{indent}load_mod_resource = {norm_name}{trailing}")
                stats["converted_to_load_mod_resource"] += 1
            else:
                out_lines.append(f"{indent}load_resource = {norm_name}{trailing}")
                stats["kept_load_resource"] += 1
            continue

        out_lines.append(line)

    if not dry_run:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return stats

def patch_music_txt(
    src_path: Path,
    dst_path: Path,
    mod_music_files: set[str],
    allowed_mod_roots: tuple[Path, ...],
    dry_run: bool,
) -> dict[str, Any]:
    if not src_path.is_file():
        raise FileNotFoundError(f"Missing music.txt: {src_path}")
    assert_confined_to_mods(dst_path, allowed_mod_roots)

    lines = src_path.read_text(encoding="utf-8-sig").splitlines()
    out_lines: list[str] = []
    changes: list[dict[str, Any]] = []

    for idx, line in enumerate(lines, start=1):
        if idx == 1:
            out_lines.append(line)
            continue
        parts = line.split()
        if len(parts) < 3:
            out_lines.append(line)
            continue
        fname, f1_s, f2_s = parts[0], parts[1], parts[2]
        orig_fname = fname
        if fname == "wind_loop.mp3":
            fname = "wind_loop.ogg"

        f1, f2 = int(f1_s), int(f2_s)
        orig_f1, orig_f2 = f1, f2
        if fname != "cant_find_this.ogg" and fname in mod_music_files:
            if (f1 & MTF_MODULE_TRACK) == 0:
                f1 |= MTF_MODULE_TRACK
            if (f2 & MTF_MODULE_TRACK) == 0:
                f2 |= MTF_MODULE_TRACK

        if fname != orig_fname or f1 != orig_f1 or f2 != orig_f2:
            after = f"{fname} {f1} {f2}"
            changes.append({"line": idx, "before": line, "after": after})
            out_lines.append(after)
        else:
            out_lines.append(line)

    if not dry_run:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return {"changes_count": len(changes), "changes": changes}

def patch_sounds_txt(
    src_path: Path,
    dst_path: Path,
    allowed_mod_roots: tuple[Path, ...],
    dry_run: bool,
) -> dict[str, Any]:
    if not src_path.is_file():
        raise FileNotFoundError(f"Missing sounds.txt: {src_path}")
    assert_confined_to_mods(dst_path, allowed_mod_roots)

    lines = src_path.read_text(encoding="utf-8-sig").splitlines()
    out_lines: list[str] = []
    changes: list[dict[str, Any]] = []

    for idx, line in enumerate(lines, start=1):
        if "win3.ogg" in line:
            new_line = line.replace("win3.ogg", "win3.mp3")
            changes.append({"line": idx, "before": line, "after": new_line})
            out_lines.append(new_line)
        else:
            out_lines.append(line)

    if not dry_run:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return {"changes_count": len(changes), "changes": changes}

# ---------------------------------------------------------------------------
# CSV Transcoding & BOM Removal (Zero U+FFFD Tolerance)
# ---------------------------------------------------------------------------
def decode_csv_bytes(raw: bytes, lang: str, hinted_enc: str | None = None) -> tuple[str, str]:
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if has_bom else raw
    try:
        text = body.decode("utf-8")
        if "\ufffd" in text:
            raise ValueError("Decoded UTF-8 contains U+FFFD replacement character")
        return text, ("utf-8-sig" if has_bom else "utf-8")
    except UnicodeDecodeError:
        pass

    ordered: list[str] = []
    if hinted_enc and hinted_enc not in ordered:
        ordered.append(hinted_enc)
    if lang == "cnt":
        for c in ("big5", "cp950", "gb18030"):
            if c not in ordered:
                ordered.append(c)
    elif lang == "cns":
        for c in ("gb18030", "big5"):
            if c not in ordered:
                ordered.append(c)
    elif lang == "ru":
        for c in ("cp1251",):
            if c not in ordered:
                ordered.append(c)
    else:
        for c in ("gb18030", "big5", "cp1252"):
            if c not in ordered:
                ordered.append(c)

    for enc in ordered:
        try:
            decoded = body.decode(enc, errors="strict")
            if "\ufffd" in decoded:
                raise ValueError(f"Decoded {enc} contains U+FFFD replacement character")
            return decoded, enc
        except UnicodeDecodeError:
            continue

    raise UnicodeDecodeError("unknown", raw, 0, 1, f"Strict decode failed for lang={lang}")

def copy_and_normalize_languages(
    src_lang_dir: Path,
    dst_lang_dir: Path,
    known_csv_encodings: dict[str, str],
    allowed_mod_roots: tuple[Path, ...],
    dry_run: bool,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "total_csvs": 0,
        "transcoded": [],
        "bom_stripped": 0,
        "replacement_char_errors": 0,
        "hints_split_fixes": 0,
    }
    if not src_lang_dir.is_dir():
        return summary

    readme = src_lang_dir / "Readme.txt"
    if readme.is_file() and not dry_run:
        assert_confined_to_mods(dst_lang_dir / "Readme.txt", allowed_mod_roots)
        dst_lang_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(readme, dst_lang_dir / "Readme.txt")

    for lang in ("cns", "cnt", "en", "ru"):
        sdir = src_lang_dir / lang
        if not sdir.is_dir():
            continue
        ddir = dst_lang_dir / lang
        if not dry_run:
            assert_confined_to_mods(ddir, allowed_mod_roots)
            ddir.mkdir(parents=True, exist_ok=True)
        for csv_path in sorted(sdir.glob("*.csv"), key=lambda p: p.name.lower()):
            summary["total_csvs"] += 1
            rel_ws = str(csv_path.relative_to(WORKSPACE))
            hint = known_csv_encodings.get(rel_ws)
            raw = csv_path.read_bytes()
            text, detected = decode_csv_bytes(raw, lang=lang, hinted_enc=hint)
            if "\ufffd" in text:
                summary["replacement_char_errors"] += 1
                raise ValueError(f"U+FFFD found in transcoded CSV: {rel_ws}")
            if csv_path.name.lower() == "hints.csv":
                eol = "\r\n" if "\r\n" in text else "\n"
                text, n_splits = HINTS_GLUED_RE.subn(eol, text)
                summary["hints_split_fixes"] += n_splits
            if detected == "utf-8-sig":
                summary["bom_stripped"] += 1
            elif detected != "utf-8":
                summary["transcoded"].append(
                    {"lang": lang, "file": csv_path.name, "from_encoding": detected}
                )
            if not dry_run:
                out_csv = ddir / csv_path.name
                assert_confined_to_mods(out_csv, allowed_mod_roots)
                out_csv.write_text(text, encoding="utf-8", newline="")
    return summary

# ---------------------------------------------------------------------------
# Static Self-Check (Pre-launch / Post-build Verification)
# ---------------------------------------------------------------------------
def run_static_self_check(
    mod_dir: Path,
    host_warband: Path,
    dry_run: bool,
    opcode_mode: str = "raw",
) -> dict[str, Any]:
    if dry_run:
        return {"skipped_due_to_dry_run": True}

    res_dir = mod_dir / "Resource"
    host_commonres = host_warband / "CommonRes"
    mod_music_dir = mod_dir / "Music"
    mod_sounds_dir = mod_dir / "Sounds"
    host_sounds_dir = host_warband / "Sounds"

    res_files = {p.name for p in res_dir.iterdir() if p.is_file()} if res_dir.is_dir() else set()
    host_res_files = (
        {p.name for p in host_commonres.iterdir() if p.is_file()} if host_commonres.is_dir() else set()
    )
    music_files = {p.name for p in mod_music_dir.iterdir() if p.is_file()} if mod_music_dir.is_dir() else set()
    sound_files = {p.name for p in mod_sounds_dir.iterdir() if p.is_file()} if mod_sounds_dir.is_dir() else set()
    host_sound_files = (
        {p.name for p in host_sounds_dir.iterdir() if p.is_file()} if host_sounds_dir.is_dir() else set()
    )

    missing_mod_brfs: list[str] = []
    missing_host_brfs: list[str] = []
    core_shaders_mod_resource_violation = False

    ini_path = mod_dir / "module.ini"
    if not ini_path.is_file():
        return {"passed": False, "error": "Missing built module.ini"}

    ini_raw = ini_path.read_bytes()
    ini_has_bom = ini_raw.startswith(b"\xef\xbb\xbf")

    for line in ini_raw.decode("utf-8").splitlines():
        m = LOAD_RES_RE.match(line)
        if not m:
            continue
        _, directive, name, _ = m.groups()
        fname = f"{name}.brf"
        if name.lower() == "core_shaders" and directive == "load_mod_resource":
            core_shaders_mod_resource_violation = True
        if directive == "load_mod_resource":
            if fname not in res_files:
                missing_mod_brfs.append(fname)
        elif host_commonres.is_dir() and fname not in host_res_files:
            missing_host_brfs.append(fname)

    music_issues: list[str] = []
    music_lines = (mod_dir / "music.txt").read_text(encoding="utf-8").splitlines()
    for lineno, line in enumerate(music_lines[1:], start=2):
        parts = line.split()
        if len(parts) < 3:
            continue
        fname, f1, f2 = parts[0], int(parts[1]), int(parts[2])
        if fname in KNOWN_MISSING_MUSIC:
            continue
        if fname not in music_files:
            music_issues.append(f"L{lineno}: missing file {fname}")
        if (f1 & MTF_MODULE_TRACK) == 0 or (f2 & MTF_MODULE_TRACK) == 0:
            music_issues.append(f"L{lineno}: missing mtf_module_track on {fname}")

    sound_issues: list[str] = []
    sound_lines = (mod_dir / "sounds.txt").read_text(encoding="utf-8").splitlines()
    if len(sound_lines) >= 2:
        try:
            snd_file_count = int(sound_lines[1].strip())
        except ValueError:
            snd_file_count = 0
        for lineno, line in enumerate(sound_lines[2 : 2 + snd_file_count], start=3):
            parts = line.split()
            if not parts:
                continue
            fname = parts[0]
            if fname in KNOWN_MISSING_SOUNDS:
                continue
            if fname not in sound_files and (not host_sounds_dir.is_dir() or fname not in host_sound_files):
                sound_issues.append(f"L{lineno}: missing sound {fname}")

    csv_non_utf8: list[str] = []
    csv_with_bom: list[str] = []
    for csv_path in sorted((mod_dir / "languages").rglob("*.csv")):
        raw = csv_path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            csv_with_bom.append(str(csv_path.relative_to(mod_dir)))
        try:
            decoded = raw.decode("utf-8")
            if "\ufffd" in decoded:
                csv_non_utf8.append(f"{csv_path.relative_to(mod_dir)} (contains U+FFFD)")
        except UnicodeDecodeError:
            csv_non_utf8.append(str(csv_path.relative_to(mod_dir)))

    # Opcode verification (only when opcode_mode != "raw")
    opcode_issues: list[str] = []
    if opcode_mode != "raw":
        for fname in sorted(BYTECODE_FILES):
            p = mod_dir / fname
            if not p.is_file():
                opcode_issues.append(f"{fname}: missing")
                continue
            if os.stat(p).st_nlink != 1:
                opcode_issues.append(f"{fname}: nlink={os.stat(p).st_nlink} (expected 1)")
                continue
            try:
                raw = p.read_bytes()
                ok, details = verify_bytecode_file(raw, fname, opcode_mode)
                if not ok:
                    opcode_issues.append(f"{fname}: verify failed {details}")
            except Exception as exc:  # noqa: BLE001
                opcode_issues.append(f"{fname}: parse error {exc!r}")

    # GLSL Mod-local custom shader checks
    glsl_issues: list[str] = []
    tx_xml = mod_dir / "GLShaders" / "techniques.xml"
    opt_dir = mod_dir / "GLShadersOptimized"
    if not tx_xml.is_file():
        glsl_issues.append("missing GLShaders/techniques.xml")
    else:
        tx_text = tx_xml.read_text(encoding="utf-8", errors="replace")
        for base in HX_CUSTOM_GLSL_TECHNIQUES:
            for suf in HX_GLSL_VARIANTS:
                tname = f"{base}{suf}"
                if f'name="{tname}"' not in tx_text:
                    glsl_issues.append(f"techniques.xml missing {tname}")
                if not (opt_dir / f"vs_{tname}.glsl").is_file():
                    glsl_issues.append(f"missing GLShadersOptimized/vs_{tname}.glsl")
                if not (opt_dir / f"fs_{tname}.glsl").is_file():
                    glsl_issues.append(f"missing GLShadersOptimized/fs_{tname}.glsl")

    passed = (
        not ini_has_bom
        and not core_shaders_mod_resource_violation
        and not missing_mod_brfs
        and not missing_host_brfs
        and not music_issues
        and not sound_issues
        and not csv_non_utf8
        and not csv_with_bom
        and not opcode_issues
        and not glsl_issues
    )
    return {
        "passed": passed,
        "ini_has_bom": ini_has_bom,
        "core_shaders_mod_resource_violation": core_shaders_mod_resource_violation,
        "missing_mod_brfs": missing_mod_brfs,
        "missing_host_brfs": missing_host_brfs,
        "music_issues": music_issues,
        "sound_issues": sound_issues,
        "csv_non_utf8": csv_non_utf8,
        "csv_with_bom": csv_with_bom,
        "opcode_issues": opcode_issues,
        "glsl_issues": glsl_issues,
    }

# ---------------------------------------------------------------------------
# Single Mod Build Pipeline
# ---------------------------------------------------------------------------
def build_single_mod(
    mod_label: str,
    src_mod_dir: Path,
    dst_mod_dir: Path,
    module_display_name: str,
    host_warband: Path,
    selected_brfs: list[Path],
    selected_textures: list[Path],
    selected_sounds: list[Path],
    referenced_music: list[Path],
    default_font: str,
    shader_profile: str,
    compat_meta: dict[str, Any],
    allowed_mod_roots: tuple[Path, ...],
    linker: AssetLinker,
    dry_run: bool,
    force: bool,
    opcode_mode: str = "standard",
) -> dict[str, Any]:
    assert_confined_to_mods(dst_mod_dir, allowed_mod_roots)

    if dst_mod_dir.exists() and not dry_run:
        if not force:
            raise FileExistsError(
                f"Target directory already exists: {dst_mod_dir} (pass --force to overwrite)"
            )
        shutil.rmtree(dst_mod_dir)

    if not dry_run:
        dst_mod_dir.mkdir(parents=True, exist_ok=True)
        stale_orig_dir = dst_mod_dir / "_wse2_orig_brf"
        if stale_orig_dir.is_dir():
            assert_confined_to_mods(stale_orig_dir, allowed_mod_roots)
            shutil.rmtree(stale_orig_dir)

    mod_brf_stems_lower: set[str] = set()
    brf_out_names: list[str] = []
    for brf in selected_brfs:
        low_name = brf.name.lower()
        target_name = BRF_RENAME_MAP_LOWER.get(low_name, brf.name)
        linker.link(brf, dst_mod_dir / "Resource" / target_name)
        stem = Path(target_name).stem
        mod_brf_stems_lower.add(stem.lower())
        brf_out_names.append(target_name)

    for tex in selected_textures:
        linker.link(tex, dst_mod_dir / "Textures" / tex.name)

    for lang in ("cns", "cnt", "ru"):
        fdds = SRC_TEXTURES / "languages" / lang / "font.dds"
        fxml = SRC_DATA / "languages" / lang / "font_data.xml"
        if fdds.is_file():
            linker.link(fdds, dst_mod_dir / "Textures" / "languages" / lang / "font.dds")
        if fxml.is_file():
            linker.link(fxml, dst_mod_dir / "Data" / "languages" / lang / "font_data.xml")

    if default_font == "en":
        def_xml = SRC_DATA / "font_data.xml"
        def_dds = SRC_TEXTURES / "font.dds"
    else:
        def_xml = SRC_DATA / "languages" / default_font / "font_data.xml"
        def_dds = SRC_TEXTURES / "languages" / default_font / "font.dds"
    if def_xml.is_file():
        linker.link(def_xml, dst_mod_dir / "Data" / "font_data.xml")
    if def_dds.is_file():
        linker.link(def_dds, dst_mod_dir / "Textures" / "font.dds")

    dlc_banner = SRC_DLC / "Textures" / "banners_a.dds"
    if mod_label == "DLC" and dlc_banner.is_file():
        linker.link(dlc_banner, dst_mod_dir / "Textures" / "banners_a.dds")

    for snd in selected_sounds:
        linker.link(snd, dst_mod_dir / "Sounds" / snd.name)
    milu1 = SRC_SOUNDS / "milu_dead1.ogg"
    if milu1.is_file():
        linker.link(milu1, dst_mod_dir / "Sounds" / "milu_dead2.ogg")
    dlc_quest_snd = SRC_DLC / "Sounds" / "quest_cancelled2.ogg"
    if mod_label == "DLC" and dlc_quest_snd.is_file():
        linker.link(dlc_quest_snd, dst_mod_dir / "Sounds" / "quest_cancelled2.ogg")

    mod_music_names: set[str] = set()
    for trk in referenced_music:
        linker.link(trk, dst_mod_dir / "Music" / trk.name)
        mod_music_names.add(trk.name)

    src_mod_data = src_mod_dir / "Data"
    if src_mod_data.is_dir():
        for dp in sorted(src_mod_data.iterdir(), key=lambda p: p.name.lower()):
            if dp.is_file():
                linker.link(dp, dst_mod_dir / "Data" / dp.name)

    sco_count = 0
    src_sco_dir = src_mod_dir / "SceneObj"
    if src_sco_dir.is_dir():
        for sp in sorted(src_sco_dir.iterdir(), key=lambda p: p.name.lower()):
            if sp.is_file() and not sp.name.lower().endswith("_bak.sco"):
                linker.link(sp, dst_mod_dir / "SceneObj" / sp.name)
                sco_count += 1

    for extra_name in ("mb_2a.fxo", "mb_2b.fxo", "fx_configuration.h", "postFX.fx", "main.bmp"):
        src_extra = src_mod_dir / extra_name
        if not src_extra.is_file():
            src_extra = WORKSPACE / extra_name
        if src_extra.is_file():
            linker.link(src_extra, dst_mod_dir / extra_name)

    custom_troop_range: tuple[int, int] | None = (
        extract_custom_troop_range(src_mod_dir / "troops.txt") if opcode_mode != "raw" else None
    )

    copied_txt_count = 0
    opcode_stats: dict[str, Any] = {
        "mode": opcode_mode,
        "shimmed_1500": 0,
        "virtual_level_hooks": 0,
        "virtual_level_slot": SLOT_HX_VIRTUAL_LEVEL,
        "custom_troop_range": list(custom_troop_range) if custom_troop_range else None,
        "custom_troop_slot_copy_sites": 0,
        "stripped_private": 0,
        "files": {},
    }
    water_guard_patch: dict[str, Any] = {
        "enabled": False,
        "water_scene_count": 0,
        "water_ranges": [],
        "patched_scripts": {},
    }
    for tp in sorted(src_mod_dir.iterdir(), key=lambda p: p.name.lower()):
        if not tp.is_file():
            continue
        if tp.name.lower() in ("module.ini", "music.txt", "sounds.txt"):
            continue
        if tp.suffix.lower() == ".txt":
            out_txt = dst_mod_dir / tp.name
            assert_confined_to_mods(out_txt, allowed_mod_roots)
            if tp.name in BYTECODE_FILES and opcode_mode != "raw":
                # Read source bytes (byte-lossless, never utf-8+replace)
                raw = tp.read_bytes()
                new_raw, fstats = transform_bytecode_file(
                    raw, tp.name, opcode_mode, custom_troop_range=custom_troop_range
                )
                if tp.name == "scripts.txt":
                    new_raw, water_guard_patch = apply_water_scene_whitelist_to_scripts_bytes(
                        new_raw,
                        scenes_txt_path=src_mod_dir / "scenes.txt",
                        mode=opcode_mode,
                    )
                    new_raw, copied_sites = apply_custom_troop_slot_copy_to_scripts_bytes(
                        new_raw,
                        mode=opcode_mode,
                    )
                    opcode_stats["custom_troop_slot_copy_sites"] = copied_sites
                # Round-trip re-parse self-check
                passed, vdetails = verify_bytecode_file(new_raw, tp.name, opcode_mode)
                if not passed:
                    raise RuntimeError(
                        f"Opcode verification failed for {tp.name}: {vdetails}"
                    )
                if not dry_run:
                    out_txt.parent.mkdir(parents=True, exist_ok=True)
                    # Ensure target file is a fresh copy (st_nlink == 1)
                    if out_txt.exists():
                        out_txt.unlink()
                    out_txt.write_bytes(new_raw)
                opcode_stats["shimmed_1500"] += fstats.get("shimmed_1500", 0)
                opcode_stats["virtual_level_hooks"] += fstats.get("virtual_level_hooks", 0)
                opcode_stats["stripped_private"] += sum(fstats["strip"].values())
                opcode_stats["files"][tp.name] = {
                    "remap": fstats["remap"],
                    "strip": fstats["strip"],
                    "shimmed_1500": fstats.get("shimmed_1500", 0),
                    "virtual_level_hooks": fstats.get("virtual_level_hooks", 0),
                    "verify": vdetails,
                }
            elif not dry_run:
                out_txt.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(tp, out_txt)
            copied_txt_count += 1

    ini_stats = patch_module_ini(
        src_mod_dir / "module.ini",
        dst_mod_dir / "module.ini",
        module_display_name=module_display_name,
        mod_brf_stems_lower=mod_brf_stems_lower,
        allowed_mod_roots=allowed_mod_roots,
        dry_run=dry_run,
    )
    music_stats = patch_music_txt(
        src_mod_dir / "music.txt",
        dst_mod_dir / "music.txt",
        mod_music_files=mod_music_names,
        allowed_mod_roots=allowed_mod_roots,
        dry_run=dry_run,
    )
    sounds_stats = patch_sounds_txt(
        src_mod_dir / "sounds.txt",
        dst_mod_dir / "sounds.txt",
        allowed_mod_roots=allowed_mod_roots,
        dry_run=dry_run,
    )

    lang_stats = copy_and_normalize_languages(
        src_mod_dir / "languages",
        dst_mod_dir / "languages",
        known_csv_encodings=compat_meta["known_csv_encodings"],
        allowed_mod_roots=allowed_mod_roots,
        dry_run=dry_run,
    )

    glsl_stats = write_linux_glshaders(
        dst_mod_dir,
        allowed_mod_roots=allowed_mod_roots,
        dry_run=dry_run,
    )

    shader_patch_stats: dict[str, Any] = {
        "profile": shader_profile,
        "custom_glsl": glsl_stats,
        "patched_brfs": {},
    }
    if not dry_run:
        meta_path = dst_mod_dir / "shader_profile_meta.json"
        switcher_path = dst_mod_dir / "switch_shader_profile.py"
        assert_confined_to_mods(meta_path, allowed_mod_roots)
        assert_confined_to_mods(switcher_path, allowed_mod_roots)
        meta_payload = {
            "mod_label": mod_label,
            "default_profile": shader_profile,
            "hx_techniques": compat_meta["hx_techniques"],
            "instanced_shaders": compat_meta["instanced_shaders"],
            "instanced_material_brfs": compat_meta["instanced_brfs"],
        }
        meta_path.write_text(json.dumps(meta_payload, indent=2) + "\n", encoding="utf-8")
        switcher_path.write_text(SHADER_SWITCHER_SCRIPT, encoding="utf-8")
        os.chmod(switcher_path, 0o755)

        if shader_profile in ("linux_1hx", "linux_full"):
            orig_dir = dst_mod_dir / "_wse2_orig_brf"
            assert_confined_to_mods(orig_dir, allowed_mod_roots)
            orig_dir.mkdir(parents=True, exist_ok=True)
            if shader_profile == "linux_1hx":
                dst_brf = dst_mod_dir / "Resource" / "1hx_shader.brf"
                if dst_brf.is_file():
                    bak_brf = orig_dir / "1hx_shader.brf"
                    if not bak_brf.exists():
                        os.link(dst_brf, bak_brf)
                    patched_bytes, cnt = patch_shader_brf_techniques_only(
                        bak_brf.read_bytes(), HX_TECHNIQUE_FALLBACK_MAP
                    )
                    dst_brf.unlink()
                    dst_brf.write_bytes(patched_bytes)
                    shader_patch_stats["patched_brfs"]["1hx_shader.brf"] = cnt
            elif shader_profile == "linux_full":
                targets = sorted(
                    b for b in compat_meta["instanced_brfs"] if b not in ("core_shaders.brf", "core_materials.brf")
                )
                for fname in targets:
                    dst_brf = dst_mod_dir / "Resource" / fname
                    if not dst_brf.is_file():
                        continue
                    bak_brf = orig_dir / fname
                    if not bak_brf.exists():
                        os.link(dst_brf, bak_brf)
                    patched_bytes, cnt = patch_brf_bytes_length_prefixed(
                        bak_brf.read_bytes(), INSTANCED_TECHNIQUE_FALLBACK_MAP
                    )
                    if cnt > 0:
                        dst_brf.unlink()
                        dst_brf.write_bytes(patched_bytes)
                        shader_patch_stats["patched_brfs"][fname] = cnt

    self_check = run_static_self_check(dst_mod_dir, host_warband, dry_run, opcode_mode=opcode_mode)

    return {
        "mod_label": mod_label,
        "dst_dir": str(dst_mod_dir),
        "module_display_name": module_display_name,
        "counts": {
            "resource_brfs": len(brf_out_names),
            "textures_delta": len(selected_textures),
            "sounds_delta": len(selected_sounds),
            "music_tracks": len(mod_music_names),
            "scene_obj_sco": sco_count,
            "copied_txt_files": copied_txt_count + 3,
        },
        "brf_sample": brf_out_names[:15],
        "module_ini_patch": ini_stats,
        "music_txt_patch": music_stats,
        "sounds_txt_patch": sounds_stats,
        "languages_patch": lang_stats,
        "shader_patch": shader_patch_stats,
        "opcode_patch": opcode_stats,
        "water_guard_patch": water_guard_patch,
        "self_check": self_check,
    }

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--opcode-mode",
        choices=("standard", "deobf_only", "raw"),
        default="standard",
        help=(
            "Opcode transformation mode: standard (deobfuscate control-flow opcodes + strip "
            "private opcodes, default), deobf_only (deobfuscate only), raw (no transformation)"
        ),
    )
    ap.add_argument(
        "--source-dir",
        default=str(WORKSPACE),
        help="Source repository root (default: auto-detected repo root)",
    )
    ap.add_argument(
        "--warband-dir",
        default=str(DEFAULT_WARBAND_DIR),
        help="Host Mount & Blade: Warband root directory (default: $WARBAND_DIR or <WORKSPACE>/../Mount Blade Warband/game)",
    )
    ap.add_argument(
        "--target-modules-dir",
        default=None,
        help="Target Modules output directory (default: <warband-dir>/Modules)",
    )
    ap.add_argument(
        "--hsnw-name",
        default="GloriaSinica_HSNW",
        help="Target module folder name for HSNW v2.725 (default: GloriaSinica_HSNW)",
    )
    ap.add_argument(
        "--dlc-name",
        default="GloriaSinica_DLC",
        help="Target module folder name for DLC Online Mod v1048 (default: GloriaSinica_DLC)",
    )
    ap.add_argument(
        "--shader-profile",
        choices=("wse2", "linux_1hx", "linux_full"),
        default="wse2",
        help="Shader compatibility profile: wse2 (default), linux_1hx, or linux_full",
    )
    ap.add_argument(
        "--default-font",
        choices=("cns", "cnt", "en", "ru"),
        default="cns",
        help="Default font wired to <Mod>/Data/font_data.xml & Textures/font.dds (default: cns)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate sources/patches/CSVs and write warband_mod_port/build_plan_preview.json with 0 external writes",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="Allow removing and recreating existing target Mod directories",
    )
    ap.add_argument(
        "--verify-only",
        action="store_true",
        help="Run static self-check only against already-built Mod directories",
    )
    return ap.parse_args(argv)

def cleanup_empty_stray_dirs(source_root: Path, dry_run: bool = False) -> list[str]:
    removed: list[str] = []
    if dry_run:
        return removed
    for name in ("Games", "Sinica", "Han", "Xiongnu", "Wars"):
        target = source_root / name
        if not target.exists() or target.is_symlink() or not target.is_dir():
            continue
        has_any_file = any(p.is_file() for p in target.rglob("*"))
        if has_any_file:
            continue
        for sub in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if sub.is_dir():
                try:
                    sub.rmdir()
                except OSError:
                    pass
        try:
            target.rmdir()
            removed.append(name)
        except OSError:
            pass
    return removed


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    source_root = Path(args.source_dir).expanduser().resolve()
    cleanup_empty_stray_dirs(source_root, dry_run=args.dry_run)
    if source_root != WORKSPACE.resolve():
        global SRC_COMMONRES, SRC_DATA, SRC_TEXTURES, SRC_SOUNDS, SRC_MUSIC, SRC_HSNW, SRC_DLC
        SRC_COMMONRES = source_root / "CommonRes"
        SRC_DATA = source_root / "Data"
        SRC_TEXTURES = source_root / "Textures"
        SRC_SOUNDS = source_root / "Sounds"
        SRC_MUSIC = source_root / "music"
        SRC_HSNW = source_root / "Modules" / "GloriaSinica Han Xiongnu Wars"
        SRC_DLC = source_root / "Modules" / "DLC Online Mod"

    host_warband = Path(args.warband_dir).expanduser().resolve()
    modules_dir = (
        Path(args.target_modules_dir).expanduser().resolve()
        if args.target_modules_dir
        else (host_warband / "Modules")
    )
    hsnw_dst = modules_dir / args.hsnw_name
    dlc_dst = modules_dir / args.dlc_name
    allowed_roots = (hsnw_dst, dlc_dst)

    if args.verify_only:
        hsnw_chk = run_static_self_check(hsnw_dst, host_warband, dry_run=False, opcode_mode=args.opcode_mode)
        dlc_chk = run_static_self_check(dlc_dst, host_warband, dry_run=False, opcode_mode=args.opcode_mode)
        out = {"verify_only": True, "HSNW": hsnw_chk, "DLC": dlc_chk}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if (hsnw_chk.get("passed") and dlc_chk.get("passed")) else 2

    compat_meta = load_compat_metadata()
    selected_brfs, skipped_brfs = select_mod_brfs()
    selected_textures, skipped_textures = select_filtered_files(
        SRC_TEXTURES, {"readme.txt"}
    )
    selected_sounds, skipped_sounds = select_filtered_files(
        SRC_SOUNDS, SKIP_SOUNDS_LOWER
    )
    referenced_music, skipped_music = select_filtered_files(
        SRC_MUSIC, SKIP_MUSIC_LOWER, skip_suffixes=(".wav",)
    )

    linker = AssetLinker(dry_run=args.dry_run, allowed_mod_roots=allowed_roots)

    hsnw_report = build_single_mod(
        mod_label="HSNW",
        src_mod_dir=SRC_HSNW,
        dst_mod_dir=hsnw_dst,
        module_display_name="Han Xiongnu wars",
        host_warband=host_warband,
        selected_brfs=selected_brfs,
        selected_textures=selected_textures,
        selected_sounds=selected_sounds,
        referenced_music=referenced_music,
        default_font=args.default_font,
        shader_profile=args.shader_profile,
        compat_meta=compat_meta,
        allowed_mod_roots=allowed_roots,
        linker=linker,
        dry_run=args.dry_run,
        force=args.force,
        opcode_mode=args.opcode_mode,
    )

    dlc_report = build_single_mod(
        mod_label="DLC",
        src_mod_dir=SRC_DLC,
        dst_mod_dir=dlc_dst,
        module_display_name="Han Xiongnu wars DLC",
        host_warband=host_warband,
        selected_brfs=selected_brfs,
        selected_textures=selected_textures,
        selected_sounds=selected_sounds,
        referenced_music=referenced_music,
        default_font=args.default_font,
        shader_profile=args.shader_profile,
        compat_meta=compat_meta,
        allowed_mod_roots=allowed_roots,
        linker=linker,
        dry_run=args.dry_run,
        force=args.force,
        opcode_mode=args.opcode_mode,
    )

    selected_brf_out_names = {
        BRF_RENAME_MAP_LOWER.get(p.name.lower(), p.name) for p in selected_brfs
    }
    case_mismatches: list[dict[str, str]] = []
    for label, s_dir in (("HSNW", SRC_HSNW), ("DLC", SRC_DLC)):
        ini_file = s_dir / "module.ini"
        if ini_file.is_file():
            for line in ini_file.read_text(encoding="utf-8-sig").splitlines():
                m = LOAD_RES_RE.match(line)
                if not m:
                    continue
                _, _d, res_name, _ = m.groups()
                norm_name = "pilot_testtree" if res_name.lower() == "pilot_testtree" else res_name
                if norm_name.lower() in {Path(n).stem.lower() for n in selected_brf_out_names}:
                    if f"{norm_name}.brf" not in selected_brf_out_names:
                        case_mismatches.append({"mod": label, "ini_resource": res_name})

    full_report = {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": args.dry_run,
        "source_dir": str(source_root),
        "warband_dir": str(host_warband),
        "target_modules_dir": str(modules_dir),
        "opcode_mode": args.opcode_mode,
        "shader_profile": args.shader_profile,
        "default_font": args.default_font,
        "compat_metadata": compat_meta,
        "selection_summary": {
            "selected_brf_count": len(selected_brfs),
            "skipped_brf_count": len(skipped_brfs),
            "selected_textures_count": len(selected_textures),
            "skipped_textures_count": len(skipped_textures),
            "selected_sounds_count": len(selected_sounds),
            "skipped_sounds_count": len(skipped_sounds),
            "selected_music_count": len(referenced_music),
            "skipped_music_count": len(skipped_music),
            "case_mismatches": case_mismatches,
        },
        "linker_stats": dict(linker.stats),
        "mods": {
            "HSNW": hsnw_report,
            "DLC": dlc_report,
        },
    }

    # In --dry-run mode, ensure DEFAULT_DRY_RUN_JSON is written inside PORT_DIR
    if args.dry_run:
        DEFAULT_DRY_RUN_JSON.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_DRY_RUN_JSON.write_text(
            json.dumps(full_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        out_report_path = DEFAULT_DRY_RUN_JSON
    else:
        DEFAULT_BUILD_REPORT.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_BUILD_REPORT.write_text(
            json.dumps(full_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        out_report_path = DEFAULT_BUILD_REPORT

    mode_str = "DRY-RUN" if args.dry_run else "BUILD"
    print(f"=== Route 2 Dual-Mod {mode_str} Summary ===")
    print(f"Source: {source_root} | Target Modules: {modules_dir} | Profile: {args.shader_profile}")
    print(
        f"Selected assets: BRF={len(selected_brfs)} (skipped {len(skipped_brfs)}), "
        f"Textures={len(selected_textures)}, Sounds={len(selected_sounds)}, Music={len(referenced_music)}"
    )
    print(f"Linker stats: {dict(linker.stats)}")
    for label, mr in (("HSNW", hsnw_report), ("DLC", dlc_report)):
        sc = mr["self_check"]
        sc_str = "DRY-RUN" if sc.get("skipped_due_to_dry_run") else ("PASS" if sc.get("passed") else "FAIL")
        print(
            f"[{label}] -> {mr['dst_dir']} | "
            f"ini(mod_res={mr['module_ini_patch']['converted_to_load_mod_resource']}, "
            f"core_shaders_std={mr['module_ini_patch']['core_shaders_kept_load_resource']}, "
            f"dedup={len(mr['module_ini_patch']['deduplicated_lines'])}) | "
            f"music_fixes={mr['music_txt_patch']['changes_count']} | "
            f"sound_fixes={mr['sounds_txt_patch']['changes_count']} | "
            f"csv_transcoded={len(mr['languages_patch']['transcoded'])}, "
            f"bom_stripped={mr['languages_patch']['bom_stripped']} | "
            f"self_check={sc_str}"
        )
    print(f"Report written to: {out_report_path.relative_to(WORKSPACE) if out_report_path.is_relative_to(WORKSPACE) else out_report_path}")

    if case_mismatches:
        print(f"ERROR: Found {len(case_mismatches)} BRF case mismatches.", file=sys.stderr)
        return 2

    if not args.dry_run:
        if not (hsnw_report["self_check"].get("passed") and dlc_report["self_check"].get("passed")):
            print("WARNING: Static self-check reported issues; inspect the JSON report.", file=sys.stderr)
            return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
