r"""Connection settings and table writing for the warehouse (PostgreSQL)."""
import os
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def settings():
    """Connection settings from the environment or the .env file. The password is never printed."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return {
        "host": os.environ.get("POSTGRES_HOST", "localhost"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "user": os.environ.get("POSTGRES_USER", "postgres"),
        "dbname": os.environ.get("POSTGRES_DB", "fuel_platform"),
        "password": os.environ.get("POSTGRES_PASSWORD", ""),
    }


def sql_type(series):
    if pd.api.types.is_datetime64_any_dtype(series):
        return "DATE"
    if pd.api.types.is_bool_dtype(series):
        return "BOOLEAN"
    if pd.api.types.is_integer_dtype(series):
        return "BIGINT"
    if pd.api.types.is_float_dtype(series):
        return "DOUBLE PRECISION"
    return "TEXT"


def clean_value(value):
    if value is None or (not isinstance(value, (str, bool)) and pd.isna(value)):
        return None
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    return value.item() if hasattr(value, "item") else value


def write_tables(target, tables, placeholder="%s"):
    """Replace each table in the target database. Returns [(name, rows written, rows now in the database)]."""
    cursor = target.cursor()
    report = []
    for name, frame in tables.items():
        columns = ", ".join(f'"{c}" {sql_type(frame[c])}' for c in frame.columns)
        cursor.execute(f'DROP TABLE IF EXISTS "{name}"')
        cursor.execute(f'CREATE TABLE "{name}" ({columns})')
        if len(frame):
            marks = ", ".join([placeholder] * len(frame.columns))
            names = ", ".join(f'"{c}"' for c in frame.columns)
            rows = [tuple(clean_value(v) for v in row) for row in frame.itertuples(index=False, name=None)]
            cursor.executemany(f'INSERT INTO "{name}" ({names}) VALUES ({marks})', rows)
        cursor.execute(f'SELECT COUNT(*) FROM "{name}"')
        report.append((name, len(frame), cursor.fetchone()[0]))
    target.commit()
    return report
