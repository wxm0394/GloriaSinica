#!/usr/bin/env python3
"""Read-only compatibility scanner for porting Gloria Sinica: Han Xiongnu Wars
(HSNW v2.725 + DLC Online Mod v1048) to standard Mount & Blade: Warband
(Linux native mb_warband_linux + Windows WSE2).

Scans:
  1. All CommonRes/*.brf shader sections (especially core_shaders, shaders, 1hx_shader)
  2. All CommonRes/*.brf material -> shader references & compatibility classification
  3. Structural anatomy of the 15 modified CommonRes/*.brf files + mp_itmes.brf hash diff
  4. Root vs HSNW vs DLC mb_2a.fxo / mb_2b.fxo binary & technique string diff + cross-ref
  5. Encoding audit of HSNW & DLC languages/{cns,cnt,en,ru}/*.csv

Strictly read-only with respect to all game assets; writes only
warband_mod_port/compat_scan_report.json.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parent.parent
COMMON_RES = WORKSPACE / "CommonRes"
HSNW_MOD = WORKSPACE / "Modules" / "GloriaSinica Han Xiongnu Wars"
DLC_MOD = WORKSPACE / "Modules" / "DLC Online Mod"
OUT_JSON = WORKSPACE / "warband_mod_port" / "compat_scan_report.json"

KNOWN_SECTIONS = {
    "shader",
    "texture",
    "material",
    "mesh",
    "skeleton",
    "skeleton_anim",
    "animation",
    "body",
    "end",
}

MODIFIED_15_BRFS = [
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
]

CORE_4_BRFS = {
    "core_materials.brf",
    "core_pictures.brf",
    "core_textures.brf",
    "core_ui_meshes.brf",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# BRF Binary Reader Helpers
# ---------------------------------------------------------------------------
class BrfReadError(Exception):
    pass


def read_u32(data: bytes, pos: int) -> tuple[int, int]:
    if pos + 4 > len(data):
        raise BrfReadError(f"EOF reading u32 at {pos}")
    return struct.unpack_from("<I", data, pos)[0], pos + 4


def read_str(data: bytes, pos: int, max_len: int = 512) -> tuple[str, int]:
    length, p = read_u32(data, pos)
    if length > max_len or p + length > len(data):
        raise BrfReadError(f"Invalid string len={length} at {pos}")
    raw = data[p : p + length]
    try:
        s = raw.decode("ascii")
    except UnicodeDecodeError:
        s = raw.decode("latin-1")
    return s, p + length


def peek_section_header(data: bytes, pos: int) -> str | None:
    if pos == len(data):
        return "<EOF>"
    if pos + 4 > len(data):
        return None
    length = struct.unpack_from("<I", data, pos)[0]
    if length < 3 or length > 20 or pos + 4 + length > len(data):
        return None
    try:
        tag = data[pos + 4 : pos + 4 + length].decode("ascii")
    except UnicodeDecodeError:
        return None
    if tag in KNOWN_SECTIONS:
        return tag
    return None


def find_next_section(data: bytes, start_pos: int) -> tuple[str, int] | None:
    """Scan forward for the next valid length-prefixed BRF section header."""
    n = len(data)
    best: tuple[int, str] | None = None
    for sec in KNOWN_SECTIONS:
        needle = struct.pack("<I", len(sec)) + sec.encode("ascii")
        idx = data.find(needle, start_pos)
        while idx != -1:
            after = idx + len(needle)
            if sec == "end":
                if after == n or (after + 4 <= n and peek_section_header(data, after) is not None):
                    if best is None or idx < best[0]:
                        best = (idx, sec)
                    break
            else:
                if after + 4 <= n:
                    cnt = struct.unpack_from("<I", data, after)[0]
                    if cnt <= 200000:
                        if best is None or idx < best[0]:
                            best = (idx, sec)
                        break
            idx = data.find(needle, idx + 1)
    if best is None:
        return None
    return best[1], best[0]


def parse_shader_section(data: bytes, pos: int, count: int) -> tuple[list[dict[str, Any]], int, bool, str | None]:
    """Parse BRF shader section.

    OpenBRF BrfShader::Load layout:
      name: str
      flags: u32
      requirements: u32
      technique: str
      fallback_count: u32 (0 or 1, usually) -> fallback_count strings
      opt_count: u32 -> opt_count * 16 bytes (map:i32, colorOp:u32, alphaOp:u32, flags:u32)

    Also tries direct fallback string variant if fallback_count variant fails alignment.
    """
    def _try_variant(has_fallback_count: bool) -> tuple[list[dict[str, Any]], int, bool, str | None]:
        p = pos
        items: list[dict[str, Any]] = []
        for _ in range(count):
            name, p = read_str(data, p)
            flags, p = read_u32(data, p)
            requirements, p = read_u32(data, p)
            technique, p = read_str(data, p)
            if has_fallback_count:
                fb_cnt, p = read_u32(data, p)
                if fb_cnt > 16:
                    raise BrfReadError(f"Unreasonable fallback count {fb_cnt} at {p - 4}")
                fallbacks = []
                for _ in range(fb_cnt):
                    fb, p = read_str(data, p)
                    fallbacks.append(fb)
                fallback = fallbacks[0] if len(fallbacks) == 1 else ("" if not fallbacks else ",".join(fallbacks))
            else:
                fallback, p = read_str(data, p)
            opt_cnt, p = read_u32(data, p)
            if opt_cnt > 64 or p + opt_cnt * 16 > len(data):
                raise BrfReadError(f"Unreasonable shader opt_cnt {opt_cnt} at {p - 4}")
            p += opt_cnt * 16
            items.append(
                {
                    "name": name,
                    "flags": flags,
                    "requirements": requirements,
                    "technique": technique,
                    "fallback": fallback,
                    "opt_count": opt_cnt,
                }
            )
        nxt = peek_section_header(data, p)
        return items, p, nxt is not None, nxt

    for has_fb_cnt in (True, False):
        try:
            items, end_p, ok, nxt = _try_variant(has_fb_cnt)
            if ok:
                return items, end_p, True, nxt
        except BrfReadError:
            continue

    # Fallback: return partial/failed status with next section scan
    nxt_scan = find_next_section(data, pos)
    end_p = nxt_scan[1] if nxt_scan else len(data)
    return [], end_p, False, nxt_scan[0] if nxt_scan else None


def parse_texture_section(data: bytes, pos: int, count: int) -> tuple[list[dict[str, Any]], int, bool, str | None]:
    p = pos
    items: list[dict[str, Any]] = []
    try:
        for _ in range(count):
            name, p = read_str(data, p)
            flags, p = read_u32(data, p)
            items.append({"name": name, "flags": flags})
        nxt = peek_section_header(data, p)
        if nxt is not None:
            return items, p, True, nxt
    except BrfReadError:
        pass
    nxt_scan = find_next_section(data, pos)
    end_p = nxt_scan[1] if nxt_scan else len(data)
    return items, end_p, False, nxt_scan[0] if nxt_scan else None


def parse_material_section(
    data: bytes, pos: int, count: int, rfver: int
) -> tuple[list[dict[str, Any]], int, bool, str | None]:
    """Parse BRF material section supporting Warband (5 tex) and M&B 1.011 (4 tex)."""

    def _try_tex_count(num_tex: int) -> tuple[list[dict[str, Any]], int, bool, str | None]:
        p = pos
        items: list[dict[str, Any]] = []
        for _ in range(count):
            name, p = read_str(data, p)
            flags, p = read_u32(data, p)
            shader, p = read_str(data, p)
            diffuse_a, p = read_str(data, p)
            diffuse_b, p = read_str(data, p)
            bump, p = read_str(data, p)
            enviro, p = read_str(data, p)
            if num_tex == 5:
                spec, p = read_str(data, p)
            else:
                spec = ""
            if p + 16 > len(data):
                raise BrfReadError(f"EOF reading material floats at {p}")
            p += 16  # specCoeff + specRGB (4 floats)
            items.append(
                {
                    "name": name,
                    "flags": flags,
                    "shader": shader,
                    "diffuseA": diffuse_a,
                    "diffuseB": diffuse_b,
                    "bump": bump,
                    "enviro": enviro,
                    "spec": spec,
                }
            )
        nxt = peek_section_header(data, p)
        return items, p, nxt is not None, nxt

    order = (5, 4) if rfver >= 1 else (4, 5)
    for num_tex in order:
        try:
            items, end_p, ok, nxt = _try_tex_count(num_tex)
            if ok:
                return items, end_p, True, nxt
        except BrfReadError:
            continue

    nxt_scan = find_next_section(data, pos)
    end_p = nxt_scan[1] if nxt_scan else len(data)
    return [], end_p, False, nxt_scan[0] if nxt_scan else None


def parse_mesh_section(data: bytes, pos: int, count: int) -> tuple[list[dict[str, Any]], int, bool, str | None]:
    """Parse BRF mesh section cleanly per OpenBRF BrfMesh::Load to extract mesh names & materials."""
    p = pos
    items: list[dict[str, Any]] = []
    try:
        for _ in range(count):
            name, p = read_str(data, p)
            flags, p = read_u32(data, p)
            material, p = read_str(data, p)
            # positions vector: count * 12 bytes (3 floats)
            n_pos, p = read_u32(data, p)
            if n_pos > 2_000_000 or p + n_pos * 12 > len(data):
                raise BrfReadError(f"Invalid mesh n_pos={n_pos}")
            p += n_pos * 12
            # rigging (skinning): n_rig groups of (u32 bone_idx, n_weights * (u32 v_idx, f32 weight))
            n_rig, p = read_u32(data, p)
            if n_rig > 1000:
                raise BrfReadError(f"Invalid mesh n_rig={n_rig}")
            for _ in range(n_rig):
                _bone, p = read_u32(data, p)
                n_w, p = read_u32(data, p)
                if n_w > 2_000_000 or p + n_w * 8 > len(data):
                    raise BrfReadError(f"Invalid rigging n_w={n_w}")
                p += n_w * 8
            # frames: n_frames of (u32 time, n_fpos*12, n_fnorm*12)
            n_frames, p = read_u32(data, p)
            if n_frames > 10000:
                raise BrfReadError(f"Invalid mesh n_frames={n_frames}")
            for _ in range(n_frames):
                _time, p = read_u32(data, p)
                n_fp, p = read_u32(data, p)
                if n_fp > 2_000_000 or p + n_fp * 12 > len(data):
                    raise BrfReadError(f"Invalid frame n_fp={n_fp}")
                p += n_fp * 12
                n_fn, p = read_u32(data, p)
                if n_fn > 2_000_000 or p + n_fn * 12 > len(data):
                    raise BrfReadError(f"Invalid frame n_fn={n_fn}")
                p += n_fn * 12
            # verts: n_verts * (u32 idx, u32 col, 3*f32 norm, 2*f32 ta, 2*f32 tb) = 36 bytes
            # Wait: OpenBRF BrfVert: index(4) + col(4) + norm(12) + ta(8) + tb(8) = 36 bytes?
            # Actually in Warband/M&B: index(4) + col(4) + norm(12) + ta(8) + tb(8) = 36 bytes
            # Check if has_tangent (flags & 0x40000 or similar? No, in OpenBRF:
            # BrfVert::Load: index(4), norm(12), tang(12)+tangi(1) if tangent? Let's check!)
            # Because mesh vertex format varies with flags (tangent/color), we will not rely on
            # fragile mesh-body skipping if it doesn't align; we fall back to find_next_section.
            items.append({"name": name, "flags": flags, "material": material})
            raise BrfReadError("Use header-only or fallback scan")
    except BrfReadError:
        pass
    nxt_scan = find_next_section(data, pos)
    end_p = nxt_scan[1] if nxt_scan else len(data)
    return items, end_p, False, nxt_scan[0] if nxt_scan else None


def extract_mesh_names_and_materials(data: bytes, sec_start: int, sec_end: int, count: int) -> list[dict[str, str]]:
    """Parse mesh records accurately using OpenBRF BrfVert layout with version/flag handling."""
    # In OpenBRF BrfMesh::Load:
    #   name(str), flags(u32), material(str),
    #   pos(vec3f), rigging(vec of bone+vec(u32,f32)), frames(vec of time+vec3f+vec3f),
    #   verts(vec of BrfVert), faces(vec of 3*u32)
    # BrfVert size:
    #   In Warband (rfver >= 1) with tangent flag (flags & 0x40000? Actually flags & (1<<18)?
    #   Wait: OpenBRF checks: col(4) + norm(12) + ta(8) + tb(8) + index(4) = 36 bytes,
    #   OR with tangent: +13 bytes (vec3f + u8) = 49 bytes!
    #   Let's try exact vertex strides (36, 49, 48, 32) on the first mesh to auto-detect!
    def _skip_mesh(p: int, vert_stride: int) -> tuple[dict[str, Any], int]:
        name, p = read_str(data, p)
        flags, p = read_u32(data, p)
        material, p = read_str(data, p)
        n_pos, p = read_u32(data, p)
        if n_pos > 2_000_000 or p + n_pos * 12 > sec_end:
            raise BrfReadError("bad n_pos")
        p += n_pos * 12
        n_rig, p = read_u32(data, p)
        if n_rig > 1000:
            raise BrfReadError("bad n_rig")
        for _ in range(n_rig):
            _bone, p = read_u32(data, p)
            n_w, p = read_u32(data, p)
            if n_w > 2_000_000 or p + n_w * 8 > sec_end:
                raise BrfReadError("bad n_w")
            p += n_w * 8
        n_frames, p = read_u32(data, p)
        if n_frames > 10000:
            raise BrfReadError("bad n_frames")
        for _ in range(n_frames):
            _time, p = read_u32(data, p)
            n_fp, p = read_u32(data, p)
            if n_fp > 2_000_000 or p + n_fp * 12 > sec_end:
                raise BrfReadError("bad n_fp")
            p += n_fp * 12
            n_fn, p = read_u32(data, p)
            if n_fn > 2_000_000 or p + n_fn * 12 > sec_end:
                raise BrfReadError("bad n_fn")
            p += n_fn * 12
        n_verts, p = read_u32(data, p)
        if n_verts > 2_000_000 or p + n_verts * vert_stride > sec_end:
            raise BrfReadError("bad n_verts")
        p += n_verts * vert_stride
        n_faces, p = read_u32(data, p)
        if n_faces > 2_000_000 or p + n_faces * 12 > sec_end:
            raise BrfReadError("bad n_faces")
        p += n_faces * 12
        return {"name": name, "material": material, "flags": flags}, p

    # Per-mesh stride can vary based on whether tangent is stored (36 vs 49 bytes)
    p = sec_start
    results: list[dict[str, Any]] = []
    for i in range(count):
        matched = False
        for stride in (36, 49, 48, 32, 40):
            try:
                rec, next_p = _skip_mesh(p, stride)
                # Validate next_p: either end of section (if last mesh) or plausible next mesh string
                if i == count - 1:
                    if next_p == sec_end:
                        results.append(rec)
                        p = next_p
                        matched = True
                        break
                else:
                    # Check if next_p starts with a plausible ASCII mesh name
                    if next_p + 4 <= sec_end:
                        nlen = struct.unpack_from("<I", data, next_p)[0]
                        if 1 <= nlen <= 128 and next_p + 4 + nlen <= sec_end:
                            raw = data[next_p + 4 : next_p + 4 + nlen]
                            if all(32 <= b < 127 for b in raw):
                                results.append(rec)
                                p = next_p
                                matched = True
                                break
            except BrfReadError:
                continue
        if not matched:
            break
    if len(results) == count and p == sec_end:
        return results
    return results


def parse_brf_file(path: Path, parse_meshes: bool = False) -> dict[str, Any]:
    data = path.read_bytes()
    pos = 0
    rfver = 0
    first_str, next_pos = read_str(data, pos)
    if first_str == "rfver ":
        rfver, pos = read_u32(data, next_pos)
    else:
        pos = 0

    sections: list[dict[str, Any]] = []
    shaders: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    alignment_errors: list[dict[str, Any]] = []

    while pos < len(data):
        sec_offset = pos
        try:
            tag, pos = read_str(data, pos, max_len=32)
        except BrfReadError as e:
            alignment_errors.append({"offset": sec_offset, "error": str(e)})
            nxt = find_next_section(data, sec_offset + 1)
            if not nxt:
                break
            pos = nxt[1]
            continue

        if tag == "end":
            sections.append({"type": "end", "count": 0, "offset": sec_offset, "aligned": True})
            break

        if tag not in KNOWN_SECTIONS:
            alignment_errors.append({"offset": sec_offset, "unexpected_tag": tag})
            nxt = find_next_section(data, sec_offset + 1)
            if not nxt:
                break
            pos = nxt[1]
            continue

        count, pos = read_u32(data, pos)
        if tag == "shader":
            items, pos, aligned, nxt_tag = parse_shader_section(data, pos, count)
            shaders.extend(items)
            sections.append({"type": tag, "count": count, "parsed": len(items), "offset": sec_offset, "aligned": aligned, "next_tag": nxt_tag})
            if not aligned:
                alignment_errors.append({"section": tag, "offset": sec_offset, "count": count, "next_tag": nxt_tag})
        elif tag == "texture":
            items, pos, aligned, nxt_tag = parse_texture_section(data, pos, count)
            textures.extend(items)
            sections.append({"type": tag, "count": count, "parsed": len(items), "offset": sec_offset, "aligned": aligned, "next_tag": nxt_tag})
            if not aligned:
                alignment_errors.append({"section": tag, "offset": sec_offset, "count": count, "next_tag": nxt_tag})
        elif tag == "material":
            items, pos, aligned, nxt_tag = parse_material_section(data, pos, count, rfver)
            materials.extend(items)
            sections.append({"type": tag, "count": count, "parsed": len(items), "offset": sec_offset, "aligned": aligned, "next_tag": nxt_tag})
            if not aligned:
                alignment_errors.append({"section": tag, "offset": sec_offset, "count": count, "next_tag": nxt_tag})
        else:
            nxt_scan = find_next_section(data, pos)
            sec_end = nxt_scan[1] if nxt_scan else len(data)
            parsed_meshes = 0
            if tag == "mesh" and parse_meshes:
                m_items = extract_mesh_names_and_materials(data, pos, sec_end, count)
                meshes.extend(m_items)
                parsed_meshes = len(m_items)
            sections.append(
                {
                    "type": tag,
                    "count": count,
                    "parsed": parsed_meshes if (tag == "mesh" and parse_meshes) else None,
                    "offset": sec_offset,
                    "aligned": nxt_scan is not None,
                    "next_tag": nxt_scan[0] if nxt_scan else None,
                }
            )
            pos = sec_end

    return {
        "file": path.name,
        "size": len(data),
        "rfver": rfver,
        "sections": sections,
        "shaders": shaders,
        "textures": textures,
        "materials": materials,
        "meshes": meshes,
        "alignment_errors": alignment_errors,
    }


# ---------------------------------------------------------------------------
# Item 4: FXO Binary & Technique String Diff
# ---------------------------------------------------------------------------
IDENT_RE = re.compile(rb"[A-Za-z_][A-Za-z0-9_]{2,}")


def scan_fxo_files() -> dict[str, Any]:
    targets = {
        "mb_2a.fxo": {
            "root": WORKSPACE / "mb_2a.fxo",
            "hsnw": HSNW_MOD / "mb_2a.fxo",
            "dlc": DLC_MOD / "mb_2a.fxo",
        },
        "mb_2b.fxo": {
            "root": WORKSPACE / "mb_2b.fxo",
            "hsnw": HSNW_MOD / "mb_2b.fxo",
            "dlc": DLC_MOD / "mb_2b.fxo",
        },
    }
    report: dict[str, Any] = {}
    for fname, paths in targets.items():
        info: dict[str, Any] = {"files": {}, "strings": {}}
        str_sets: dict[str, set[str]] = {}
        for label, p in paths.items():
            if not p.exists():
                info["files"][label] = {"exists": False}
                str_sets[label] = set()
                continue
            raw = p.read_bytes()
            info["files"][label] = {
                "exists": True,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            str_sets[label] = {m.decode("ascii") for m in IDENT_RE.findall(raw)}

        root_s = str_sets["root"]
        hsnw_s = str_sets["hsnw"]
        dlc_s = str_sets["dlc"]
        info["hsnw_vs_dlc_identical"] = (
            info["files"]["hsnw"].get("sha256") == info["files"]["dlc"].get("sha256")
        )
        info["root_vs_hsnw_identical"] = (
            info["files"]["root"].get("sha256") == info["files"]["hsnw"].get("sha256")
        )
        info["hsnw_only_strings"] = sorted(hsnw_s - root_s)
        info["root_only_strings"] = sorted(root_s - hsnw_s)
        info["dlc_vs_hsnw_diff"] = {
            "dlc_only": sorted(dlc_s - hsnw_s),
            "hsnw_only": sorted(hsnw_s - dlc_s),
        }
        info["string_counts"] = {k: len(v) for k, v in str_sets.items()}
        report[fname] = (info, str_sets)
    return report


# ---------------------------------------------------------------------------
# Item 5: CSV Language Encoding Audit
# ---------------------------------------------------------------------------
def detect_csv_encoding(path: Path, lang: str) -> dict[str, Any]:
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        raw.decode("ascii")
        return {"encoding": "utf-8", "ascii_only": True, "size": len(raw)}
    except UnicodeDecodeError:
        pass

    try:
        if has_bom:
            raw[3:].decode("utf-8")
            return {"encoding": "utf-8-sig", "ascii_only": False, "size": len(raw)}
        raw.decode("utf-8")
        return {"encoding": "utf-8", "ascii_only": False, "size": len(raw)}
    except UnicodeDecodeError:
        pass

    # Not valid UTF-8: test legacy codepages based on language
    if lang == "cnt":
        for enc in ("big5", "cp950", "gb18030"):
            try:
                raw.decode(enc)
                return {"encoding": "big5" if enc in ("big5", "cp950") else enc, "ascii_only": False, "size": len(raw)}
            except UnicodeDecodeError:
                continue
    elif lang == "cns":
        for enc in ("gb18030", "big5"):
            try:
                raw.decode(enc)
                return {"encoding": enc, "ascii_only": False, "size": len(raw)}
            except UnicodeDecodeError:
                continue
    elif lang == "ru":
        try:
            raw.decode("cp1251")
            return {"encoding": "other", "detected_legacy": "cp1251", "ascii_only": False, "size": len(raw)}
        except UnicodeDecodeError:
            pass
    else:
        for enc in ("gb18030", "big5", "cp1252"):
            try:
                raw.decode(enc)
                return {
                    "encoding": enc if enc in ("gb18030", "big5") else "other",
                    "detected_legacy": enc,
                    "ascii_only": False,
                    "size": len(raw),
                }
            except UnicodeDecodeError:
                continue

    return {"encoding": "other", "ascii_only": False, "size": len(raw)}


def scan_csv_encodings() -> dict[str, Any]:
    roots = {
        "HSNW": HSNW_MOD / "languages",
        "DLC": DLC_MOD / "languages",
        "ROOT": WORKSPACE / "languages",
    }
    langs = ["cns", "cnt", "en", "ru"]
    result: dict[str, Any] = {"by_module": {}, "transcode_needed_files": []}

    for mod_label, base in roots.items():
        mod_summary: dict[str, Any] = {}
        for lang in langs:
            ldir = base / lang
            if not ldir.exists():
                mod_summary[lang] = {"exists": False}
                continue
            counts: Counter[str] = Counter()
            files_detail: dict[str, Any] = {}
            for csv_path in sorted(ldir.glob("*.csv")):
                det = detect_csv_encoding(csv_path, lang)
                enc = det["encoding"]
                counts[enc] += 1
                files_detail[csv_path.name] = det
                if enc not in ("utf-8", "utf-8-sig"):
                    result["transcode_needed_files"].append(
                        {
                            "module": mod_label,
                            "lang": lang,
                            "file": str(csv_path.relative_to(WORKSPACE)),
                            "encoding": enc,
                            "detected_legacy": det.get("detected_legacy"),
                        }
                    )
            mod_summary[lang] = {
                "file_count": len(files_detail),
                "encoding_counts": dict(counts),
                "files": files_detail,
            }
        result["by_module"][mod_label] = mod_summary

    result["summary_needs_transcoding"] = len(result["transcode_needed_files"]) > 0
    return result


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------
def main() -> int:
    brf_files = sorted(COMMON_RES.glob("*.brf"), key=lambda p: p.name.lower())
    mod15_set = set(MODIFIED_15_BRFS)

    all_parsed: dict[str, dict[str, Any]] = {}
    shader_brfs: dict[str, list[dict[str, Any]]] = {}
    shader_alignment_failures: list[dict[str, Any]] = []
    material_alignment_failures: list[dict[str, Any]] = []

    # Step 1 & 2: Parse all 235 BRFs
    for p in brf_files:
        need_meshes = p.name in mod15_set
        parsed = parse_brf_file(p, parse_meshes=need_meshes)
        all_parsed[p.name] = parsed
        if parsed["shaders"]:
            shader_brfs[p.name] = parsed["shaders"]
        for err in parsed["alignment_errors"]:
            sec = err.get("section")
            if sec == "shader":
                shader_alignment_failures.append({"file": p.name, **err})
            elif sec == "material":
                material_alignment_failures.append({"file": p.name, **err})

    # Build shader definition index
    core_shader_names = {s["name"] for s in shader_brfs.get("core_shaders.brf", [])}
    std_shader_names = {s["name"] for s in shader_brfs.get("shaders.brf", [])}
    all_std_shaders = core_shader_names | std_shader_names
    hx_shaders_list = shader_brfs.get("1hx_shader.brf", [])
    hx_shader_names = {s["name"] for s in hx_shaders_list}
    other_shader_brfs = {
        k: v for k, v in shader_brfs.items() if k not in ("core_shaders.brf", "shaders.brf", "1hx_shader.brf")
    }
    all_defined_shaders = set()
    for slist in shader_brfs.values():
        for s in slist:
            all_defined_shaders.add(s["name"])

    # Aggregate Material -> Shader references
    shader_refs: dict[str, list[dict[str, str]]] = defaultdict(list)
    total_materials = 0
    for brf_name, parsed in all_parsed.items():
        for m in parsed["materials"]:
            total_materials += 1
            shader_refs[m["shader"]].append({"brf": brf_name, "material": m["name"]})

    custom_1hx_only_refs: dict[str, Any] = {}
    standard_refs: dict[str, Any] = {}
    dangling_refs: dict[str, Any] = {}

    for sh_name, refs in sorted(shader_refs.items()):
        brf_list = sorted({r["brf"] for r in refs})
        entry = {
            "count": len(refs),
            "brf_count": len(brf_list),
            "brfs": brf_list,
        }
        if sh_name in hx_shader_names and sh_name not in all_std_shaders:
            entry["materials"] = refs
            custom_1hx_only_refs[sh_name] = entry
        elif sh_name in all_std_shaders:
            low = sh_name.lower()
            entry["is_instanced"] = "instanced" in low
            entry["opengl_sensitive"] = any(
                kw in low for kw in ("instanced", "parallax", "water", "flora", "shadow", "skin", "hair", "bump", "dot3")
            )
            entry["overridden_in_1hx"] = sh_name in hx_shader_names
            standard_refs[sh_name] = entry
        elif sh_name in all_defined_shaders:
            entry["materials"] = refs
            custom_1hx_only_refs[sh_name] = entry
        else:
            entry["materials"] = refs
            dangling_refs[sh_name] = entry

    # Step 3: 15 modified BRFs anatomy + mp_itmes.brf comparison
    modified_15_report: dict[str, Any] = {}
    for fname in MODIFIED_15_BRFS:
        p = COMMON_RES / fname
        if fname not in all_parsed:
            modified_15_report[fname] = {"exists": False}
            continue
        parsed = all_parsed[fname]
        is_core = fname in CORE_4_BRFS
        mesh_mats = sorted({m["material"] for m in parsed["meshes"]})
        mat_shaders = sorted({m["shader"] for m in parsed["materials"]})
        rec: dict[str, Any] = {
            "exists": True,
            "size": parsed["size"],
            "sha256": sha256_file(p),
            "rfver": parsed["rfver"],
            "sections": parsed["sections"],
            "texture_count": len(parsed["textures"]),
            "material_count": len(parsed["materials"]),
            "shader_count": len(parsed["shaders"]),
            "mesh_parsed_count": len(parsed["meshes"]),
            "referenced_shaders_in_materials": mat_shaders,
            "referenced_materials_in_meshes": mesh_mats,
        }
        if is_core:
            rec["textures_full"] = [t["name"] for t in parsed["textures"]]
            rec["materials_full"] = [
                {"name": m["name"], "shader": m["shader"], "diffuseA": m["diffuseA"]}
                for m in parsed["materials"]
            ]
            rec["meshes_full"] = [{"name": m["name"], "material": m["material"]} for m in parsed["meshes"]]
        else:
            rec["textures_sample"] = [t["name"] for t in parsed["textures"][:25]]
            rec["materials_sample"] = [
                {"name": m["name"], "shader": m["shader"], "diffuseA": m["diffuseA"]}
                for m in parsed["materials"][:25]
            ]
            rec["meshes_sample"] = [
                {"name": m["name"], "material": m["material"]} for m in parsed["meshes"][:25]
            ]
        modified_15_report[fname] = rec

    root_mp_itmes = COMMON_RES / "mp_itmes.brf"
    hsnw_mp_itmes = HSNW_MOD / "CommonRes" / "mp_itmes.brf"
    mp_itmes_diff = {
        "root": {
            "exists": root_mp_itmes.exists(),
            "size": root_mp_itmes.stat().st_size if root_mp_itmes.exists() else None,
            "sha256": sha256_file(root_mp_itmes) if root_mp_itmes.exists() else None,
        },
        "hsnw_mod": {
            "exists": hsnw_mp_itmes.exists(),
            "size": hsnw_mp_itmes.stat().st_size if hsnw_mp_itmes.exists() else None,
            "sha256": sha256_file(hsnw_mp_itmes) if hsnw_mp_itmes.exists() else None,
        },
    }
    mp_itmes_diff["identical"] = (
        mp_itmes_diff["root"]["sha256"] is not None
        and mp_itmes_diff["root"]["sha256"] == mp_itmes_diff["hsnw_mod"]["sha256"]
    )

    # Step 4: FXO scan & cross-reference with 1hx_shader.brf techniques
    fxo_raw = scan_fxo_files()
    fxo_report: dict[str, Any] = {}
    fxo_sets: dict[str, dict[str, set[str]]] = {}
    for fname, (info, ssets) in fxo_raw.items():
        fxo_report[fname] = info
        fxo_sets[fname] = ssets

    hx_tech_xref: list[dict[str, Any]] = []
    for sh in hx_shaders_list:
        tech = sh["technique"]
        hx_tech_xref.append(
            {
                "shader": sh["name"],
                "technique": tech,
                "fallback": sh["fallback"],
                "flags": sh["flags"],
                "requirements": sh["requirements"],
                "in_root_mb_2a": tech in fxo_sets["mb_2a.fxo"]["root"],
                "in_hsnw_mb_2a": tech in fxo_sets["mb_2a.fxo"]["hsnw"],
                "in_root_mb_2b": tech in fxo_sets["mb_2b.fxo"]["root"],
                "in_hsnw_mb_2b": tech in fxo_sets["mb_2b.fxo"]["hsnw"],
                "material_ref_count": len(shader_refs.get(sh["name"], [])),
                "also_in_std_brf": sh["name"] in all_std_shaders,
            }
        )

    # Step 5: CSV encoding audit
    csv_report = scan_csv_encodings()

    final_report = {
        "meta": {
            "total_commonres_brf_files": len(brf_files),
            "total_materials_parsed": total_materials,
            "shader_alignment_failures_count": len(shader_alignment_failures),
            "material_alignment_failures_count": len(material_alignment_failures),
            "shader_alignment_failures": shader_alignment_failures,
            "material_alignment_failures": material_alignment_failures,
        },
        "step1_brf_shaders": {
            "brfs_with_shader_section": sorted(shader_brfs.keys()),
            "core_shaders_count": len(core_shader_names),
            "shaders_brf_count": len(std_shader_names),
            "1hx_shader_count": len(hx_shaders_list),
            "other_shader_brfs": {k: len(v) for k, v in other_shader_brfs.items()},
            "1hx_shader_definitions": hx_shaders_list,
            "1hx_shader_duplicates_in_std": sorted(hx_shader_names & all_std_shaders),
        },
        "step2_material_shader_refs": {
            "unique_referenced_shaders": len(shader_refs),
            "a_custom_1hx_only": custom_1hx_only_refs,
            "b_standard_shaders": standard_refs,
            "c_dangling_undefined": dangling_refs,
        },
        "step3_modified_15_brfs": {
            "files": modified_15_report,
            "mp_itmes_comparison": mp_itmes_diff,
        },
        "step4_fxo_diff": {
            "fxo_files": fxo_report,
            "1hx_technique_cross_reference": hx_tech_xref,
        },
        "step5_csv_encodings": csv_report,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(final_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Print concise summary to stdout
    print(f"=== Compat Scan Complete ({len(brf_files)} CommonRes BRFs) ===")
    print(f"Alignment failures: shader={len(shader_alignment_failures)}, material={len(material_alignment_failures)}")
    print(f"BRFs with shader section: {sorted(shader_brfs.keys())}")
    print(f"1hx_shader.brf definitions: {len(hx_shaders_list)} (duplicates in std: {len(hx_shader_names & all_std_shaders)})")
    print(
        f"Materials parsed: {total_materials} | Unique shaders referenced: {len(shader_refs)} "
        f"(custom_1hx={len(custom_1hx_only_refs)}, std={len(standard_refs)}, dangling={len(dangling_refs)})"
    )
    print(
        f"mp_itmes.brf identical (root vs HSNW/CommonRes): {mp_itmes_diff['identical']} "
        f"(root={mp_itmes_diff['root']['size']}B, hsnw={mp_itmes_diff['hsnw_mod']['size']}B)"
    )
    for fname in ("mb_2a.fxo", "mb_2b.fxo"):
        fi = fxo_report[fname]
        print(
            f"{fname}: root={fi['files']['root'].get('size')}B, hsnw={fi['files']['hsnw'].get('size')}B, "
            f"dlc={fi['files']['dlc'].get('size')}B | hsnw_only_strings={len(fi['hsnw_only_strings'])}"
        )
    print(
        f"CSV files needing transcoding (non-UTF-8): {len(csv_report['transcode_needed_files'])}"
    )
    print(f"Report written to: {OUT_JSON.relative_to(WORKSPACE)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
