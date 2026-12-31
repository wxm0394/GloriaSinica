#!/usr/bin/env python3
"""Temporary analysis script: validate opcode parsers against baseline numbers."""
import re
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
PRIVATE = {617, 1032, 1102, 1497, 1498, 1499, 1500, 2502}
REMAP = {6: 12, 7: 11, 11: 6, 12: 7}


def tokenize(raw: bytes):
    """Return list of (start, end, text) token spans."""
    return list(re.finditer(rb"\S+", raw))


def parse_block(toks, start):
    """Parse a statement block: num_ops + statements. Returns (statements, next_index)."""
    num_ops = int(toks[start].group())
    idx = start + 1
    stmts = []
    for _ in range(num_ops):
        op = int(toks[idx].group())
        idx += 1
        argc = int(toks[idx].group())
        idx += 1
        idx += argc
        stmts.append(op)
    return stmts, idx


def parse_scripts(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 1  # name
        idx += 1  # -1
        stmts, idx = parse_block(toks, idx)
        blocks.append(stmts)
    return blocks, idx


def parse_mission_templates(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 4  # header
        idx += 1  # desc
        num_spawn = int(toks[idx].group())
        idx += 1
        for _ in range(num_spawn):
            num_override_items = int(toks[idx + 5].group())
            idx += 6 + num_override_items
        num_trig = int(toks[idx].group())
        idx += 1
        for _ in range(num_trig):
            idx += 3  # intervals
            stmts, idx = parse_block(toks, idx)  # cond
            blocks.append(stmts)
            stmts, idx = parse_block(toks, idx)  # conseq
            blocks.append(stmts)
    return blocks, idx


def parse_triggers(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 3  # intervals
        stmts, idx = parse_block(toks, idx)  # cond
        blocks.append(stmts)
        stmts, idx = parse_block(toks, idx)  # conseq
        blocks.append(stmts)
    return blocks, idx


def parse_simple_triggers(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 1  # interval
        stmts, idx = parse_block(toks, idx)  # conseq
        blocks.append(stmts)
    return blocks, idx


def parse_menus(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 4  # menu header
        stmts, idx = parse_block(toks, idx)  # cond
        blocks.append(stmts)
        num_choices = int(toks[idx].group())
        idx += 1
        for _ in range(num_choices):
            idx += 1  # mno_id
            stmts, idx = parse_block(toks, idx)  # choice cond
            blocks.append(stmts)
            idx += 1  # text
            stmts, idx = parse_block(toks, idx)  # choice conseq
            blocks.append(stmts)
            idx += 1  # door_name
    return blocks, idx


def parse_conversation(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 3  # header
        stmts, idx = parse_block(toks, idx)  # cond
        blocks.append(stmts)
        idx += 1  # text
        idx += 1  # end_state
        stmts, idx = parse_block(toks, idx)  # conseq
        blocks.append(stmts)
        idx += 1  # voiceover
    return blocks, idx


def parse_presentations(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        num_trig = int(toks[idx + 3].group())
        idx += 4  # header
        for _ in range(num_trig):
            idx += 1  # interval
            stmts, idx = parse_block(toks, idx)
            blocks.append(stmts)
    return blocks, idx


def parse_item_kinds(raw: bytes):
    """Line-based parser for item_kinds1.txt (has empty lines between items).
    Structure per item:
      <item line> (variable tokens)
      <some_flag> (1 token, integer)
      [if some_flag > 0] <some_flag values> (some_flag tokens)
      <num_triggers> (1 token)
      <trigger 1> (interval num_ops op1 argc args...)
      <trigger 2> ...
      <empty line>
    """
    blocks = []
    lines = raw.split(b"\n")
    # line 0: itemsfile version 3, line 1: count
    i = 2
    while i < len(lines):
        # Skip empty lines
        while i < len(lines) and not list(re.finditer(rb"\S+", lines[i])):
            i += 1
        if i >= len(lines):
            break
        # Item line (variable structure, we don't parse internals)
        i += 1
        # some_flag line (integer)
        while i < len(lines) and not list(re.finditer(rb"\S+", lines[i])):
            i += 1
        if i >= len(lines):
            break
        some_flag = int(lines[i].strip())
        i += 1  # skip some_flag
        # If some_flag > 0, skip the some_flag values line
        if some_flag > 0:
            while i < len(lines) and not list(re.finditer(rb"\S+", lines[i])):
                i += 1
            if i >= len(lines):
                break
            i += 1  # skip some_flag values line
        # num_triggers on next non-empty line
        while i < len(lines) and not list(re.finditer(rb"\S+", lines[i])):
            i += 1
        if i >= len(lines):
            break
        num_trig = int(lines[i].strip())
        i += 1
        for _ in range(num_trig):
            # trigger: interval + statement block (all on one line)
            while i < len(lines) and not list(re.finditer(rb"\S+", lines[i])):
                i += 1
            if i >= len(lines):
                break
            trig_toks = list(re.finditer(rb"\S+", lines[i]))
            # Trigger format: interval num_ops op1 argc args...
            # If only interval token present, num_ops = 0
            if len(trig_toks) <= 1:
                # No statement block
                i += 1
                continue
            # Skip interval (token 0), parse_block expects num_ops at start
            stmts, _ = parse_block(trig_toks, 1)
            blocks.append(stmts)
            i += 1
    return blocks


def parse_scene_props(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        num_trig = int(toks[idx + 5].group())
        idx += 6  # header
        for _ in range(num_trig):
            idx += 1  # interval
            stmts, idx = parse_block(toks, idx)
            blocks.append(stmts)
    return blocks, idx


def parse_tableau(toks, start):
    blocks = []
    idx = start
    while idx < len(toks):
        idx += 9  # header
        stmts, idx = parse_block(toks, idx)
        blocks.append(stmts)
    return blocks, idx


def analyze(mod_dir):
    totals = {"remap": {6: 0, 7: 0, 11: 0, 12: 0}, "strip": {k: 0 for k in PRIVATE}}
    for fname in PARSERS:
        p = mod_dir / fname
        if not p.is_file():
            continue
        raw = p.read_bytes()
        toks = list(re.finditer(rb"\S+", raw))
        if fname == "item_kinds1.txt":
            blocks = parse_item_kinds(raw)
        else:
            parser, header_tokens = PARSERS[fname]
            blocks, idx = parser(toks, header_tokens)
            if idx != len(toks):
                print(f"  WARN {fname}: consumed {idx}/{len(toks)} tokens")
        for stmts in blocks:
            for op in stmts:
                base = op & 0x0FFFFFFF
                if base in REMAP:
                    totals["remap"][base] += 1
                if base in PRIVATE:
                    totals["strip"][base] += 1
    return totals


PARSERS = {
    "scripts.txt": (parse_scripts, 4),
    "mission_templates.txt": (parse_mission_templates, 4),
    "triggers.txt": (parse_triggers, 4),
    "simple_triggers.txt": (parse_simple_triggers, 4),
    "menus.txt": (parse_menus, 4),
    "conversation.txt": (parse_conversation, 4),
    "presentations.txt": (parse_presentations, 4),
    "item_kinds1.txt": (None, 4),
    "scene_props.txt": (parse_scene_props, 4),
    "tableau_materials.txt": (parse_tableau, 1),
}


for label, d in (("HSNW", WORKSPACE / "Modules" / "GloriaSinica Han Xiongnu Wars"),
                 ("DLC", WORKSPACE / "Modules" / "DLC Online Mod")):
    t = analyze(d)
    print(f"=== {label} ===")
    print("  remap 6->12:", t["remap"][6], " 7->11:", t["remap"][7],
          " 11->6:", t["remap"][11], " 12->7:", t["remap"][12])
    print("  strip:", {k: v for k, v in t["strip"].items() if v})
    print("  strip total:", sum(t["strip"].values()))
