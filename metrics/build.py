"""
build.py - create the metric views in the database and export each one to CSV for Power BI.

  py -m metrics.build                 build views + export to output/metrics/
  py -m metrics.build --no-export     build views only

Run after:  py -m pipeline.setup_db  and  py -m pipeline.run --all --commit
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

from pipeline import config as C
from pipeline.db import connect, agency_loaded, PIPELINE_SCHEMA

VIEWS_SQL = Path(__file__).resolve().parent / "views.sql"
OUT_DIR = C.ROOT / "output" / "metrics"


def build(db_path=C.DB_PATH, out_dir=OUT_DIR, export=True):
    conn = connect(db_path)
    if not agency_loaded(conn):
        conn.close()
        raise SystemExit("Agency tables not found. Run first:  py -m pipeline.setup_db")
    conn.executescript(PIPELINE_SCHEMA)                                  # pipeline tables, if not loaded yet
    conn.executescript(VIEWS_SQL.read_text(encoding="utf-8-sig"))        # utf-8-sig: ignore a BOM if present
    views = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name LIKE 'v\\_%' ESCAPE '\\' ORDER BY name")]

    counts = {}
    if export:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
    for v in views:
        df = pd.read_sql_query(f"SELECT * FROM {v}", conn)
        counts[v] = len(df)
        if export:
            df.to_csv(Path(out_dir) / f"{v}.csv", index=False, encoding="utf-8-sig")
        print(f"  {v:22s} {len(df):>8,} rows")
    conn.close()
    if export:
        print(f"Exported {len(views)} views to {out_dir}")
    if counts.get("v_dq_by_file", 0) == 0:
        print("Note: v_dq_by_file is empty - load the lender files first:  py -m pipeline.run --all --commit")
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build metric views and export them to CSV.")
    ap.add_argument("--db", default=str(C.DB_PATH))
    ap.add_argument("--no-export", action="store_true")
    args = ap.parse_args(argv)
    build(args.db, export=not args.no_export)


if __name__ == "__main__":
    sys.exit(main())
