"""Ordered schema migrations.

To add a migration: create mNNN_name.py exposing VERSION (int), NAME (str) and
upgrade(conn) and append the module to MIGRATIONS below. Never edit an applied migration.
"""
from . import m001_initial, m002_audit_summary, m003_automation

MIGRATIONS = [m001_initial, m002_audit_summary, m003_automation]
LATEST_VERSION = max(m.VERSION for m in MIGRATIONS)
