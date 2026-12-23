"""Template files: export saved settings to a JSON file and read them back safely.

File layout (UTF-8 JSON):
    {"format": "excelworks-templates", "version": 1, "exported_at": "...",
     "templates": [{"kind": "data_cleaning", "name": "Monthly clean-up", "description": "", "config": {...}}]}

Reading never trusts the file: the size is limited, the structure is checked, a template with a bad name, kind or
configuration is skipped with a reason, and nothing in the file is ever executed.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

FORMAT = "excelworks-templates"
VERSION = 1
MAX_BYTES = 10 * 1024 * 1024
MAX_TEMPLATES = 5000
MAX_NAME = 120
_KIND = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class TemplateFileError(ValueError):
    """The file cannot be used. The message is written for end users."""


@dataclass
class TemplateItem:
    kind: str
    name: str
    description: str
    config: dict


@dataclass
class TemplateFile:
    items: list[TemplateItem]
    skipped: list[str] = field(default_factory=list)


def check_item(kind, name, description, config) -> TemplateItem:
    """Validate one template; raises ValueError with a readable reason."""
    if not isinstance(kind, str) or not _KIND.match(kind):
        raise ValueError("it has no valid type")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("it has no name")
    if len(name.strip()) > MAX_NAME:
        raise ValueError(f"its name is longer than {MAX_NAME} characters")
    if description is not None and not isinstance(description, str):
        raise ValueError("its description is not text")
    if not isinstance(config, dict):
        raise ValueError("its settings are not valid")
    return TemplateItem(kind, name.strip(), (description or "")[:500], config)


def to_json(items: Iterable) -> str:
    """`items` can be TemplateRecord or TemplateItem objects."""
    out = [{"kind": i.kind, "name": i.name, "description": i.description or "", "config": i.config} for i in items]
    return json.dumps({"format": FORMAT, "version": VERSION,
                       "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "templates": out},
                      indent=2, ensure_ascii=False, default=str)


def write_file(path: str | Path, items: Iterable) -> int:
    """Write atomically (a failed export never leaves a half file). Returns the number of templates."""
    items = list(items)
    if not items:
        raise TemplateFileError("There is nothing to export.")
    target = Path(path)
    text = to_json(items)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".tpl_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError as exc:
        raise TemplateFileError(f"The file could not be written: {exc.strerror or exc}") from exc
    return len(items)


def read_file(path: str | Path) -> TemplateFile:
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise TemplateFileError(f"The file could not be opened: {exc.strerror or exc}") from exc
    if size > MAX_BYTES:
        raise TemplateFileError("The file is too large to be a template file.")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TemplateFileError("This is not a valid template file (it could not be read as JSON).") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise TemplateFileError("This is not an ExcelWorks template file.")
    version = data.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise TemplateFileError("This template file was made by a newer version of ExcelWorks.")
    raw = data.get("templates")
    if not isinstance(raw, list):
        raise TemplateFileError("The template file has no templates.")
    if len(raw) > MAX_TEMPLATES:
        raise TemplateFileError(f"The file has more than {MAX_TEMPLATES} templates.")
    items, skipped = [], []
    for n, entry in enumerate(raw, 1):
        label = entry.get("name") if isinstance(entry, dict) and isinstance(entry.get("name"), str) else f"#{n}"
        try:
            if not isinstance(entry, dict):
                raise ValueError("it is not a template")
            items.append(check_item(entry.get("kind"), entry.get("name"), entry.get("description"), entry.get("config")))
        except ValueError as exc:
            skipped.append(f"{label}: {exc}")
    if not items and not skipped:
        raise TemplateFileError("The template file is empty.")
    return TemplateFile(items, skipped)
