import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import warehouse_io as w


def test_write_tables_handles_dates_nulls_and_replaces(tmp_path):
    frame = pd.DataFrame({"day": pd.to_datetime(["2025-01-01", "2025-01-02"]), "litres": [10.5, None], "n": [1, 2], "ok": [True, False], "name": ["a", None]})
    con = sqlite3.connect(":memory:")
    for _ in range(2):  # a second run must replace, not append
        report = w.write_tables(con, {"t": frame}, placeholder="?")
    assert report == [("t", 2, 2)]
    assert con.execute("SELECT day, litres, name FROM t ORDER BY day").fetchall() == [("2025-01-01", 10.5, "a"), ("2025-01-02", None, None)]


def test_settings_default_database_and_env_file(tmp_path, monkeypatch):
    for key in ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_DB", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(w, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("POSTGRES_PASSWORD=secret\n", encoding="utf-8")
    cfg = w.settings()
    assert cfg["dbname"] == "fuel_platform" and cfg["password"] == "secret" and cfg["port"] == "5432"
