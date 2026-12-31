#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export a clean, desensitized GitHub staging monorepo and run self-checks.

Copies:
  - unified_module_system/
  - hsnw_module_system/
  - dlc_module_system/
  - warband_mod_port/
  - Top-level README.md, .gitignore, LICENSE (from repo_staging_files/)

Excludes:
  - .git/, __pycache__/, .pytest_cache/, _build_out/, _source_txt/,
    _roundtrip_out/, GloriaSinica_Unified/, stage*_decompile_report.json,
    *.py[cod], *.tmp, *.bak, build_plan_preview.json, build_dual_mods_report.json

Desensitizes:
  - Replaces the local workspace absolute prefix in copied *.json reports with "."

Self-checks (--verify):
  - 0 occurrences of local user home path prefix
  - 0 occurrences of local workspace absolute path prefix
  - 0 secret/token patterns
  - 0 single files > 20 MiB
  - 0 heavy/proprietary asset files (.exe/.dll/.brf/.dds/.sco/.ogg)
  - 0 excluded directories or files present
  - Full file count and size statistics
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
UNI_ROOT = TOOLS_DIR.parent
WORKSPACE = UNI_ROOT.parent
STAGING_TEMPLATES_DIR = WORKSPACE / "repo_staging_files"
DEFAULT_DST = WORKSPACE / ".mcp-trash" / "github_staging"

MONOREPO_DIRS = (
    "unified_module_system",
    "hsnw_module_system",
    "dlc_module_system",
    "warband_mod_port",
)

TOP_LEVEL_FILES = (
    "README.md",
    ".gitignore",
    "LICENSE",
)

EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    "_build_out",
    "_source_txt",
    "_roundtrip_out",
    "GloriaSinica_Unified",
}

EXCLUDED_FILE_GLOBS = (
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "stage*_decompile_report.json",
    "build_plan_preview.json",
    "build_dual_mods_report.json",
    "*.tmp",
    "*.bak",
)

BANNED_ASSET_EXTS = {
    ".exe",
    ".dll",
    ".brf",
    ".dds",
    ".sco",
    ".ogg",
}

MAX_FILE_BYTES = 20 * 1024 * 1024  # 20 MiB

# Constructed dynamically so this script itself never embeds raw local path literals.
FORBIDDEN_HOME_PREFIX = "/".join(["", "home", "wxm"])
LEGACY_WORKSPACE_PREFIX = "/".join(
    ["", "agent_data", "GOG Games", "Gloria Sinica Han Xiongnu Wars"]
)
LEGACY_AGENT_ROOT = "/".join(["", "agent_data"])

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_classic_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    (
        "private_key_block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
)

TEXT_CHECK_EXTS = {
    ".py",
    ".sh",
    ".md",
    ".txt",
    ".json",
    ".ini",
    ".cfg",
    ".yml",
    ".yaml",
    ".toml",
    ".xml",
    ".glsl",
    ".fx",
    ".h",
    ".csv",
    ".gitignore",
}


def _is_excluded_file(filename: str) -> bool:
    return any(fnmatch.fnmatch(filename, pat) for pat in EXCLUDED_FILE_GLOBS)


def _desensitize_json_file(path: Path, prefixes: list[str]) -> bool:
    raw = path.read_text(encoding="utf-8")
    updated = raw
    for prefix in prefixes:
        if prefix and prefix in updated:
            updated = updated.replace(prefix, ".")
    if updated != raw:
        # Validate JSON structure remains intact after path replacement.
        json.loads(updated)
        path.write_text(updated, encoding="utf-8")
        return True
    return False


