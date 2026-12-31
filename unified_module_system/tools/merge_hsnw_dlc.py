#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic symbolic merger: hsnw_module_system (v2.725) + dlc_module_system (v1048)
-> unified_module_system/module_system/.

Strictly read-only on hsnw_module_system/, dlc_module_system/, and Modules/.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent
HSNW_MS = WORKSPACE / "hsnw_module_system" / "module_system"
DLC_MS = WORKSPACE / "dlc_module_system" / "module_system"
UNI_MS = UNI_ROOT / "module_system"
SEMANTICS_DIR = UNI_ROOT / "semantics"

BYTECODE_MODULES = (
    "module_scripts.py",
    "module_mission_templates.py",
    "module_presentations.py",
    "module_game_menus.py",
    "module_triggers.py",
    "module_simple_triggers.py",
    "module_dialogs.py",
    "module_items.py",
    "module_scene_props.py",
    "module_tableau_materials.py",
)

UNIFIED_PRESERVED_ENTRIES = ("process_all.py", "module_info.py", "core")


def _find_entry_index(entries: list[tuple[str, str]], target_id: str, label: str) -> int:
    for i, (k, _) in enumerate(entries):
        if k == target_id:
            return i
    raise RuntimeError(f"Could not locate required anchor {target_id!r} in {label}")

# ---------------------------------------------------------------------------
# Entry parsers (preserve exact decompiled Python source text per entry)
# ---------------------------------------------------------------------------

