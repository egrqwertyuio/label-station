"""The standard labels (Device, Binder).

Their layouts are ordinary Label Designer files in assets/templates/, so "Adjust layout" can open the
very same design in the designer without any export/import. The file's fields also carry the
spreadsheet column titles and aliases the batch page uses to read an uploaded sheet.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from custom_templates import parse_template
from templates_def import Template

_DIR = Path(__file__).resolve().parent / "assets" / "templates"

#: name -> template file (as decoded JSON); what the designer starts from
SOURCES: dict[str, dict] = {}
TEMPLATES: dict[str, Template] = {}

for _name in ("device", "binder"):
    _src = json.loads((_DIR / f"{_name}.labeltpl.json").read_text(encoding="utf-8"))
    SOURCES[_name] = _src
    TEMPLATES[_name] = dataclasses.replace(parse_template(_src), name=_name)

DEVICE, BINDER = TEMPLATES["device"], TEMPLATES["binder"]
