r"""Day 2: build the warehouse from the four source systems.

Run:  .venv\Scripts\python src\build_warehouse.py
      .venv\Scripts\python src\build_warehouse.py --no-postgres     (checks and CSV exports only)

Reads data\raw (made by generate_sources.py), standardises and joins the systems, checks them against each other,
writes every table to data\warehouse_export\*.csv for Power BI, and loads the same tables into PostgreSQL.
If the answer key exists in data\_truth, it also prints how many planted defects the checks caught.
"""
import argparse
import sys
from pathlib import Path

import transform
import warehouse_io

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "data" / "warehouse_export"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-postgres", action="store_true", help="skip the PostgreSQL load")
    args = parser.parse_args(argv)
    try:
        tables = transform.build()
    except FileNotFoundError as error:
        print(f"Missing input: {error}\nRun generate_sources.py first, and check data\\reference.")
        return 1
    EXPORT.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(EXPORT / f"{name}.csv", index=False)
    print("Tables built:")
    for name, frame in tables.items():
        print(f"  {name}: {len(frame)} rows")
    findings = tables["dq_findings"]
    print("\nData quality findings:")
    print(findings.groupby(["system", "defect_type"]).size().to_string())
    if "dq_score" in tables:
        print("\nScore against the answer key:")
        print(tables["dq_score"].to_string(index=False))
    if args.no_postgres:
        print("\nSkipped PostgreSQL (--no-postgres). CSV exports are in data\\warehouse_export.")
        return 0
    cfg = warehouse_io.settings()
    if not cfg["password"]:
        print("\nPOSTGRES_PASSWORD is empty, so PostgreSQL was skipped. Add it to .env and run again.")
        return 1
    try:
        import psycopg
        target = psycopg.connect(**cfg, connect_timeout=10)
    except ImportError:
        print('\nThe psycopg package is missing. Run: .venv\\Scripts\\python -m pip install "psycopg[binary]"')
        return 1
    except Exception as error:
        first = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
        print(f"\nCould not connect to PostgreSQL at {cfg['host']}:{cfg['port']} as {cfg['user']}, database {cfg['dbname']}.")
        print(f"Reason: {first}")
        print("Check that PostgreSQL is running, the database exists, and the password in .env is right.")
        return 1
    try:
        report = warehouse_io.write_tables(target, tables)
    finally:
        target.close()
    problems = [f"{n}: wrote {w} rows but found {f}" for n, w, f in report if w != f]
    print(f"\nLoaded {len(report)} tables into PostgreSQL database {cfg['dbname']}." if not problems else "\nProblems found:")
    for p in problems:
        print(" -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
