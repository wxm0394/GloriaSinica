# -*- coding: utf-8 -*-
"""Hard build validation suite for GloriaSinica_HSNW module_system/."""
from __future__ import annotations

from pathlib import Path
from typing import Any

STAGE1_OUTPUTS = (
    "variables.txt",
    "strings.txt",
    "skills.txt",
    "music.txt",
    "actions.txt",
    "meshes.txt",
    "sounds.txt",
    "particle_systems.txt",
    "skins.txt",
    "map_icons.txt",
    "factions.txt",
    "scenes.txt",
    "troops.txt",
    "party_templates.txt",
    "parties.txt",
    "quests.txt",
    "info_pages.txt",
    "postfx.txt",
)

STAGE2_OUTPUTS = (
    "item_kinds1.txt",
    "scene_props.txt",
    "tableau_materials.txt",
    "presentations.txt",
    "scripts.txt",
    "mission_templates.txt",
    "menus.txt",
    "triggers.txt",
    "simple_triggers.txt",
    "conversation.txt",
    "quick_strings.txt",
    "dialog_states.txt",
)

# Historical HSNW scripts whose original bytecode ends with 1 unclosed try_begin (depth == 1)
UNCLOSED_TAIL_ALLOWLIST = {
    "agent_underwater_check": 1,
    "init_town_walkers": 1,
}

BLOCK_OPEN_OPS = {4, 6, 7, 11, 12, 16, 17}  # try_begin, try_for_*
BASE_MASK = 0x0FFFFFFF


def _check_block_balance(name: str, stmts: list[Any], errors: list[str]) -> None:
    depth = 0
    for idx, st in enumerate(stmts):
        raw_op = st[0] if isinstance(st, (list, tuple)) else st
        if not isinstance(raw_op, int):
            continue
        base = raw_op & BASE_MASK
        if base in BLOCK_OPEN_OPS:
            depth += 1
        elif base == 5:  # else_try
            if depth <= 0:
                errors.append(f"Block balance error in {name} stmt[{idx}]: else_try at depth {depth}")
        elif base == 3:  # try_end
            depth -= 1
            if depth < 0:
                errors.append(f"Block balance error in {name} stmt[{idx}]: negative depth {depth}")
                return
    expected = UNCLOSED_TAIL_ALLOWLIST.get(name, 0)
    if depth != expected:
        errors.append(f"Block balance error in {name}: final depth={depth} (expected {expected})")


def run_build_validations(ms_dir: Path, export_path: Path, stage1_only: bool = False) -> dict[str, Any]:
    errors: list[str] = []

    expected_outputs = STAGE1_OUTPUTS if stage1_only else (STAGE1_OUTPUTS + STAGE2_OUTPUTS)
    for fn in expected_outputs:
        p = export_path / fn
        if not p.is_file() or p.stat().st_size == 0:
            errors.append(f"Missing or empty compiled output: {p}")

    import module_constants
    if getattr(module_constants, "slot_hx_virtual_level", None) != 790:
        errors.append("module_constants.slot_hx_virtual_level must be 790")

    if not stage1_only:
        import module_scripts

        script_names = set()
        for sc in module_scripts.scripts:
            sname = sc[0]
            script_names.add(sname)
            stmts = sc[1] if isinstance(sc[1], list) else sc[2]
            _check_block_balance(sname, stmts, errors)

        for req_script in ("dive_soldier", "dive_player", "agent_underwater_check"):
            if req_script not in script_names:
                errors.append(f"Missing required water-guard target script: {req_script}")

    if errors:
        for e in errors[:25]:
            print(f"[VALIDATION ERROR] {e}")
        if len(errors) > 25:
            print(f"[VALIDATION ERROR] ... and {len(errors) - 25} more errors")
        raise SystemExit(1)

    print(f"[validation] PASS ({'stage1' if stage1_only else 'full'}): {len(expected_outputs)} outputs verified.")
    return {"ok": True, "checked_outputs": len(expected_outputs)}