def export_staging(dst: Path) -> dict[str, Any]:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    # Copy top-level English repo files from repo_staging_files/
    missing_templates: list[str] = []
    for fname in TOP_LEVEL_FILES:
        src_file = STAGING_TEMPLATES_DIR / fname
        if not src_file.is_file():
            missing_templates.append(str(src_file))
            continue
        shutil.copy2(src_file, dst / fname)
    if missing_templates:
        raise FileNotFoundError(
            f"Missing required staging template files: {', '.join(missing_templates)}"
        )

    # Copy monorepo subdirectories with strict exclusion filter
    prefixes = []
    for p in (LEGACY_WORKSPACE_PREFIX, str(WORKSPACE.resolve())):
        if p and p not in prefixes:
            prefixes.append(p)
    prefixes.sort(key=len, reverse=True)

    desensitized_json_files: list[str] = []

    for sub in MONOREPO_DIRS:
        src_sub = WORKSPACE / sub
        if not src_sub.is_dir():
            raise FileNotFoundError(f"Missing monorepo directory: {src_sub}")
        dst_sub = dst / sub

        for root, dirs, files in os.walk(src_sub):
            # Prune excluded directories in-place
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
            rel_root = Path(root).relative_to(src_sub)
            target_dir = dst_sub / rel_root
            target_dir.mkdir(parents=True, exist_ok=True)

            for fname in sorted(files):
                if _is_excluded_file(fname):
                    continue
                src_file = Path(root) / fname
                dst_file = target_dir / fname
                shutil.copy2(src_file, dst_file)
                if dst_file.suffix.lower() == ".json":
                    if _desensitize_json_file(dst_file, prefixes):
                        desensitized_json_files.append(str(dst_file.relative_to(dst)))

    return {
        "dst": str(dst),
        "desensitized_json_files": desensitized_json_files,
    }


def _should_scan_text(path: Path) -> bool:
    if path.name in ("README.md", "LICENSE", ".gitignore"):
        return True
    return path.suffix.lower() in TEXT_CHECK_EXTS


