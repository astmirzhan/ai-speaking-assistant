"""Small schema upgrades that Base.metadata.create_all() cannot do.

create_all() creates missing tables but never adds columns to a table that already exists.
The server's `attempts` table was created before accounts existed, so on start we add the new
columns if they are missing. Safe to run every time; works on SQLite and PostgreSQL.
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

NEW_COLUMNS = {
    "attempts": [
        ("user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),
        ("practice_session_id", "INTEGER REFERENCES practice_sessions(id) ON DELETE CASCADE"),
    ],
}


def upgrade(engine: Engine) -> list[str]:
    """Add missing columns; returns what was added (for logs and tests)."""
    added = []
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in NEW_COLUMNS.items():
            if table not in tables:
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    added.append(f"{table}.{name}")
    return added
