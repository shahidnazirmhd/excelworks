"""SQLite persistence layer (metadata and configuration only)."""
from .db_manager import DatabaseManager, DatabaseError

__all__ = ["DatabaseManager", "DatabaseError"]
