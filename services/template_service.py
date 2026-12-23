"""Saved configurations: mapping, validation, reconciliation, workflow and generic operation templates."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from database.db_manager import DatabaseError, DatabaseManager, utc_now
from database.models import TemplateRecord
from core.template_io import TemplateItem, check_item

# Kinds that have their own table.
_DEDICATED = {
    "mapping": "mapping_templates",
    "validation": "validation_templates",
    "reconciliation": "reconciliation_templates",
    "workflow": "workflow_templates",
}
# Every other kind (split, merge, filter, transform, ...) lives in operation_templates.


class TemplateService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    @staticmethod
    def _check_name(name: str) -> str:
        name = (name or "").strip()
        if not name:
            raise ValueError("A template needs a name.")
        if len(name) > 120:
            raise ValueError("Template names are limited to 120 characters.")
        return name

    def save(self, kind: str, name: str, config: dict[str, Any], description: str = "",
             overwrite: bool = True) -> None:
        name = self._check_name(name)
        payload = json.dumps(config, default=str)
        now = utc_now()
        table = _DEDICATED.get(kind)
        try:
            with self.db.transaction() as conn:
                if table:
                    exists = conn.execute(f"SELECT 1 FROM {table} WHERE name=?", (name,)).fetchone()
                else:
                    exists = conn.execute(
                        "SELECT 1 FROM operation_templates WHERE kind=? AND name=?", (kind, name)).fetchone()
                if exists and not overwrite:
                    raise ValueError(f"A {kind} template named '{name}' already exists.")
                if table:
                    conn.execute(
                        f"INSERT INTO {table}(name, description, config_json, created_at, updated_at) "
                        "VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET description=excluded.description, "
                        "config_json=excluded.config_json, updated_at=excluded.updated_at",
                        (name, description, payload, now, now))
                else:
                    conn.execute(
                        "INSERT INTO operation_templates(kind, name, description, config_json, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?) ON CONFLICT(kind, name) DO UPDATE SET description=excluded.description, "
                        "config_json=excluded.config_json, updated_at=excluded.updated_at",
                        (kind, name, description, payload, now, now))
        except sqlite3.Error as exc:  # pragma: no cover - wrapped by DatabaseManager normally
            raise DatabaseError(str(exc)) from exc

    def get(self, kind: str, name: str, mark_used: bool = True) -> TemplateRecord | None:
        table = _DEDICATED.get(kind)
        if table:
            row = self.db.query_one(f"SELECT * FROM {table} WHERE name=?", (name,))
        else:
            row = self.db.query_one("SELECT * FROM operation_templates WHERE kind=? AND name=?", (kind, name))
        if row is None:
            return None
        if mark_used:
            if table:
                self.db.execute(f"UPDATE {table} SET last_used_at=? WHERE id=?", (utc_now(), row["id"]))
            else:
                self.db.execute("UPDATE operation_templates SET last_used_at=? WHERE id=?", (utc_now(), row["id"]))
        return TemplateRecord.from_row(kind, row)

    def list(self, kind: str) -> list[TemplateRecord]:
        table = _DEDICATED.get(kind)
        if table:
            rows = self.db.query(f"SELECT * FROM {table} ORDER BY name COLLATE NOCASE")
        else:
            rows = self.db.query(
                "SELECT * FROM operation_templates WHERE kind=? ORDER BY name COLLATE NOCASE", (kind,))
        return [TemplateRecord.from_row(kind, r) for r in rows]

    def delete(self, kind: str, name: str) -> None:
        table = _DEDICATED.get(kind)
        if table:
            self.db.execute(f"DELETE FROM {table} WHERE name=?", (name,))
        else:
            self.db.execute("DELETE FROM operation_templates WHERE kind=? AND name=?", (kind, name))

    def recently_used(self, limit: int = 20) -> list[TemplateRecord]:
        """Templates across every kind, most recently touched first (feeds 'Recent Projects')."""
        items: list[TemplateRecord] = []
        for kind, table in _DEDICATED.items():
            items += [TemplateRecord.from_row(kind, r) for r in self.db.query(f"SELECT * FROM {table}")]
        for r in self.db.query("SELECT * FROM operation_templates"):
            items.append(TemplateRecord.from_row(r["kind"], r))
        items.sort(key=lambda t: t.last_used_at or t.updated_at, reverse=True)
        return items[:limit]

    # ------------------------------------------------------------------ management
    def list_all(self, kind: str | None = None, search: str = "") -> list[TemplateRecord]:
        """Templates of every kind (or one kind), optionally filtered by text in name / description / kind."""
        if kind:
            items = self.list(kind)
        else:
            items = []
            for k, table in _DEDICATED.items():
                items += [TemplateRecord.from_row(k, r) for r in self.db.query(f"SELECT * FROM {table}")]
            for r in self.db.query("SELECT * FROM operation_templates"):
                items.append(TemplateRecord.from_row(r["kind"], r))
        needle = search.strip().lower()
        if needle:
            items = [t for t in items if needle in t.name.lower() or needle in (t.description or "").lower()
                     or needle in t.kind.lower()]
        return sorted(items, key=lambda t: (t.kind, t.name.lower()))

    def _require(self, kind: str, name: str) -> TemplateRecord:
        rec = self.get(kind, name, mark_used=False)
        if rec is None:
            raise ValueError(f"The template '{name}' no longer exists.")
        return rec

    def rename(self, kind: str, old: str, new: str) -> None:
        new = self._check_name(new)
        self._require(kind, old)
        if new == old:
            return
        if self.get(kind, new, mark_used=False) is not None:
            raise ValueError(f"A template named '{new}' already exists.")
        table = _DEDICATED.get(kind)
        if table:
            self.db.execute(f"UPDATE {table} SET name=?, updated_at=? WHERE name=?", (new, utc_now(), old))
        else:
            self.db.execute("UPDATE operation_templates SET name=?, updated_at=? WHERE kind=? AND name=?",
                            (new, utc_now(), kind, old))

    def set_description(self, kind: str, name: str, description: str) -> None:
        self._require(kind, name)
        description = (description or "").strip()[:500]
        table = _DEDICATED.get(kind)
        if table:
            self.db.execute(f"UPDATE {table} SET description=?, updated_at=? WHERE name=?",
                            (description, utc_now(), name))
        else:
            self.db.execute("UPDATE operation_templates SET description=?, updated_at=? WHERE kind=? AND name=?",
                            (description, utc_now(), kind, name))

    def unique_name(self, kind: str, base: str) -> str:
        """`base`, or `base (2)`, `base (3)` … whichever is free."""
        name, n = base, 2
        while self.get(kind, name, mark_used=False) is not None:
            name = f"{base} ({n})"
            n += 1
        return name

    def duplicate(self, kind: str, name: str) -> str:
        rec = self._require(kind, name)
        new = self.unique_name(kind, f"{name[:100]} (copy)")
        self.save(kind, new, rec.config, rec.description, overwrite=False)
        return new

    def import_items(self, items: list[TemplateItem], policy: str = "rename") -> dict[str, int]:
        """Add templates from a file. policy: skip (keep mine), overwrite (replace mine), rename (keep both)."""
        if policy not in ("skip", "overwrite", "rename"):
            raise ValueError("Choose skip, overwrite or rename.")
        counts = {"added": 0, "replaced": 0, "renamed": 0, "skipped": 0}
        for it in items:
            it = check_item(it.kind, it.name, it.description, it.config)
            exists = self.get(it.kind, it.name, mark_used=False) is not None
            if not exists:
                self.save(it.kind, it.name, it.config, it.description)
                counts["added"] += 1
            elif policy == "skip":
                counts["skipped"] += 1
            elif policy == "overwrite":
                self.save(it.kind, it.name, it.config, it.description)
                counts["replaced"] += 1
            else:
                self.save(it.kind, self.unique_name(it.kind, it.name[:110]), it.config, it.description, overwrite=False)
                counts["renamed"] += 1
        return counts
