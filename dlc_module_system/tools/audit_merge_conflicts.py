#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-merge conflict auditor comparing hsnw_module_system/ vs dlc_module_system/.

Strictly read-only on hsnw_module_system/, Modules/, and CommonRes/.
Outputs:
  - dlc_module_system/merge_conflict_audit.json
  - dlc_module_system/merge_conflict_audit.md
"""
from __future__ import annotations

import hashlib
import importlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
DLC_ROOT = TOOLS_DIR.parent
WORKSPACE = DLC_ROOT.parent
HSNW_MS = WORKSPACE / "hsnw_module_system" / "module_system"
DLC_MS = DLC_ROOT / "module_system"
SRC_HSNW_MOD = WORKSPACE / "Modules" / "GloriaSinica Han Xiongnu Wars"
SRC_DLC_MOD = WORKSPACE / "Modules" / "DLC Online Mod"

SLOT_DOMAINS = (
    "troop",
    "party",
    "faction",
    "scene",
    "party_template",
    "agent",
    "quest",
    "item",
    "player",
    "team",
    "scene_prop",
)

SLOT_OP_RE = re.compile(
    r"\(\s*(?:(?:neg|this_or_next)\s*\|\s*)?"
    r"(troop|party_template|party|faction|scene_prop|scene|agent|quest|item|player|team)"
    r"_(set_slot|get_slot|slot_eq|slot_ge)\s*,\s*([^,\n\)]+)\s*,\s*([^,\n\)]+)(?:\s*,\s*([^,\n\)]+))?"
)

BYTECODE_PY_FILES = (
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
    "module_map_icons.py",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_constants(ms_dir: Path) -> dict[str, int]:
    consts: dict[str, int] = {}
    p = ms_dir / "module_constants.py"
    if not p.is_file():
        return consts
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+)\s*(?:#.*)?$", ln)
        if m:
            consts[m.group(1)] = int(m.group(2))
    return consts


def _scan_slots(ms_dir: Path) -> dict[str, Any]:
    consts = _parse_constants(ms_dir)
    lit_slots: dict[str, set[int]] = defaultdict(set)
    dyn_count: dict[str, int] = defaultdict(int)
    op_counts: dict[str, int] = defaultdict(int)
    slot790_sites: dict[str, list[str]] = defaultdict(list)

    for fn in BYTECODE_PY_FILES:
        p = ms_dir / fn
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in SLOT_OP_RE.finditer(text):
            dom, op_kind, a1, a2, a3 = m.groups()
            op_counts[dom] += 1
            slot_expr = (a3 if op_kind == "get_slot" else a2) or ""
            slot_expr = slot_expr.strip()
            val: int | None = None
            if re.fullmatch(r"-?\d+", slot_expr):
                val = int(slot_expr)
            elif slot_expr in consts:
                val = consts[slot_expr]
            if val is not None:
                lit_slots[dom].add(val)
                if val == 790:
                    slot790_sites[f"{dom}_{op_kind}"].append(fn)
            else:
                dyn_count[dom] += 1

    out: dict[str, Any] = {}
    for dom in SLOT_DOMAINS:
        s = sorted(lit_slots.get(dom, set()))
        out[dom] = {
            "total_ops": op_counts.get(dom, 0),
            "dynamic_slot_ops": dyn_count.get(dom, 0),
            "literal_count": len(s),
            "min": s[0] if s else None,
            "max": s[-1] if s else None,
            "slots": s,
        }
    return {
        "constants": consts,
        "domains": out,
        "slot790_summary": {k: len(v) for k, v in sorted(slot790_sites.items())},
    }


def _audit_slots() -> dict[str, Any]:
    hsnw = _scan_slots(HSNW_MS)
    dlc = _scan_slots(DLC_MS)
    comparison: dict[str, Any] = {}
    for dom in SLOT_DOMAINS:
        hs = set(hsnw["domains"][dom]["slots"])
        ds = set(dlc["domains"][dom]["slots"])
        comparison[dom] = {
            "hsnw_ops": hsnw["domains"][dom]["total_ops"],
            "dlc_ops": dlc["domains"][dom]["total_ops"],
            "hsnw_dyn": hsnw["domains"][dom]["dynamic_slot_ops"],
            "dlc_dyn": dlc["domains"][dom]["dynamic_slot_ops"],
            "hsnw_range": [hsnw["domains"][dom]["min"], hsnw["domains"][dom]["max"]],
            "dlc_range": [dlc["domains"][dom]["min"], dlc["domains"][dom]["max"]],
            "shared_count": len(hs & ds),
            "hsnw_only": sorted(hs - ds),
            "dlc_only": sorted(ds - hs),
            "slot_790_in_hsnw": 790 in hs,
            "slot_790_in_dlc": 790 in ds,
        }
    return {
        "hsnw_constants": hsnw["constants"],
        "dlc_constants": dlc["constants"],
        "hsnw_slot790": hsnw["slot790_summary"],
        "dlc_slot790": dlc["slot790_summary"],
        "domains": comparison,
    }


def _audit_resources() -> dict[str, Any]:
    h_ban = WORKSPACE / "Textures" / "banners_a.dds"
    d_ban = SRC_DLC_MOD / "Textures" / "banners_a.dds"
    banners_info: dict[str, Any] = {
        "hsnw_path": str(h_ban),
        "hsnw_size": h_ban.stat().st_size if h_ban.is_file() else None,
        "hsnw_sha256": _sha256(h_ban) if h_ban.is_file() else None,
        "dlc_path": str(d_ban),
        "dlc_size": d_ban.stat().st_size if d_ban.is_file() else None,
        "dlc_sha256": _sha256(d_ban) if d_ban.is_file() else None,
        "brf_references": [],
    }
    for brf in sorted((WORKSPACE / "CommonRes").glob("*.brf")):
        raw = brf.read_bytes()
        if b"banners_a" in raw.lower():
            hits = sorted({m.group(0).decode("ascii", "ignore") for m in re.finditer(rb"[A-Za-z0-9_.-]*banners_a[A-Za-z0-9_.-]*", raw, re.I)})
            banners_info["brf_references"].append({"brf": brf.name, "tokens": hits})

    def _read_music(p: Path) -> list[tuple[str, str, str]]:
        lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        cnt = int(lines[0])
        out = []
        for ln in lines[1 : 1 + cnt]:
            parts = ln.split()
            out.append((parts[0], parts[1], parts[2]))
        return out

    h_mus = _read_music(SRC_HSNW_MOD / "music.txt")
    d_mus = _read_music(DLC_ROOT / "_source_txt" / "music.txt")
    h_tracks = [t[0] for t in h_mus]
    d_tracks = [t[0] for t in d_mus]
    dlc_track_refs: dict[str, int] = defaultdict(int)
    music_op_refs: list[str] = []
    for fn in BYTECODE_PY_FILES:
        p = DLC_MS / fn
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"\btrack_[A-Za-z0-9_]+\b", txt):
            dlc_track_refs[m.group(0)] += 1
        for m in re.finditer(r"\(\s*(?:play_track|play_cue_track|music_set_situation|music_set_culture)\s*,[^\)]+\)", txt):
            music_op_refs.append(f"{fn}: {m.group(0)[:100]}")

    music_info = {
        "hsnw_count": len(h_mus),
        "dlc_count": len(d_mus),
        "prefix_identical_len": sum(1 for a, b in zip(h_tracks, d_tracks) if a == b),
        "hsnw_only_tracks": [t for t in h_tracks if t not in set(d_tracks)],
        "dlc_only_tracks": [t for t in d_tracks if t not in set(h_tracks)],
        "dlc_script_track_refs": dict(sorted(dlc_track_refs.items())),
        "dlc_music_op_count": len(music_op_refs),
        "dlc_music_op_samples": music_op_refs[:15],
    }

    h_scos = {p.name: p for p in (SRC_HSNW_MOD / "SceneObj").glob("*.sco") if not p.name.lower().endswith("_bak.sco")}
    d_scos = {p.name: p for p in (SRC_DLC_MOD / "SceneObj").glob("*.sco") if not p.name.lower().endswith("_bak.sco")}
    shared_names = sorted(set(h_scos) & set(d_scos))
    same_hash = []
    diff_hash = []
    for name in shared_names:
        hh = _sha256(h_scos[name])
        dh = _sha256(d_scos[name])
        if hh == dh:
            same_hash.append(name)
        else:
            diff_hash.append({
                "name": name,
                "hsnw_size": h_scos[name].stat().st_size,
                "dlc_size": d_scos[name].stat().st_size,
                "hsnw_sha256": hh[:16],
                "dlc_sha256": dh[:16],
            })
    sco_info = {
        "hsnw_total": len(h_scos),
        "dlc_total": len(d_scos),
        "shared_total": len(shared_names),
        "shared_identical": len(same_hash),
        "shared_different_count": len(diff_hash),
        "shared_different": diff_hash,
        "hsnw_only_count": len(set(h_scos) - set(d_scos)),
        "hsnw_only": sorted(set(h_scos) - set(d_scos)),
        "dlc_only_count": len(set(d_scos) - set(h_scos)),
        "dlc_only": sorted(set(d_scos) - set(h_scos)),
    }

    return {"banners_a": banners_info, "music": music_info, "sceneobj_sco": sco_info}


def _load_py_attr(ms_dir: Path, mod_name: str, attr: str) -> Any:
    for k in list(sys.modules):
        if k.startswith(("module_", "ID_", "header_", "process_")):
            sys.modules.pop(k, None)
    old_path = list(sys.path)
    sys.path.insert(0, str(ms_dir))
    try:
        mod = importlib.import_module(mod_name)
        return getattr(mod, attr)
    finally:
        sys.path[:] = old_path


def _norm_repr(obj: Any) -> str:
    return repr(obj)


def _diff_named_table(h_list: list[Any], d_list: list[Any]) -> dict[str, Any]:
    h_map: dict[str, list[str]] = defaultdict(list)
    d_map: dict[str, list[str]] = defaultdict(list)
    for row in h_list:
        h_map[str(row[0])].append(_norm_repr(row))
    for row in d_list:
        d_map[str(row[0])].append(_norm_repr(row))
    hk = set(h_map)
    dk = set(d_map)
    shared = sorted(hk & dk)
    same = [k for k in shared if h_map[k] == d_map[k]]
    diff = [k for k in shared if h_map[k] != d_map[k]]
    return {
        "hsnw_count": len(h_list),
        "dlc_count": len(d_list),
        "shared_identical": len(same),
        "shared_different_count": len(diff),
        "hsnw_only_count": len(hk - dk),
        "dlc_only_count": len(dk - hk),
        "hsnw_only": sorted(hk - dk),
        "dlc_only": sorted(dk - hk),
        "shared_different": diff,
    }


def _audit_symbol_diffs() -> dict[str, Any]:
    named_specs = [
        ("scripts", "module_scripts", "scripts"),
        ("mission_templates", "module_mission_templates", "mission_templates"),
        ("presentations", "module_presentations", "presentations"),
        ("menus", "module_game_menus", "game_menus"),
        ("troops", "module_troops", "troops"),
        ("items", "module_items", "items"),
        ("scenes", "module_scenes", "scenes"),
        ("scene_props", "module_scene_props", "scene_props"),
        ("strings", "module_strings", "strings"),
    ]
    out: dict[str, Any] = {}
    for label, mod_name, attr in named_specs:
        hl = _load_py_attr(HSNW_MS, mod_name, attr)
        dl = _load_py_attr(DLC_MS, mod_name, attr)
        out[label] = _diff_named_table(hl, dl)

    for label, mod_name, attr in (
        ("triggers", "module_triggers", "triggers"),
        ("simple_triggers", "module_simple_triggers", "simple_triggers"),
    ):
        hl = _load_py_attr(HSNW_MS, mod_name, attr)
        dl = _load_py_attr(DLC_MS, mod_name, attr)
        hs = [_norm_repr(x) for x in hl]
        ds = [_norm_repr(x) for x in dl]
        hset, dset = set(hs), set(ds)
        out[label] = {
            "hsnw_count": len(hl),
            "dlc_count": len(dl),
            "exact_match_set_count": len(hset & dset),
            "hsnw_only_entries": len(hset - dset),
            "dlc_only_entries": len(dset - hset),
            "same_index_identical": sum(1 for a, b in zip(hs, ds) if a == b),
        }

    hv = [ln.strip() for ln in (HSNW_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    dv = [ln.strip() for ln in (DLC_MS / "variables.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    prefix_v = 0
    for a, b in zip(hv, dv):
        if a == b:
            prefix_v += 1
        else:
            break
    out["variables"] = {
        "hsnw_count": len(hv),
        "dlc_count": len(dv),
        "common_prefix_len": prefix_v,
        "shared_set": len(set(hv) & set(dv)),
        "hsnw_only_count": len(set(hv) - set(dv)),
        "dlc_only_count": len(set(dv) - set(hv)),
        "hsnw_only": sorted(set(hv) - set(dv)),
        "dlc_only": sorted(set(dv) - set(hv)),
    }

    def _read_qstr_map(p: Path) -> dict[str, str]:
        lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        cnt = int(lines[0])
        res = {}
        for ln in lines[1 : 1 + cnt]:
            parts = ln.split(" ", 1)
            res[parts[0]] = parts[1] if len(parts) == 2 else ""
        return res

    hq = _read_qstr_map(SRC_HSNW_MOD / "quick_strings.txt")
    dq = _read_qstr_map(DLC_ROOT / "_source_txt" / "quick_strings.txt")
    q_shared = set(hq) & set(dq)
    q_diff = sorted(k for k in q_shared if hq[k] != dq[k])
    out["quick_strings"] = {
        "hsnw_count": len(hq),
        "dlc_count": len(dq),
        "shared_identical": len(q_shared) - len(q_diff),
        "shared_different_count": len(q_diff),
        "hsnw_only_count": len(set(hq) - set(dq)),
        "dlc_only_count": len(set(dq) - set(hq)),
        "shared_different": q_diff[:50],
    }
    return out


def main() -> int:
    report = {
        "slot_audit": _audit_slots(),
        "resource_audit": _audit_resources(),
        "symbol_diffs": _audit_symbol_diffs(),
    }
    json_path = DLC_ROOT / "merge_conflict_audit.json"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    md: list[str] = ["# HSNW vs DLC 合并前冲突审计报告\n"]
    md.append("## 1. Slot 槽位冲突审计\n")
    md.append("| Slot 域 | HSNW 区间 (ops/dyn) | DLC 区间 (ops/dyn) | 共有槽位 | HSNW 独有 | DLC 独有 | Slot 790 |")
    md.append("| :--- | :--- | :--- | :---: | :--- | :--- | :---: |")
    for dom, info in report["slot_audit"]["domains"].items():
        ho = info["hsnw_only"]
        do = info["dlc_only"]
        ho_s = f"{len(ho)}: {ho[:8]}" + ("..." if len(ho) > 8 else "")
        do_s = f"{len(do)}: {do[:8]}" + ("..." if len(do) > 8 else "")
        s790 = f"H:{info['slot_790_in_hsnw']}/D:{info['slot_790_in_dlc']}"
        md.append(
            f"| `{dom}` | `{info['hsnw_range']}` ({info['hsnw_ops']}/{info['hsnw_dyn']}) "
            f"| `{info['dlc_range']}` ({info['dlc_ops']}/{info['dlc_dyn']}) "
            f"| {info['shared_count']} | {ho_s} | {do_s} | {s790} |"
        )

    res = report["resource_audit"]
    md.append("\n## 2. 资源与索引冲突审计\n")
    b = res["banners_a"]
    md.append(f"- **`Textures/banners_a.dds`**：HSNW `{b['hsnw_size']}B` (`{str(b['hsnw_sha256'])[:16]}`) vs DLC `{b['dlc_size']}B` (`{str(b['dlc_sha256'])[:16]}`)")
    md.append(f"  - BRF 引用（共 {len(b['brf_references'])} 个 BRF）：" + ", ".join(f"`{x['brf']}`({x['tokens']})" for x in b["brf_references"]))
    mu = res["music"]
    md.append(f"- **`music.txt`**：HSNW {mu['hsnw_count']} 首 vs DLC {mu['dlc_count']} 首，前缀一致 {mu['prefix_identical_len']} 首；HSNW 独有 {len(mu['hsnw_only_tracks'])} 首，DLC 独有 {len(mu['dlc_only_tracks'])} 首。")
    md.append(f"  - DLC 脚本中 `track_*` 符号引用：{mu['dlc_script_track_refs']}；音乐操作指令总数：{mu['dlc_music_op_count']}")
    sc = res["sceneobj_sco"]
    md.append(f"- **`SceneObj/*.sco`**：HSNW {sc['hsnw_total']} 个 vs DLC {sc['dlc_total']} 个；同名 {sc['shared_total']} 个（同哈希 {sc['shared_identical']}，**异哈希 {sc['shared_different_count']}**）；HSNW 独有 {sc['hsnw_only_count']} 个，DLC 独有 {sc['dlc_only_count']} 个。")
    if sc["shared_different"]:
        md.append("  - 同名异哈希 `.sco` 清单：" + ", ".join(f"`{x['name']}` ({x['hsnw_size']}B vs {x['dlc_size']}B)" for x in sc["shared_different"][:30]))

    md.append("\n## 3. 符号级 Diff 汇总\n")
    md.append("| 模块 | HSNW 数 | DLC 数 | 同名同内容 | 同名异内容 | HSNW 独有 | DLC 独有 |")
    md.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
    for k, v in report["symbol_diffs"].items():
        if "shared_different_count" in v:
            md.append(
                f"| `{k}` | {v['hsnw_count']} | {v['dlc_count']} | {v['shared_identical']} "
                f"| **{v['shared_different_count']}** | {v['hsnw_only_count']} | {v['dlc_only_count']} |"
            )
        elif "common_prefix_len" in v:
            md.append(
                f"| `{k}` | {v['hsnw_count']} | {v['dlc_count']} | 前缀一致 {v['common_prefix_len']} / 交集 {v['shared_set']} "
                f"| 尾部顺序分叉 | {v['hsnw_only_count']} | {v['dlc_only_count']} |"
            )
        else:
            md.append(
                f"| `{k}` | {v['hsnw_count']} | {v['dlc_count']} | 集合同 {v['exact_match_set_count']} / 同下标同 {v['same_index_identical']} "
                f"| - | {v['hsnw_only_entries']} | {v['dlc_only_entries']} |"
            )

    md_path = DLC_ROOT / "merge_conflict_audit.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Audit written -> {json_path} & {md_path}")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
