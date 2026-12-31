# -*- coding: utf-8 -*-
"""GloriaSinica_HSNW Module System export configuration.

Override target output directory with environment variable HSNW_EXPORT_DIR
(e.g. HSNW_EXPORT_DIR=/tmp/hsnw_ms_roundtrip/ for isolated round-trip builds).
"""
import os
from pathlib import Path

_DEFAULT_EXPORT = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "Mount Blade Warband"
    / "game"
    / "Modules"
    / "GloriaSinica_HSNW"
)

_raw_export = os.environ.get("HSNW_EXPORT_DIR", str(_DEFAULT_EXPORT)).strip()
if not _raw_export.endswith(("/", "\\")):
    _raw_export += "/"

export_dir = _raw_export
