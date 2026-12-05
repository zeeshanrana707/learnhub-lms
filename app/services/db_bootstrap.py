"""Bootstrap an empty external database (e.g. PostgreSQL) from the bundled SQLite snapshot."""

import os
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.extensions import db


def _coerce_value(val, col_type):
    """Convert raw SQLite column values to strict Python types expected by PostgreSQL."""
    if val is None:
        return None
    if isinstance(col_type, db.Boolean):
        return bool(val)
    if isinstance(col_type, db.DateTime):
        if isinstance(val, datetime):
            return val
        if isinstance(val, str):
            text_val = val.strip()
            if text_val.endswith('Z'):
                text_val = text_val[:-1] + '+00:00'
            return datetime.fromisoformat(text_val)
    if isinstance(col_type, db.Date):
        if isinstance(val, date) and not isinstance(val, datetime):
            return val
        if isinstance(val, str):
            return date.fromisoformat(val.strip()[:10])
    return val


def seed_external_db_from_sqlite(sqlite_path: Path) -> bool:
    """Create all tables in active SQLAlchemy DB and copy rows from sqlite_path if empty."""
    if not sqlite_path.exists():
        return False

    inspector = inspect(db.engine)
    if inspector.has_table('roles'):
        with db.engine.connect() as conn:
            count = conn.execute(text('SELECT COUNT(*) FROM roles')).scalar() or 0
            if count > 0:
                return False

    db.create_all()

    src_conn = sqlite3.connect(str(sqlite_path))
    src_conn.row_factory = sqlite3.Row
    try:
        src_cur = src_conn.cursor()
        src_cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        src_tables = {row[0] for row in src_cur.fetchall()}

        with db.engine.begin() as dest_conn:
            is_postgres = dest_conn.dialect.name == 'postgresql'
            for table in db.metadata.sorted_tables:
                if table.name not in src_tables:
                    continue

                order_clause = ' ORDER BY id ASC' if 'id' in table.c else ''
                src_cur.execute(f'SELECT * FROM "{table.name}"{order_clause}')
                raw_rows = src_cur.fetchall()
                if not raw_rows:
                    continue

                col_types = {col.name: col.type for col in table.columns}
                payload = []
                for row in raw_rows:
                    record = {}
                    for col_name, col_type in col_types.items():
                        if col_name in row.keys():
                            record[col_name] = _coerce_value(row[col_name], col_type)
                    payload.append(record)

                for i in range(0, len(payload), 250):
                    dest_conn.execute(table.insert(), payload[i:i + 250])

                if is_postgres and 'id' in table.c:
                    dest_conn.execute(
                        text(
                            "DO $$ DECLARE seq_name text; BEGIN "
                            f"seq_name := pg_get_serial_sequence('{table.name}', 'id'); "
                            "IF seq_name IS NOT NULL THEN "
                            f"PERFORM setval(seq_name, COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 1), true); "
                            "END IF; END $$;"
                        )
                    )
    finally:
        src_conn.close()

    return True


def ensure_external_db_seeded(app) -> bool:
    """Idempotently initialize an empty remote database on Vercel cold start."""
    uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if not uri or uri.startswith('sqlite'):
        return False

    base_dir = Path(__file__).resolve().parents[2]
    sqlite_path = base_dir / 'instance' / 'lms.db'
    if not sqlite_path.exists():
        return False

    try:
        with app.app_context():
            return seed_external_db_from_sqlite(sqlite_path)
    except (IntegrityError, ProgrammingError):
        # Likely concurrent cold-start initialization by another serverless instance
        return False
    except Exception as exc:
        if app.logger:
            app.logger.warning(f"External DB bootstrap skipped: {exc}")
        return False


if __name__ == '__main__':
    from app import create_app

    flask_app = create_app(os.environ.get('FLASK_ENV', 'production'))
    seeded = ensure_external_db_seeded(flask_app)
    print("External database bootstrapped from instance/lms.db." if seeded else "Database already initialized or SQLite active.")