def verify_staging(dst: Path) -> tuple[bool, dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    # 1. Structure check
    missing_top = [f for f in TOP_LEVEL_FILES if not (dst / f).is_file()]
    missing_dirs = [d for d in MONOREPO_DIRS if not (dst / d).is_dir()]
    record(
        "structure_complete",
        not missing_top and not missing_dirs,
        "all top-level files and 4 monorepo dirs present"
        if (not missing_top and not missing_dirs)
        else f"missing files={missing_top}, dirs={missing_dirs}",
    )

    total_files = 0
    total_bytes = 0
    per_dir_stats: dict[str, dict[str, int]] = {}
    file_sizes: list[tuple[int, str]] = []

    excluded_hits: list[str] = []
    banned_ext_hits: list[str] = []
    oversized_hits: list[str] = []
    home_hits: list[str] = []
    agent_root_hits: list[str] = []
    secret_hits: list[str] = []
    invalid_json_hits: list[str] = []

    for root, dirs, files in os.walk(dst):
        for d in dirs:
            if d in EXCLUDED_DIRS:
                excluded_hits.append(str((Path(root) / d).relative_to(dst)))
        for fname in files:
            fpath = Path(root) / fname
            rel = str(fpath.relative_to(dst))
            if _is_excluded_file(fname):
                excluded_hits.append(rel)

            sz = fpath.stat().st_size
            total_files += 1
            total_bytes += sz
            file_sizes.append((sz, rel))

            top_key = Path(rel).parts[0] if len(Path(rel).parts) > 1 else "(root)"
            bucket = per_dir_stats.setdefault(top_key, {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += sz

            ext = fpath.suffix.lower()
            if ext in BANNED_ASSET_EXTS:
                banned_ext_hits.append(rel)
            if sz > MAX_FILE_BYTES:
                oversized_hits.append(f"{rel} ({sz / (1024 * 1024):.2f} MiB)")

            if _should_scan_text(fpath):
                try:
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if FORBIDDEN_HOME_PREFIX in text:
                    home_hits.append(rel)
                if LEGACY_AGENT_ROOT in text:
                    agent_root_hits.append(rel)
                for pat_name, pat in SECRET_PATTERNS:
                    if pat.search(text):
                        secret_hits.append(f"{rel} ({pat_name})")
                if ext == ".json":
                    try:
                        json.loads(text)
                    except json.JSONDecodeError as exc:
                        invalid_json_hits.append(f"{rel}: {exc}")

    record(
        "no_excluded_artifacts",
        not excluded_hits,
        "0 excluded dirs/files" if not excluded_hits else f"found: {excluded_hits[:5]}",
    )
    record(
        "no_heavy_assets",
        not banned_ext_hits,
        "0 .exe/.dll/.brf/.dds/.sco/.ogg files"
        if not banned_ext_hits
        else f"found {len(banned_ext_hits)}: {banned_ext_hits[:5]}",
    )
    record(
        "max_file_size_20mb",
        not oversized_hits,
        "0 files > 20 MiB" if not oversized_hits else f"oversized: {oversized_hits[:5]}",
    )
    record(
        "no_home_path_leak",
        not home_hits,
        "0 local home path occurrences" if not home_hits else f"hits: {home_hits[:5]}",
    )
    record(
        "no_local_agent_path_leak",
        not agent_root_hits,
        "0 local absolute workspace path occurrences"
        if not agent_root_hits
        else f"hits: {agent_root_hits[:5]}",
    )
    record(
        "no_secrets",
        not secret_hits,
        "0 secret/token matches" if not secret_hits else f"hits: {secret_hits[:5]}",
    )
    record(
        "valid_json_reports",
        not invalid_json_hits,
        "all JSON files parse cleanly"
        if not invalid_json_hits
        else f"invalid: {invalid_json_hits[:5]}",
    )

    file_sizes.sort(reverse=True)
    top5 = [
        {"path": rel, "bytes": sz, "mib": round(sz / (1024 * 1024), 3)}
        for sz, rel in file_sizes[:5]
    ]

    passed = sum(1 for c in checks if c["ok"])
    failed = len(checks) - passed

    stats = {
        "dst": str(dst),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_mib": round(total_bytes / (1024 * 1024), 2),
        "per_dir": {
            k: {
                "files": v["files"],
                "bytes": v["bytes"],
                "mib": round(v["bytes"] / (1024 * 1024), 2),
            }
            for k, v in sorted(per_dir_stats.items())
        },
        "largest_files": top5,
        "checks_total": len(checks),
        "checks_passed": passed,
        "checks_failed": failed,
    }

    print("\n=== Staging Statistics ===")
    print(f"Staging dir : {dst}")
    print(f"Total files : {total_files}")
    print(f"Total size  : {stats['total_mib']:.2f} MiB ({total_bytes:,} bytes)")
    for k, v in stats["per_dir"].items():
        print(f"  - {k:<24} {v['files']:>4} files | {v['mib']:>6.2f} MiB")
    print("Largest 5 files:")
    for item in top5:
        print(f"  - {item['path']} ({item['mib']:.3f} MiB)")
    print(f"\nSUMMARY: {passed}/{len(checks)} PASS, {failed} FAILED")

    return failed == 0, stats


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dst",
        default=str(DEFAULT_DST),
        help="Destination staging directory (default: <WORKSPACE>/.mcp-trash/github_staging)",
    )
    ap.add_argument(
        "--verify",
        action="store_true",
        help="Run built-in desensitization, secret, asset, and size self-checks after export",
    )
    ap.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip export and only run self-checks on an existing --dst directory",
    )
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dst = Path(args.dst).expanduser().resolve()

    if not args.verify_only:
        exp = export_staging(dst)
        print(
            f"Exported staging monorepo -> {exp['dst']} "
            f"(desensitized {len(exp['desensitized_json_files'])} JSON files)"
        )
        for rel in exp["desensitized_json_files"]:
            print(f"  [desensitized] {rel}")

    if args.verify or args.verify_only:
        ok, _stats = verify_staging(dst)
        return 0 if ok else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
