"""Small schema upgrades that Base.metadata.create_all() cannot do.

create_all() creates missing tables but never adds columns to a table that already exists.
The server's `attempts` table was created before accounts existed, so on start we add the new
columns if they are missing. practice_sessions.band used to be NOT NULL; the scorer can now
return no overall band (e.g. pronunciation could not be assessed), so the column is made nullable.
Safe to run every time; works on SQLite and PostgreSQL.
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

NEW_COLUMNS = {
    "attempts": [
        ("user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),
        ("practice_session_id", "INTEGER REFERENCES practice_sessions(id) ON DELETE CASCADE"),
    ],
    "practice_sessions": [
        ("status", "VARCHAR(20) NOT NULL DEFAULT 'done'"),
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
        if "practice_sessions" in tables:
            band = next((c for c in inspector.get_columns("practice_sessions") if c["name"] == "band"), None)
            if band is not None and not band["nullable"]:
                _drop_not_null_band(conn, engine.dialect.name)
                added.append("practice_sessions.band nullable")
    return added


def _drop_not_null_band(conn, dialect: str) -> None:
    if dialect != "sqlite":
        conn.execute(text("ALTER TABLE practice_sessions ALTER COLUMN band DROP NOT NULL"))
        return
    # SQLite cannot change a column, so the table is rebuilt with the current model definition.
    # legacy_alter_table keeps attempts.practice_session_id pointing at the name "practice_sessions".
    from app.models import PracticeSession

    columns = ", ".join(c.name for c in PracticeSession.__table__.columns)
    conn.execute(text("PRAGMA legacy_alter_table=ON"))
    conn.execute(text("ALTER TABLE practice_sessions RENAME TO practice_sessions_old"))
    for index in PracticeSession.__table__.indexes:
        conn.execute(text(f"DROP INDEX IF EXISTS {index.name}"))
    PracticeSession.__table__.create(conn)
    conn.execute(text(f"INSERT INTO practice_sessions ({columns}) SELECT {columns} FROM practice_sessions_old"))
    conn.execute(text("DROP TABLE practice_sessions_old"))
    conn.execute(text("PRAGMA legacy_alter_table=OFF"))