def _split_top_level_entries(
    path: Path, open_chars: tuple[str, ...]
) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """Split a module_*.py file into (header_lines, [(entry_id, entry_block_text), ...], footer_lines)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    header: list[str] = []
    entries: list[tuple[str, str]] = []
    footer: list[str] = []

    in_list = False
    cur_id: str | None = None
    cur_lines: list[str] = []
    after_list = False

    prefixes = tuple(f"  {c}'" for c in open_chars) + tuple(f'  {c}"' for c in open_chars)

    for ln in lines:
        if not in_list and not after_list:
            header.append(ln)
            if ln.endswith("= ["):
                in_list = True
            continue
        if after_list:
            footer.append(ln)
            continue
        if ln == "]":
            if cur_id is not None:
                entries.append((cur_id, "\n".join(cur_lines)))
                cur_id = None
                cur_lines = []
            footer.append(ln)
            after_list = True
            continue
        if ln.startswith(prefixes):
            if cur_id is not None:
                entries.append((cur_id, "\n".join(cur_lines)))
            q = ln[3]
            end_q = ln.find(q, 4)
            cur_id = ln[4:end_q]
            cur_lines = [ln]
        elif cur_id is not None:
            cur_lines.append(ln)
        else:
            header.append(ln)

    return header, entries, footer


def _write_entries(
    dst: Path, header: list[str], entries: list[tuple[str, str]], footer: list[str]
) -> None:
    out_lines = list(header)
    for _, block in entries:
        out_lines.append(block)
    out_lines.extend(footer)
    dst.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Arbitration rules
# ---------------------------------------------------------------------------

# DLC-only playable MP troops that MUST be inside [trp_swadian_crossbowman_multiplayer .. trp_multiplayer_end)
DLC_PLAYABLE_MP_TROOPS = {
    "swadian_archer_multiplayer",
    "swadian_halberdier_multiplayer",
    "chu_crossbowman_multiplayer",
    "chu_archer_multiplayer",
    "chu_infantry_multiplayer",
    "chu_man_at_arms_multiplayer",
}

# Shared MP troops where DLC v1048 wins
DLC_SHARED_MP_TROOPS = {
    "mp_stenemy_end",
    "swadian_crossbowman_multiplayer",
    "swadian_crossbowman_multiplayer_ai",
    "swadian_infantry_multiplayer",
    "swadian_infantry_multiplayer_ai",
    "swadian_man_at_arms_multiplayer",
    "swadian_man_at_arms_multiplayer_ai",
    "vaegir_archer_multiplayer",
    "vaegir_archer_multiplayer_ai",
    "vaegir_horseman_multiplayer",
    "vaegir_horseman_multiplayer_ai",
    "vaegir_spearman_multiplayer",
    "vaegir_spearman_multiplayer_ai",
}

# Shared MP items where DLC v1048 wins
DLC_SHARED_MP_ITEMS = {
    "mp_chanyu_s_penetration",
    "mp_daxia_longque",
    "mp_taishan_baohuan",
}

# Shared MP scene_props where DLC v1048 wins
DLC_SHARED_MP_SCENE_PROPS = {
    "mp_ammo_basket",
    "mp_bed_recovery",
    "mp_chest_player_own",
    "mp_drop_bonus_chest",
    "mp_quest_chest",
    "mp_shitou_chuan",
    "mp_transfer",
    "multiplayer_coop_item_drop",
}

# Shared MP mission_templates where DLC v1048 wins
DLC_SHARED_MP_MTS = {
    "fight_for_resourses",
    "hx_multiplayer_01",
    "multiplayer_bt",
    "multiplayer_ccoop",
    "multiplayer_cf",
    "multiplayer_dm",
    "multiplayer_duel",
    "multiplayer_fd",
    "multiplayer_hq",
    "multiplayer_sg",
    "multiplayer_tdm",
}

# Shared MP presentations where DLC v1048 wins
DLC_SHARED_MP_PRSNTS = {
    "chat_box_common",
    "game_multiplayer_admin_panel",
    "hx_mp_quest_panel",
    "hx_multiplayer_welcome_message",
    "hx_show_agent_name_mp",
    "mp_choose_action",
    "mp_escape_menu",
    "mp_ffr_flag_projection_display",
    "mp_hx_sprint",
    "mp_info_menu",
    "mp_stats_chart_common",
    "mp_team_maker",
    "mp_team_select",
    "mp_troop_select",
    "multiplayer_flag_projection_display_bt",
    "multiplayer_item_select",
    "multiplayer_message_1",
    "multiplayer_respawn_time_counter",
    "multiplayer_round_time_counter",
    "multiplayer_show_factions_list",
    "multiplayer_show_maps_list",
    "multiplayer_show_number_of_bots_list",
    "multiplayer_show_players_list",
    "multiplayer_stats_chart",
    "multiplayer_stats_chart_deathmatch",
    "multiplayer_team_score_display",
    "player_trade",
    "player_view_own_state",
    "preset_message_hx",
    "show_own_inventory",
}

# Shared scripts where DLC v1048 wins (pure MP / MP server / MP UI / MP gameplay)
DLC_SHARED_MP_SCRIPTS = {
    "add_kill_death_counts",
    "agent_equip_armor",
    "agent_supplement_ammo",
    "agent_unequip_armor",
    "calculate_flag_move_time",
    "calculate_new_death_waiting_time_at_death_mod",
    "cf_coop_give_item_to_assigned_group_member",
    "cf_get_trigger_obj_id",
    "cf_item_durability",
    "cf_mp_player_control_ship",
    "cf_multiplayer_is_item_default_for_troop",
    "cf_multiplayer_upgrade_companion_equipment",
    "cf_presentations_active",
    "cf_skillpoint_text_change",
    "cf_use_own_inventory",
    "cf_view_merchant_inventory",
    "change_armor",
    "game_get_item_extra_text",
    "game_get_multiplayer_server_option_for_mission_template",
    "game_get_scene_name",
    "game_get_use_string",
    "game_multiplayer_get_game_type_mission_template",
    "game_multiplayer_server_option_for_mission_template_to_string",
    "game_quick_start",
    "game_receive_network_message",
    "get_player_curitem_number",
    "get_player_item_sell_value",
    "get_player_max_en",
    "get_player_max_hp",
    "get_player_repair_cost",
    "get_player_spatk_param",
    "get_player_upgrade_exp_mp",
    "get_spatk_curlv_param",
    "hx_player_joined",
    "mp_agent_spawn",
    "mp_on_agent_killed",
    "mp_player_add_equipment",
    "mp_remove_escort_caravan",
    "mp_scene_add_agents",
    "mp_task_text",
    "mp_update_bgm",
    "multiplayer_buy_agent_equipment",
    "multiplayer_ccoop_calculate_round_duration",
    "multiplayer_ccoop_prepare_spawn_wave",
    "multiplayer_ccoop_spawn_player_and_bots",
    "multiplayer_ccoop_spawn_wave",
    "multiplayer_change_leader_of_bot",
    "multiplayer_clear_player_selected_items",
    "multiplayer_display_available_items_for_troop_and_item_classes",
    "multiplayer_fill_available_factions_combo_button",
    "multiplayer_fill_map_game_types",
    "multiplayer_find_bot_troop_and_group_for_spawn",
    "multiplayer_find_player_leader_for_bot",
    "multiplayer_get_item_value_for_troop",
    "multiplayer_get_mission_template_game_type",
    "multiplayer_get_previous_item_for_item_and_troop",
    "multiplayer_send_initial_information",
    "multiplayer_send_item_selections",
    "multiplayer_server_on_agent_killed_or_wounded_common",
    "multipleshots_trigger_mp",
    "player_adjust_jungong",
    "player_agent_adjust_equ",
    "player_call_horse",
    "player_do_task",
    "player_get_exp_mp",
    "player_getitem_mp",
    "player_manage_inventory",
    "player_repair_equipment",
    "player_spattack",
    "player_take_task_1",
    "powerful_throw_trigger_mp",
    "preset_message",
    "record_my_player_status",
    "record_players_status",
    "remove_player_item",
    "scene_enemy_init_mp",
    "set_agent_warning",
    "set_player_gold",
    "tick_patrol_soldiers_mp",
    "troop_agent_adjust_equ",
    "troop_agent_adjust_equ_2",
    "use_item",
}


# ---------------------------------------------------------------------------
# Water-guard recomputation on merged module_scenes.py
# ---------------------------------------------------------------------------

def _extract_water_scene_ranges_from_py(scenes_entries: list[tuple[str, str]]) -> list[tuple[int, int, str, str]]:
    """Parse water_level > -50.0 from merged module_scenes.py entries and merge into contiguous ranges."""
    water_indices: list[int] = []
    names = [sid for sid, _ in scenes_entries]
    # Entry format: ('id', flags, 'mesh', 'body', (x1, y1), (x2, y2), water_level, 'terrain', ...)
    wl_re = re.compile(r"\),\s*\([^)]+\),\s*([+-]?\d+(?:\.\d+)?)\s*,")
    for idx, (sid, block) in enumerate(scenes_entries):
        m = wl_re.search(block)
        if not m:
            continue
        wl = float(m.group(1))
        if wl > -50.0:
            if sid.endswith("_center"):
                raise RuntimeError(f"Dry-land town center unexpectedly matched water_level > -50: {sid} ({wl})")
            water_indices.append(idx)

    ranges: list[tuple[int, int, str, str]] = []
    for idx in water_indices:
        if ranges and idx == ranges[-1][1]:
            lo, _, lo_name, _ = ranges[-1]
            hi = idx + 1
            hi_name = names[hi] if hi < len(names) else f"END_{hi}"
            ranges[-1] = (lo, hi, lo_name, hi_name)
        else:
            hi = idx + 1
            hi_name = names[hi] if hi < len(names) else f"END_{hi}"
            ranges.append((idx, hi, names[idx], hi_name))
    return ranges


def _rebuild_water_guard_in_script_block(
    script_name: str, block: str, water_ranges: list[tuple[int, int, str, str]]
) -> str:
    """Replace existing store_current_scene water-guard block in dive_soldier/dive_player/agent_underwater_check
    with the recomputed ranges from merged module_scenes.py."""
    lines = block.splitlines()
    # Find the `(store_current_scene, ':lvar_N'),` line
    scs_idx = None
    lvar = None
    indent = ""
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)\(store_current_scene,\s*'(:lvar_\d+)'\),$", ln)
        if m:
            scs_idx = i
            indent = m.group(1)
            lvar = m.group(2)
            break
    if scs_idx is None or lvar is None:
        raise RuntimeError(f"Could not find store_current_scene water guard in {script_name}")

    # Find end of the consecutive (this_or_next|)?(eq|is_between), ':lvar_N', ... chain
    end_idx = scs_idx + 1
    while end_idx < len(lines):
        ln = lines[end_idx]
        if re.match(
            rf"^\s*\((?:this_or_next\|)?(?:eq|is_between),\s*'{re.escape(lvar)}',",
            ln,
        ):
            end_idx += 1
        else:
            break

    # Build new guard statements using symbolic 'scn_*' names
    guard_lines = [f"{indent}(store_current_scene, '{lvar}'),"]
    for r_i, (lo, hi, lo_name, hi_name) in enumerate(water_ranges):
        is_last = r_i == len(water_ranges) - 1
        prefix = "" if is_last else "this_or_next|"
        if hi - lo == 1:
            guard_lines.append(f"{indent}({prefix}eq, '{lvar}', 'scn_{lo_name}'),")
        else:
            if hi_name.startswith("END_"):
                # Last scene in table: use ge
                guard_lines.append(f"{indent}({prefix}ge, '{lvar}', 'scn_{lo_name}'),")
            else:
                guard_lines.append(
                    f"{indent}({prefix}is_between, '{lvar}', 'scn_{lo_name}', 'scn_{hi_name}'),"
                )

    new_lines = lines[:scs_idx] + guard_lines + lines[end_idx:]
    return "\n".join(new_lines)


def _replace_exact_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    if cnt != 1:
        raise RuntimeError(f"Expected exactly 1 occurrence for [{label}], got {cnt}")
    return text.replace(old, new, 1)


def _patch_monan_2736(name: str, block: str) -> str:
    """Apply official HSNW 2.725 -> 2.736 mission_templates updates to monan2/monan3/monan4."""
    if name == "monan2":
        block = _replace_exact_once(
            block,
            "        (spawn_agent, 'trp_xiongnu_zishenqisheshou'),\n"
            "        (agent_get_horse, ':lvar_4', reg0),\n"
            "        (agent_set_no_death_knock_down_only, reg0, 1),\n",
            "        (spawn_agent, 'trp_xiongnu_zishenqisheshou'),\n"
            "        (agent_get_horse, ':lvar_4', reg0),\n"
            "        (agent_set_no_death_knock_down_only, reg0, 1),\n"
            "        (agent_set_speed_modifier, reg0, 200),\n",
            "monan2_pursuer_speed",
        )
        block = _replace_exact_once(
            block,
            "        (spawn_horse, 'itm_steppe_horse'),\n"
            "        (agent_set_no_death_knock_down_only, reg0, 1),\n",
            "        (spawn_horse, 'itm_steppe_horse'),\n"
            "        (agent_set_no_death_knock_down_only, reg0, 1),\n"
            "        (agent_set_speed_modifier, reg0, 200),\n",
            "monan2_horse_speed",
        )
    elif name == "monan3":
        block = _replace_exact_once(
            block,
            "            (agent_slot_eq, ':lvar_2', 651, 8),\n"
            "            (agent_set_scripted_destination, ':lvar_2', 5),\n",
            "            (agent_slot_eq, ':lvar_2', 651, 8),\n"
            "            (agent_set_scripted_destination, ':lvar_2', 5),\n"
            "            (agent_set_speed_modifier, ':lvar_2', 150),\n",
            "monan3_retreat_speed",
        )
    elif name == "monan4":
        block = _replace_exact_once(
            block,
            "      (5.0, 0.0, 0.0, [], [\n"
            "        (assign, ':lvar_0', 0),\n"
            "        (try_for_agents, ':lvar_1'),\n"
            "          (agent_is_human, ':lvar_1'),\n"
            "          (agent_is_alive, ':lvar_1'),\n"
            "          (agent_is_non_player, ':lvar_1'),\n"
            "          (agent_slot_eq, ':lvar_1', 651, 16),\n"
            "          (val_add, ':lvar_0', 1),\n"
            "        (try_end),",
            "      (5.0, 0.0, 0.0, [], [\n"
            "        (assign, reg38, '$mission_jindu'),\n"
            "        (assign, ':lvar_0', 0),\n"
            "        (try_for_agents, ':lvar_1'),\n"
            "          (agent_is_human, ':lvar_1'),\n"
            "          (agent_is_alive, ':lvar_1'),\n"
            "          (agent_is_non_player, ':lvar_1'),\n"
            "          (agent_slot_eq, ':lvar_1', 651, 16),\n"
            "          (val_add, ':lvar_0', 1),\n"
            "          (ge, '$mission_jindu', 129),\n"
            "          (agent_set_damage_modifier, ':lvar_1', 130),\n"
            "          (agent_set_ranged_damage_modifier, ':lvar_1', 130),\n"
            "        (try_end),",
            "monan4_role16_damage_boost",
        )
        block = _replace_exact_once(
            block,
            "          (eq, ':lvar_3', -1),\n"
            "        (try_end),\n"
            "      ]),\n"
            "      (1.0, 0.0, 0.0, [\n"
            "        (ge, '$mission_jindu', 100),",
            "          (eq, ':lvar_3', -1),\n"
            "        (try_end),\n"
            "      ]),\n"
            "      (ti_on_agent_hit, 0.0, 0.0, [\n"
            "        (ge, '$mission_jindu', 130),\n"
            "      ], [\n"
            "        (store_trigger_param_1, ':lvar_0'),\n"
            "        (store_trigger_param_3, ':lvar_1'),\n"
            "        (get_player_agent_no, ':lvar_2'),\n"
            "        (eq, ':lvar_0', ':lvar_2'),\n"
            "        (val_mul, ':lvar_1', 10),\n"
            "        (set_trigger_result, ':lvar_1'),\n"
            "      ]),\n"
            "      (1.0, 0.0, 0.0, [\n"
            "        (ge, '$mission_jindu', 100),",
            "monan4_player_hit_x10_trigger",
        )
        block = _replace_exact_once(
            block,
            "            (get_distance_between_positions, ':lvar_2', 1, 2),\n"
            "            (neg|gt, ':lvar_2', 800),\n"
            "            (agent_fade_out, ':lvar_0'),\n",
            "            (get_distance_between_positions, ':lvar_2', 1, 2),\n"
            "            (neg|gt, ':lvar_2', 800),\n"
            "            (agent_fade_out, ':lvar_0'),\n"
            "            (eq, '$mission_jindu', 117),\n"
            "            (agent_set_speed_modifier, ':lvar_0', 150),\n",
            "monan4_role28_retreat_speed",
        )
    return block


_SLOT_OP_RE = re.compile(
    r"^(\s*\()((?:[a-z_]+\|)*)(troop|party_template|party|faction|scene_prop|scene|agent|quest|item|player|team)_(get_slot|set_slot|slot_eq|slot_ge)(\s*,)([^()\n]+)(\),?\s*)$"
)


def _apply_semantics_to_merged_ms(target_ms: Path = UNI_MS) -> dict[str, Any]:
    """Apply 2.736 module_constants, unambiguous slot_* replacements, and script Chinese comments."""
    const_src = SEMANTICS_DIR / "hsnw_constants_2736.py"
    slot_map_path = SEMANTICS_DIR / "slot_semantic_map.json"
    comments_path = SEMANTICS_DIR / "script_comments_2736.json"
    if not (const_src.is_file() and slot_map_path.is_file() and comments_path.is_file()):
        raise FileNotFoundError(f"Missing semantics artifacts under {SEMANTICS_DIR}")

    shutil.copy2(const_src, target_ms / "module_constants.py")
    slot_data = json.loads(slot_map_path.read_text(encoding="utf-8"))
    unique_map: dict[str, dict[str, str]] = slot_data["unique"]
    comments_map: dict[str, list[str]] = json.loads(comments_path.read_text(encoding="utf-8"))

    slot_repl_by_file: dict[str, int] = {}
    total_slot_repl = 0
    for fn in BYTECODE_MODULES:
        p = target_ms / fn
        lines = p.read_text(encoding="utf-8").splitlines()
        new_lines: list[str] = []
        file_repl = 0
        for ln in lines:
            m = _SLOT_OP_RE.match(ln)
            if m:
                prefix_open, mods, dom, kind, comma, body, suffix = m.groups()
                dom_map = unique_map.get(dom, {})
                args = body.split(",")
                slot_idx = 2 if kind == "get_slot" else 1
                if len(args) == 3:
                    raw_slot = args[slot_idx].strip()
                    if raw_slot.isdigit() and raw_slot in dom_map:
                        lead_ws = args[slot_idx][: len(args[slot_idx]) - len(args[slot_idx].lstrip())]
                        trail_ws = args[slot_idx][len(args[slot_idx].rstrip()) :]
                        args[slot_idx] = f"{lead_ws}{dom_map[raw_slot]}{trail_ws}"
                        ln = f"{prefix_open}{mods}{dom}_{kind}{comma}{','.join(args)}{suffix}"
                        file_repl += 1
            new_lines.append(ln)
        if file_repl:
            p.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        slot_repl_by_file[fn] = file_repl
        total_slot_repl += file_repl

    # Inject Chinese comments into module_scripts.py by script_id
    scr_path = target_ms / "module_scripts.py"
    scr_lines = scr_path.read_text(encoding="utf-8").splitlines()
    out_scr_lines: list[str] = []
    comments_injected = 0
    scr_def_re = re.compile(r"^  \((['\"])([^'\"]+)\1\s*,\s*\[\s*$")
    for ln in scr_lines:
        m = scr_def_re.match(ln)
        if m:
            sname = m.group(2)
            c_lines = comments_map.get(sname)
            if c_lines:
                if out_scr_lines and out_scr_lines[-1].strip() != "":
                    out_scr_lines.append("")
                for cl in c_lines:
                    out_scr_lines.append(f"  {cl}")
                comments_injected += 1
        out_scr_lines.append(ln)
    scr_path.write_text("\n".join(out_scr_lines) + "\n", encoding="utf-8")

    return {
        "constants_file": str(const_src.relative_to(UNI_ROOT)),
        "total_slot_replacements": total_slot_repl,
        "slot_replacements_by_file": slot_repl_by_file,
        "script_comments_injected": comments_injected,
    }


def merge_all(apply_monan_2736: bool = True, apply_semantics: bool = True) -> dict[str, Any]:
    staging_ms = UNI_ROOT / ".module_system_staging"
    backup_ms = UNI_ROOT / ".module_system_backup"

    # Recover from an interrupted prior swap if needed before reading unified-specific files
    if not UNI_MS.exists() and backup_ms.exists():
        backup_ms.rename(UNI_MS)
    if staging_ms.exists():
        shutil.rmtree(staging_ms)
    staging_ms.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {"modules": {}, "warnings": []}

    try:
        # 1. Copy toolchain (header_*.py, process_*.py except process_all.py) and pure-HSNW files
        skip_copy = {
            "process_all.py",
            "process_operations.py",
            "module_info.py",
            "stage1_decompile_report.json",
            "stage2_decompile_report.json",
        }
        copied_base = 0
        for src in sorted(HSNW_MS.iterdir()):
            if not src.is_file() or src.name in skip_copy or src.suffix == ".pyc":
                continue
            shutil.copy2(src, staging_ms / src.name)
            copied_base += 1
        if (DLC_MS / "process_operations.py").is_file():
            shutil.copy2(DLC_MS / "process_operations.py", staging_ms / "process_operations.py")

        # Preserve unified-specific files (process_all.py, module_info.py, core/) from existing UNI_MS
        preserved_uni: list[str] = []
        for rel in UNIFIED_PRESERVED_ENTRIES:
            src_uni = UNI_MS / rel
            dst_uni = staging_ms / rel
            if not src_uni.exists():
                raise FileNotFoundError(f"Missing unified-specific entry to preserve: {src_uni}")
            if src_uni.is_dir():
                shutil.copytree(
                    src_uni,
                    dst_uni,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
            else:
                shutil.copy2(src_uni, dst_uni)
            preserved_uni.append(rel)
        report["copied_hsnw_base_files"] = copied_base
        report["preserved_unified_entries"] = preserved_uni

        # 2. Merge variables.txt & module_variables.py (STRICT FREEZE of HSNW 7,668 vars!)
        h_vars = [ln.strip() for ln in (HSNW_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        d_vars = [ln.strip() for ln in (DLC_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        h_var_set = set(h_vars)
        dlc_extra_vars = [v for v in d_vars if v not in h_var_set]
        merged_vars = h_vars + dlc_extra_vars
        (staging_ms / "variables.txt").write_text("\n".join(merged_vars) + "\n", encoding="utf-8")
        (staging_ms / "module_variables.py").write_text(
            "# -*- coding: utf-8 -*-\n"
            f"# Unified variables: {len(h_vars)} frozen HSNW + {len(dlc_extra_vars)} appended DLC\n"
            "reserved_variables = [\n"
            + "".join(f"  {v!r},\n" for v in merged_vars)
            + "]\n",
            encoding="utf-8",
        )
        report["modules"]["variables"] = {
            "hsnw_frozen": len(h_vars),
            "dlc_appended": len(dlc_extra_vars),
            "total": len(merged_vars),
        }

        # 3. Merge module_troops.py
        t_hdr, h_troops, t_ftr = _split_top_level_entries(HSNW_MS / "module_troops.py", ("[",))
        _, d_troops, _ = _split_top_level_entries(DLC_MS / "module_troops.py", ("[",))
        d_troop_map = {k: v for k, v in d_troops}
        h_troop_set = {k for k, _ in h_troops}

        dlc_playable_entries = [(k, v) for k, v in d_troops if k in DLC_PLAYABLE_MP_TROOPS and k not in h_troop_set]
        dlc_tail_entries = [
            (k, v) for k, v in d_troops if k not in h_troop_set and k not in DLC_PLAYABLE_MP_TROOPS
        ]

        merged_troops: list[tuple[str, str]] = []
        replaced_troops = 0
        inserted_playable = False
        for k, v in h_troops:
            if k == "multiplayer_end":
                merged_troops.extend(dlc_playable_entries)
                inserted_playable = True
            if k in DLC_SHARED_MP_TROOPS and k in d_troop_map:
                merged_troops.append((k, d_troop_map[k]))
                replaced_troops += 1
            else:
                merged_troops.append((k, v))
        if not inserted_playable:
            raise RuntimeError("Could not locate trp_multiplayer_end in HSNW module_troops.py")
        merged_troops.extend(dlc_tail_entries)
        _write_entries(staging_ms / "module_troops.py", t_hdr, merged_troops, t_ftr)
        report["modules"]["troops"] = {
            "hsnw_count": len(h_troops),
            "dlc_playable_inserted_before_mp_end": len(dlc_playable_entries),
            "dlc_tail_appended": len(dlc_tail_entries),
            "shared_mp_replaced_from_dlc": replaced_troops,
            "total": len(merged_troops),
        }

        # 4. Merge module_items.py
        i_hdr, h_items, i_ftr = _split_top_level_entries(HSNW_MS / "module_items.py", ("[",))
        _, d_items, _ = _split_top_level_entries(DLC_MS / "module_items.py", ("[",))
        d_item_map = {k: v for k, v in d_items}
        h_item_set = {k for k, _ in h_items}
        dlc_only_items = [(k, v) for k, v in d_items if k not in h_item_set]

        merged_items: list[tuple[str, str]] = []
        replaced_items = 0
        for k, v in h_items:
            if k in DLC_SHARED_MP_ITEMS and k in d_item_map:
                merged_items.append((k, d_item_map[k]))
                replaced_items += 1
            else:
                merged_items.append((k, v))
        # Insert DLC-only items right before items_end if present, else append
        if merged_items and merged_items[-1][0] == "items_end":
            end_item = merged_items.pop()
            merged_items.extend(dlc_only_items)
            merged_items.append(end_item)
        else:
            merged_items.extend(dlc_only_items)
        _write_entries(staging_ms / "module_items.py", i_hdr, merged_items, i_ftr)
        report["modules"]["items"] = {
            "hsnw_count": len(h_items),
            "dlc_appended": len(dlc_only_items),
            "shared_mp_replaced_from_dlc": replaced_items,
            "total": len(merged_items),
        }

        # 5. Merge module_scenes.py (preserve SP [0..digong_end], take DLC [mp_taolin_2_sai..mp_scene_end], keep HSNW tail + old MP names)
        sc_hdr, h_scenes, sc_ftr = _split_top_level_entries(HSNW_MS / "module_scenes.py", ("(",))
        _, d_scenes, _ = _split_top_level_entries(DLC_MS / "module_scenes.py", ("(",))

        h_digong_end = _find_entry_index(h_scenes, "digong_end", "HSNW module_scenes.py")
        h_mp_end = _find_entry_index(h_scenes, "mp_scene_end", "HSNW module_scenes.py")
        d_digong_end = _find_entry_index(d_scenes, "digong_end", "DLC module_scenes.py")
        d_mp_end = _find_entry_index(d_scenes, "mp_scene_end", "DLC module_scenes.py")

        sp_prefix = h_scenes[: h_digong_end + 1]
        dlc_mp_block = d_scenes[d_digong_end + 1 : d_mp_end + 1]
        hsnw_post_mp = h_scenes[h_mp_end + 1 :]
        already = {k for k, _ in sp_prefix} | {k for k, _ in dlc_mp_block} | {k for k, _ in hsnw_post_mp}
        hsnw_legacy_mp = [(k, v) for k, v in h_scenes[h_digong_end + 1 : h_mp_end + 1] if k not in already]
        merged_scenes = sp_prefix + dlc_mp_block + hsnw_post_mp + hsnw_legacy_mp
        _write_entries(staging_ms / "module_scenes.py", sc_hdr, merged_scenes, sc_ftr)

        water_ranges = _extract_water_scene_ranges_from_py(merged_scenes)
        report["modules"]["scenes"] = {
            "sp_prefix": len(sp_prefix),
            "dlc_mp_block": len(dlc_mp_block),
            "hsnw_post_mp": len(hsnw_post_mp),
            "hsnw_legacy_mp_appended": len(hsnw_legacy_mp),
            "total": len(merged_scenes),
            "water_ranges_count": len(water_ranges),
            "water_ranges": [[lo, hi, lo_n, hi_n] for lo, hi, lo_n, hi_n in water_ranges],
        }

        # 6. Merge module_strings.py (sync str_mp_taolinsai.. block with DLC + append DLC-only strings)
        st_hdr, h_strings, st_ftr = _split_top_level_entries(HSNW_MS / "module_strings.py", ("(",))
        _, d_strings, _ = _split_top_level_entries(DLC_MS / "module_strings.py", ("(",))

        # Require mp_taolinsai anchors so game_get_scene_name arithmetic always matches 1-to-1
        h_mp_str_idx = _find_entry_index(h_strings, "mp_taolinsai", "HSNW module_strings.py")
        h_mp_str_end_idx = _find_entry_index(h_strings, "mp_map_name_end", "HSNW module_strings.py")
        d_mp_str_idx = _find_entry_index(d_strings, "mp_taolinsai", "DLC module_strings.py")
        # Count scenes in [scn_mp_taolinsai .. scn_mp_scene_end)
        d_scn_start = _find_entry_index(dlc_mp_block, "mp_taolinsai", "DLC mp_scene block")
        d_scn_end = _find_entry_index(dlc_mp_block, "mp_scene_end", "DLC mp_scene block")
        mp_scn_span = d_scn_end - d_scn_start
        if mp_scn_span <= 0:
            raise RuntimeError(f"Invalid DLC mp_scene span: start={d_scn_start}, end={d_scn_end}")
        if h_mp_str_end_idx < h_mp_str_idx:
            raise RuntimeError(
                f"Invalid HSNW mp string range: mp_taolinsai={h_mp_str_idx}, mp_map_name_end={h_mp_str_end_idx}"
            )

        # Take DLC's exact mp_taolinsai..mp_taolinsai+mp_scn_span block in place so game_get_scene_name arithmetic matches 1-to-1
        dlc_mp_str_block = d_strings[d_mp_str_idx : d_mp_str_idx + mp_scn_span]
        assert len(dlc_mp_str_block) == mp_scn_span, (
            f"DLC mp_taolinsai string block length mismatch: got {len(dlc_mp_str_block)}, expected {mp_scn_span}"
        )
        dlc_mp_str_keys = {k for k, _ in dlc_mp_str_block}
        h_mp_str_keys = {k for k, _ in h_strings[h_mp_str_idx : h_mp_str_end_idx + 1]}
        assert len(h_mp_str_keys) == 8, (
            f"Expected 8 HSNW mp_taolinsai..mp_map_name_end keys, got {len(h_mp_str_keys)}: {sorted(h_mp_str_keys)}"
        )
        missing_hsnw_mp_keys = sorted(h_mp_str_keys - dlc_mp_str_keys)
        assert not missing_hsnw_mp_keys, (
            f"HSNW mp_taolinsai..mp_map_name_end keys missing from DLC block: {missing_hsnw_mp_keys}"
        )

        merged_strings: list[tuple[str, str]] = []
        inserted_mp_str = False
        for k, v in h_strings:
            if k == "mp_taolinsai" and not inserted_mp_str:
                merged_strings.extend(dlc_mp_str_block)
                inserted_mp_str = True
                continue
            if k in dlc_mp_str_keys:
                continue
            merged_strings.append((k, v))
        assert inserted_mp_str, "Failed to insert DLC mp_taolinsai string block"
        existing_str_keys = {k for k, _ in merged_strings}
        dlc_extra_strings = [(k, v) for k, v in d_strings if k not in existing_str_keys]
        merged_strings.extend(dlc_extra_strings)

        _write_entries(staging_ms / "module_strings.py", st_hdr, merged_strings, st_ftr)
        report["modules"]["strings"] = {
            "hsnw_count": len(h_strings),
            "mp_scene_name_span": mp_scn_span,
            "hsnw_mp_keys_verified": len(h_mp_str_keys),
            "dlc_extra_appended": len(dlc_extra_strings),
            "total": len(merged_strings),
        }

        # 7. Merge module_scene_props.py
        sp_hdr, h_sprops, sp_ftr = _split_top_level_entries(HSNW_MS / "module_scene_props.py", ("(",))
        _, d_sprops, _ = _split_top_level_entries(DLC_MS / "module_scene_props.py", ("(",))
        d_sp_map = {k: v for k, v in d_sprops}
        h_sp_set = {k for k, _ in h_sprops}
        dlc_only_sp = [(k, v) for k, v in d_sprops if k not in h_sp_set]
        merged_sprops = [
            (k, d_sp_map[k] if (k in DLC_SHARED_MP_SCENE_PROPS and k in d_sp_map) else v)
            for k, v in h_sprops
        ] + dlc_only_sp
        _write_entries(staging_ms / "module_scene_props.py", sp_hdr, merged_sprops, sp_ftr)
        report["modules"]["scene_props"] = {
            "hsnw_count": len(h_sprops),
            "dlc_appended": len(dlc_only_sp),
            "shared_mp_replaced": sum(1 for k, _ in h_sprops if k in DLC_SHARED_MP_SCENE_PROPS),
            "total": len(merged_sprops),
        }

        # 8. Merge module_mission_templates.py
        mt_hdr, h_mts, mt_ftr = _split_top_level_entries(HSNW_MS / "module_mission_templates.py", ("(",))
        _, d_mts, _ = _split_top_level_entries(DLC_MS / "module_mission_templates.py", ("(",))
        d_mt_map = {k: v for k, v in d_mts}
        h_mt_set = {k for k, _ in h_mts}
        dlc_only_mts = [(k, v) for k, v in d_mts if k not in h_mt_set]
        merged_mts: list[tuple[str, str]] = []
        monan_patched: list[str] = []
        for k, v in h_mts:
            blk = d_mt_map[k] if (k in DLC_SHARED_MP_MTS and k in d_mt_map) else v
            if apply_monan_2736 and k in ("monan2", "monan3", "monan4"):
                blk = _patch_monan_2736(k, blk)
                monan_patched.append(k)
            merged_mts.append((k, blk))
        merged_mts.extend(dlc_only_mts)
        _write_entries(staging_ms / "module_mission_templates.py", mt_hdr, merged_mts, mt_ftr)
        report["modules"]["mission_templates"] = {
            "hsnw_count": len(h_mts),
            "dlc_appended": len(dlc_only_mts),
            "shared_mp_replaced": sum(1 for k, _ in h_mts if k in DLC_SHARED_MP_MTS),
            "monan_2736_patched": monan_patched,
            "total": len(merged_mts),
        }

        # 9. Merge module_presentations.py
        pr_hdr, h_prs, pr_ftr = _split_top_level_entries(HSNW_MS / "module_presentations.py", ("(",))
        _, d_prs, _ = _split_top_level_entries(DLC_MS / "module_presentations.py", ("(",))
        d_pr_map = {k: v for k, v in d_prs}
        h_pr_set = {k for k, _ in h_prs}
        dlc_only_prs = [(k, v) for k, v in d_prs if k not in h_pr_set]
        # Keep prsnt_hx_all_presentations_end at the very end if present
        merged_prs = [
            (k, d_pr_map[k] if (k in DLC_SHARED_MP_PRSNTS and k in d_pr_map) else v)
            for k, v in h_prs
        ]
        if merged_prs and merged_prs[-1][0] == "hx_all_presentations_end":
            end_pr = merged_prs.pop()
            merged_prs.extend(dlc_only_prs)
            merged_prs.append(end_pr)
        else:
            merged_prs.extend(dlc_only_prs)
        _write_entries(staging_ms / "module_presentations.py", pr_hdr, merged_prs, pr_ftr)
        report["modules"]["presentations"] = {
            "hsnw_count": len(h_prs),
            "dlc_appended": len(dlc_only_prs),
            "shared_mp_replaced": sum(1 for k, _ in h_prs if k in DLC_SHARED_MP_PRSNTS),
            "total": len(merged_prs),
        }

        # 10. Merge module_scripts.py + recompute water-guards on merged scenes
        scr_hdr, h_scrs, scr_ftr = _split_top_level_entries(HSNW_MS / "module_scripts.py", ("(",))
        _, d_scrs, _ = _split_top_level_entries(DLC_MS / "module_scripts.py", ("(",))
        d_scr_map = {k: v for k, v in d_scrs}
        h_scr_set = {k for k, _ in h_scrs}
        dlc_only_scrs = [(k, v) for k, v in d_scrs if k not in h_scr_set]

        merged_scrs: list[tuple[str, str]] = []
        replaced_scrs = 0
        fused_scrs: list[str] = []
        total_items_count = len(merged_items)
        for k, v in h_scrs:
            if k == "agent_underwater_check" and k in d_scr_map:
                # Use DLC base (preserves spr_mp_terrain_swamp damage + horse damage) and recompute unified 8-range water guard
                body = _rebuild_water_guard_in_script_block(k, d_scr_map[k], water_ranges)
                fused_scrs.append(k)
            elif k == "totle_weight_remew_for_sprint":
                # Dual-branch fusion: MP uses DLC slot 674 + mode-6 deduction, SP uses HSNW agent_slot 132
                body = (
                    "  ('totle_weight_remew_for_sprint', [\n"
                    "    (assign, '$cur_time_for_scene', 0),\n"
                    "    (assign, '$totle_weight_point', 0),\n"
                    "    (assign, '$sprint_piont', 4000),\n"
                    "    (try_begin),\n"
                    "      (game_in_multiplayer_mode),\n"
                    "      (try_begin),\n"
                    "        (eq, '$g_multiplayer_game_type', 6),\n"
                    "        (val_sub, '$sprint_piont', 2000),\n"
                    "      (try_end),\n"
                    "      (troop_set_slot, 'trp_player', 674, '$sprint_piont'),\n"
                    "    (else_try),\n"
                    "      (get_player_agent_no, ':lvar_0'),\n"
                    "      (agent_set_slot, ':lvar_0', 132, '$sprint_piont'),\n"
                    "    (try_end),\n"
                    "  ]),"
                )
                fused_scrs.append(k)
            elif k in ("replace_scene_items_with_spawn_items_before_ms", "replace_scene_items_with_spawn_items_after_ms"):
                # Update loop upper bound from 1000 -> len(merged_items) (1024) to cover all 24 appended DLC items
                new_body, n_sub = re.subn(
                    r"\(try_for_range,\s*':lvar_0',\s*1,\s*1000\),",
                    f"(try_for_range, ':lvar_0', 1, {total_items_count}),",
                    v,
                )
                if n_sub != 1:
                    raise RuntimeError(f"Expected 1 loop bound replacement in {k}, got {n_sub}")
                body = new_body
                fused_scrs.append(k)
            elif k == "game_get_item_extra_text" and k in d_scr_map:
                # Start from DLC (has MP durability/level/trample/trade/ale + full SP crafting/jade tail)
                # and restore HSNW SP itm_mask_of_xia & itm_bf_mount_east..itm_bf_mount_center tooltips
                dlc_extra = d_scr_map[k]
                old_sp_block = (
                    "    (else_try),\n"
                    "      (eq, ':lvar_0', 'itm_mask_of_xia'),\n"
                    "      (eq, ':lvar_1', 7),\n"
                    "      (set_result_string, 'str_bf_xia_mask_str'),\n"
                    "      (set_trigger_result, 9662683),\n"
                    "    (else_try),\n"
                    "      (eq, 1, 0),\n"
                    "      (store_add, ':lvar_22', 'itm_pvp_duanya_scute', 1),\n"
                    "      (is_between, ':lvar_0', 'itm_bf_mount_east', ':lvar_22'),\n"
                    "      (eq, ':lvar_1', 7),"
                )
                new_sp_block = (
                    "    (else_try),\n"
                    "      (eq, ':lvar_0', 'itm_mask_of_xia'),\n"
                    "      (eq, ':lvar_1', 0),\n"
                    "      (set_result_string, 'str_bf_xia_mask_str'),\n"
                    "      (set_trigger_result, 9662683),\n"
                    "    (else_try),\n"
                    "      (store_add, ':lvar_22', 'itm_bf_mount_center', 1),\n"
                    "      (is_between, ':lvar_0', 'itm_bf_mount_east', ':lvar_22'),\n"
                    "      (eq, ':lvar_1', 0),"
                )
                if old_sp_block not in dlc_extra:
                    raise RuntimeError("Could not locate expected SP mask/mount block in DLC game_get_item_extra_text")
                body = dlc_extra.replace(old_sp_block, new_sp_block, 1)
                replaced_scrs += 1
                fused_scrs.append(k)
            elif k in DLC_SHARED_MP_SCRIPTS and k in d_scr_map:
                body = d_scr_map[k]
                replaced_scrs += 1
            else:
                body = v
                if k in ("dive_soldier", "dive_player"):
                    body = _rebuild_water_guard_in_script_block(k, body, water_ranges)
            merged_scrs.append((k, body))
        merged_scrs.extend(dlc_only_scrs)
        _write_entries(staging_ms / "module_scripts.py", scr_hdr, merged_scrs, scr_ftr)
        report["modules"]["scripts"] = {
            "hsnw_count": len(h_scrs),
            "dlc_appended": len(dlc_only_scrs),
            "shared_mp_replaced": replaced_scrs,
            "fused_scripts": fused_scrs,
            "total": len(merged_scrs),
            "water_guards_recomputed": ["dive_soldier", "dive_player", "agent_underwater_check"],
        }

        # 11. Merge module_sounds.py (append DLC-only quest_cancelled2 if any)
        snd_hdr, h_snds, snd_ftr = _split_top_level_entries(HSNW_MS / "module_sounds.py", ("(",))
        _, d_snds, _ = _split_top_level_entries(DLC_MS / "module_sounds.py", ("(",))
        h_snd_set = {k for k, _ in h_snds}
        dlc_only_snds = [(k, v) for k, v in d_snds if k not in h_snd_set]
        merged_snds = h_snds + dlc_only_snds
        _write_entries(staging_ms / "module_sounds.py", snd_hdr, merged_snds, snd_ftr)
        report["modules"]["sounds"] = {
            "hsnw_count": len(h_snds),
            "dlc_appended": len(dlc_only_snds),
            "total": len(merged_snds),
        }

        # 12. Audit meshes, particle_systems, animations, quests, factions, parties, party_templates, skills, skins, tableau_materials, map_icons for any DLC-only symbols
        extra_tables = [
            ("module_meshes.py", "("),
            ("module_particle_systems.py", "("),
            ("module_quests.py", "("),
            ("module_tableau_materials.py", "("),
            ("module_map_icons.py", "("),
            ("module_info_pages.py", "("),
            ("module_postfx.py", "("),
        ]
        for fn, ch in extra_tables:
            eh, h_rows, ef = _split_top_level_entries(HSNW_MS / fn, (ch,))
            _, d_rows, _ = _split_top_level_entries(DLC_MS / fn, (ch,))
            h_keys = {k for k, _ in h_rows}
            d_only = [(k, v) for k, v in d_rows if k not in h_keys]
            if d_only:
                _write_entries(staging_ms / fn, eh, h_rows + d_only, ef)
                report["modules"][fn] = {"hsnw_count": len(h_rows), "dlc_appended": len(d_only), "total": len(h_rows) + len(d_only)}

        # 12b. Merge module_animations.py: replace unused_horse_anim_82..86 with the 5 DLC MP animations (0 index shift)
        anim_hdr, h_anims, anim_ftr = _split_top_level_entries(HSNW_MS / "module_animations.py", ("[",))
        _, d_anims, _ = _split_top_level_entries(DLC_MS / "module_animations.py", ("[",))
        h_anim_keys = {k for k, _ in h_anims}
        dlc_only_anims = [(k, v) for k, v in d_anims if k not in h_anim_keys]
        replace_anim_slots = [
            "unused_horse_anim_82",
            "unused_horse_anim_83",
            "unused_horse_anim_84",
            "unused_horse_anim_85",
            "unused_horse_anim_86",
        ]
        if len(dlc_only_anims) != len(replace_anim_slots):
            raise RuntimeError(f"Expected 5 DLC-only animations, got {len(dlc_only_anims)}: {[k for k, _ in dlc_only_anims]}")
        anim_rep_map = dict(zip(replace_anim_slots, dlc_only_anims))
        merged_anims = [anim_rep_map[k] if k in anim_rep_map else (k, v) for k, v in h_anims]
        _write_entries(staging_ms / "module_animations.py", anim_hdr, merged_anims, anim_ftr)

        # Verify no references to replaced unused_horse_anim_82..86 remain in the 10 merged bytecode modules
        unused_anim_re = re.compile(
            r"\banim_(?:" + "|".join(re.escape(s) for s in replace_anim_slots) + r")\b"
        )
        unused_anim_hits: dict[str, int] = {}
        for fn in BYTECODE_MODULES:
            cnt = len(unused_anim_re.findall((staging_ms / fn).read_text(encoding="utf-8")))
            if cnt:
                unused_anim_hits[fn] = cnt
        assert not unused_anim_hits, (
            f"Found dangling references to replaced unused_horse_anim_82..86: {unused_anim_hits}"
        )
        report["modules"]["animations"] = {
            "hsnw_count": len(h_anims),
            "replaced_unused_slots": [k for k, _ in dlc_only_anims],
            "unused_horse_anim_refs": 0,
            "total": len(merged_anims),
        }

        # 13. Apply 2.736 semantic constants, unambiguous slot_* names, and script Chinese comments
        if apply_semantics:
            report["semantics"] = _apply_semantics_to_merged_ms(staging_ms)

        # 14. Audit slot_hx_virtual_level (790) coverage across all merged bytecode modules
        s790_write_re = re.compile(
            r"\(\s*troop_set_slot\s*,\s*[^,()\n]+\s*,\s*(?:slot_hx_virtual_level|790)\s*,\s*[^,()\n]+\s*\)"
        )
        s790_read_re = re.compile(
            r"\(\s*troop_get_slot\s*,\s*[^,()\n]+\s*,\s*[^,()\n]+\s*,\s*(?:slot_hx_virtual_level|790)\s*\)"
        )
        s790_writes = 0
        s790_reads = 0
        for fn in BYTECODE_MODULES:
            for ln in (staging_ms / fn).read_text(encoding="utf-8").splitlines():
                if ln.lstrip().startswith("#"):
                    continue
                s790_writes += len(s790_write_re.findall(ln))
                s790_reads += len(s790_read_re.findall(ln))
        assert s790_writes > 0 and s790_reads > 0, (
            f"slot_hx_virtual_level (790) audit failed: writes={s790_writes}, reads={s790_reads}"
        )
        report["slot_hx_virtual_level_audit"] = {
            "troop_set_slot_790": s790_writes,
            "troop_get_slot_790": s790_reads,
        }

        # Atomic swap: UNI_MS -> backup_ms, staging_ms -> UNI_MS (rollback on failure)
        had_existing = UNI_MS.exists()
        if had_existing:
            if backup_ms.exists():
                shutil.rmtree(backup_ms)
            UNI_MS.rename(backup_ms)
        try:
            staging_ms.rename(UNI_MS)
        except BaseException:
            if had_existing and backup_ms.exists() and not UNI_MS.exists():
                backup_ms.rename(UNI_MS)
            raise
        if had_existing and backup_ms.exists():
            shutil.rmtree(backup_ms)
    except BaseException:
        if staging_ms.exists():
            shutil.rmtree(staging_ms)
        raise

    rep_path = UNI_ROOT / "merge_report.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge HSNW + DLC module systems.")
    parser.add_argument("--skip-monan-2736", action="store_true", help="Skip 2.736 monan2/3/4 mission_templates updates")
    parser.add_argument("--skip-semantics", action="store_true", help="Skip 2.736 constants, slot names, and script comments")
    args = parser.parse_args()
    merge_all(
        apply_monan_2736=not args.skip_monan_2736,
        apply_semantics=not args.skip_semantics,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
