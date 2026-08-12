"""
Template persistence.

A "template" captures the time-slot shape of an availability workbook -- the
list of time-slot labels found in the row immediately left of the day
columns (see `parse_availability_file` in gk_scheduler.py) -- so that shape
can be picked from a saved list instead of re-verified from scratch every
time a new quarter's files come in. Templates deliberately do NOT capture
scheduling config (stations, min-staff floor, C/D windows, target hours) --
that's re-entered per run in app.py.

Stored as one JSON file per template in `templates/`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, asdict, field

TEMPLATES_DIR = "templates"


@dataclass
class Template:
    name: str
    slot_labels: list[str] = field(default_factory=list)


def _path(name: str, directory: str = TEMPLATES_DIR) -> str:
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", name).strip() or "template"
    return os.path.join(directory, f"{safe}.json")


def save_template(template: Template, directory: str = TEMPLATES_DIR) -> str:
    os.makedirs(directory, exist_ok=True)
    path = _path(template.name, directory)
    with open(path, "w") as f:
        json.dump(asdict(template), f, indent=2)
    return path


def list_templates(directory: str = TEMPLATES_DIR) -> list[Template]:
    if not os.path.isdir(directory):
        return []
    out = []
    for fname in sorted(os.listdir(directory)):
        if not fname.endswith(".json"):
            continue
        with open(os.path.join(directory, fname)) as f:
            data = json.load(f)
        out.append(Template(**data))
    return out
