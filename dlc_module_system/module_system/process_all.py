#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Single-process Python 3 Module System 1.171 compiler for GloriaSinica_DLC."""
from __future__ import annotations

import argparse
import importlib
import os
import runpy
import sys
import time
from pathlib import Path

MS_DIR = Path(__file__).resolve().parent
ROOT_DIR = MS_DIR.parent

STAGE1_PROCESS_SCRIPTS = [
    "process_init.py",
    "process_global_variables.py",
    "process_strings.py",
    "process_skills.py",
    "process_music.py",
    "process_animations.py",
    "process_meshes.py",
    "process_sounds.py",
    "process_particle_sys.py",
    "process_skins.py",
    "process_map_icons.py",
    "process_factions.py",
    "process_scenes.py",
    "process_troops.py",
    "process_party_tmps.py",
    "process_parties.py",
    "process_quests.py",
    "process_info_pages.py",
    "process_postfx.py",
]

FULL_PROCESS_SCRIPTS = [
    "process_init.py",
    "process_global_variables.py",
    "process_strings.py",
    "process_skills.py",
    "process_music.py",
    "process_animations.py",
    "process_meshes.py",
    "process_sounds.py",
    "process_particle_sys.py",
    "process_skins.py",
    "process_map_icons.py",
    "process_factions.py",
    "process_items.py",
    "process_scenes.py",
    "process_troops.py",
    "process_scene_props.py",
    "process_tableau_materials.py",
    "process_presentations.py",
    "process_party_tmps.py",
    "process_parties.py",
    "process_quests.py",
    "process_info_pages.py",
    "process_scripts.py",
    "process_mission_tmps.py",
    "process_game_menus.py",
    "process_simple_triggers.py",
    "process_dialogs.py",
    "process_global_variables_unused.py",
    "process_postfx.py",
]

OUTPUT_TXT_FILES = (
    "actions.txt",
    "conversation.txt",
    "dialog_states.txt",
    "factions.txt",
    "info_pages.txt",
    "item_kinds1.txt",
    "map_icons.txt",
    "menus.txt",
    "meshes.txt",
    "mission_templates.txt",
    "music.txt",
    "particle_systems.txt",
    "parties.txt",
    "party_templates.txt",
    "postfx.txt",
    "presentations.txt",
    "quests.txt",
    "quick_strings.txt",
    "scene_props.txt",
    "scenes.txt",
    "scripts.txt",
    "simple_triggers.txt",
    "skills.txt",
    "skins.txt",
    "sounds.txt",
    "strings.txt",
    "tableau_materials.txt",
    "tag_uses.txt",
    "triggers.txt",
    "troops.txt",
    "variable_uses.txt",
    "variables.txt",
)

_FIND_OBJ_CACHE: dict[tuple[int, int], dict[str, int]] = {}


