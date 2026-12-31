# -*- coding: utf-8 -*-
"""GloriaSinica_DLC Module System export configuration.

Override target output directory with environment variable DLC_EXPORT_DIR
(e.g. DLC_EXPORT_DIR=/tmp/dlc_ms_roundtrip/ for isolated round-trip builds).
"""
import os
from pathlib import Path

_DEFAULT_EXPORT = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "Mount Blade Warband"
    / "game"
    / "Modules"
    / "GloriaSinica_DLC"
)

_raw_export = os.environ.get("DLC_EXPORT_DIR", str(_DEFAULT_EXPORT)).strip()
if not _raw_export.endswith(("/", "\\")):
    _raw_export += "/"

export_dir = _raw_export
