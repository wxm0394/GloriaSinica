# -*- coding: utf-8 -*-
"""GloriaSinica Unified (HSNW v2.725 + DLC v1048) Module System export config."""
import os
from pathlib import Path

_DEFAULT_EXPORT = Path(__file__).resolve().parent.parent / "_build_out"

_raw_export = os.environ.get("UNIFIED_EXPORT_DIR", str(_DEFAULT_EXPORT)).strip()
if not _raw_export.endswith(("/", "\\")):
    _raw_export += "/"

export_dir = _raw_export