def _unlink_shared_hardlinks(export_path: Path) -> None:
    """Break hardlinks (st_nlink > 1) on compiler output .txt files before writing."""
    export_path.mkdir(parents=True, exist_ok=True)
    for fname in OUTPUT_TXT_FILES:
        p = export_path / fname
        if p.exists() and not p.is_symlink():
            try:
                if os.stat(p).st_nlink > 1:
                    p.unlink()
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stage1-only", action="store_true", help="Compile variables + 17 pure data tables only")
    ap.add_argument("--export-dir", default=None, help="Override DLC_EXPORT_DIR output directory")
    ap.add_argument("--skip-validation", action="store_true", help="Skip core.validation post-build checks")
    ap.add_argument("--start-step", type=int, default=0, help="Start index in process script list (inclusive)")
    ap.add_argument("--end-step", type=int, default=None, help="End index in process script list (exclusive)")
    args = ap.parse_args(argv)

    if args.export_dir:
        out_dir = Path(args.export_dir).expanduser().resolve()
        os.environ["DLC_EXPORT_DIR"] = str(out_dir) + "/"

    sys.path.insert(0, str(MS_DIR))
    os.chdir(str(MS_DIR))

    import module_info

    export_path = Path(module_info.export_dir).resolve()
    _unlink_shared_hardlinks(export_path)

    import header_common
    from process_common import convert_to_identifier

    def _fast_find_object(objects, object_id):
        target = convert_to_identifier(object_id).lower()
        cache_key = (id(objects), len(objects))
        table = _FIND_OBJ_CACHE.get(cache_key)
        if table is None:
            table = {}
            for idx, obj in enumerate(objects):
                k = obj[0]
                if isinstance(k, str):
                    kl = convert_to_identifier(k).lower()
                    if kl not in table:
                        table[kl] = idx
            _FIND_OBJ_CACHE[cache_key] = table
        return table.get(target, -1)

    header_common.find_object = _fast_find_object

    t0 = time.perf_counter()

    if args.start_step == 0:
        if "module_items" in sys.modules:
            importlib.reload(sys.modules["module_items"])
        from module_items import items

        if len(items) > 0:
            with open(MS_DIR / "ID_items.py", "w", encoding="utf-8") as f:
                for idx, itm in enumerate(items):
                    f.write(f"itm_{convert_to_identifier(itm[0])} = {idx}\n")
            if "ID_items" in sys.modules:
                importlib.reload(sys.modules["ID_items"])

        pregen_specs = [
            ("module_strings", "strings", "ID_strings.py", "str_", True),
            ("module_skills", "skills", "ID_skills.py", "skl_", False),
            ("module_music", "tracks", "ID_music.py", "track_", False),
            ("module_animations", "animations", "ID_animations.py", "anim_", False),
            ("module_meshes", "meshes", "ID_meshes.py", "mesh_", False),
            ("module_sounds", "sounds", "ID_sounds.py", "snd_", False),
            ("module_particle_systems", "particle_systems", "ID_particle_systems.py", "psys_", False),
            ("module_map_icons", "map_icons", "ID_map_icons.py", "icon_", False),
            ("module_factions", "factions", "ID_factions.py", "fac_", False),
            ("module_scenes", "scenes", "ID_scenes.py", "scn_", True),
            ("module_troops", "troops", "ID_troops.py", "trp_", True),
            ("module_party_templates", "party_templates", "ID_party_templates.py", "pt_", True),
            ("module_parties", "parties", "ID_parties.py", "p_", True),
            ("module_quests", "quests", "ID_quests.py", "qst_", False),
            ("module_info_pages", "info_pages", "ID_info_pages.py", "ip_", False),
            ("module_postfx", "postfx_params", "ID_postfx_params.py", "pfx_", False),
        ]
        if not args.stage1_only:
            pregen_specs.extend([
                ("module_scene_props", "scene_props", "ID_scene_props.py", "spr_", False),
                ("module_tableau_materials", "tableaus", "ID_tableau_materials.py", "tableau_", False),
                ("module_presentations", "presentations", "ID_presentations.py", "prsnt_", False),
                ("module_scripts", "scripts", "ID_scripts.py", "script_", True),
                ("module_mission_templates", "mission_templates", "ID_mission_templates.py", "mst_", False),
                ("module_game_menus", "game_menus", "ID_menus.py", "menu_", False),
            ])

        for mod_name, attr_name, id_file, prefix, use_conv in pregen_specs:
            if mod_name in sys.modules:
                mod_obj = importlib.reload(sys.modules[mod_name])
            else:
                mod_obj = importlib.import_module(mod_name)
            rows = getattr(mod_obj, attr_name)
            with open(MS_DIR / id_file, "w", encoding="utf-8") as f:
                for idx, row in enumerate(rows):
                    sym = convert_to_identifier(row[0]) if use_conv else row[0]
                    f.write(f"{prefix}{sym} = {idx}\n")
            id_mod_name = id_file[:-3]
            if id_mod_name in sys.modules:
                importlib.reload(sys.modules[id_mod_name])

    import module_animations

    orig_anim_names = [a[0] for a in module_animations.animations]

    all_scripts = STAGE1_PROCESS_SCRIPTS if args.stage1_only else FULL_PROCESS_SCRIPTS
    end_idx = len(all_scripts) if args.end_step is None else args.end_step
    scripts_to_run = all_scripts[args.start_step:end_idx]
    for script_name in scripts_to_run:
        if script_name == "process_parties.py":
            for id_mod in (
                "ID_troops",
                "ID_party_templates",
                "ID_factions",
                "ID_quests",
                "ID_menus",
                "ID_scripts",
                "ID_map_icons",
            ):
                if id_mod in sys.modules:
                    importlib.reload(sys.modules[id_mod])
            if "module_parties" in sys.modules:
                importlib.reload(sys.modules["module_parties"])

        if "process_operations" in sys.modules:
            sys.modules["process_operations"].find_object = _fast_find_object

        runpy.run_path(str(MS_DIR / script_name), run_name="__main__")

        if script_name == "process_animations.py":
            for idx, name in enumerate(orig_anim_names):
                module_animations.animations[idx][0] = name
            _FIND_OBJ_CACHE.pop(
                (id(module_animations.animations), len(module_animations.animations)),
                None,
            )

    if not args.skip_validation:
        from core.validation import run_build_validations

        run_build_validations(MS_DIR, export_path, stage1_only=args.stage1_only)

    dt = time.perf_counter() - t0
    mode_tag = "Stage 1" if args.stage1_only else "Full"
    print(f"=== GloriaSinica_DLC ({mode_tag}) Build Complete in {dt:.2f}s -> {export_path} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
