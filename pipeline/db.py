"""
db.py - SQLite connection, schema, and the one-time load of the agency working copy.

Two worlds live in one database:
  agency_*         the agency's own system (loaded once from output/clean/ by setup_db)
  lender_monthly   what the lenders' files say, after cleaning (loaded by the pipeline)
plus the pipeline's own tables: stg_lender_monthly, etl_run_log, dq_issues, etl_change_log.

Run once:  py -m pipeline.setup_db            (add --reset to rebuild from scratch)
"""
import argparse
import math
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline import config as C

# Agency tables loaded from the generator's clean output. The *_latent files are
# ground truth for testing, not agency data, so they are deliberately NOT loaded.
AGENCY_TABLES = {
    "agency_agents": "agents.csv",
    "agency_accounts_master": "accounts_master.csv",
    "agency_accounts_monthly": "accounts_monthly.csv",
    "agency_payments": "payments.csv",
    "agency_ptp_tracker": "ptp_tracker.csv",
    "agency_calls": "calls.csv",
    "agency_field_visits": "field_visits.csv",
    "agency_agent_targets": "agent_targets.csv",
}
AGENCY_KEYS = {
    "agency_agents": ["agent_id"],
    "agency_accounts_master": ["account_id"],
    "agency_accounts_monthly": ["report_month", "account_id"],
    "agency_payments": ["payment_id"],
    "agency_ptp_tracker": ["ptp_id"],
    "agency_calls": ["call_id"],
    "agency_field_visits": ["visit_id"],
    "agency_agent_targets": ["report_month", "agent_id"],
}
TEXT_COLUMNS = {"account_no", "mobile", "pincode"}

_LENDER_COLS = """
    lender TEXT NOT NULL, report_month TEXT NOT NULL, account_id TEXT,
    source_file TEXT, source_row INTEGER, account_no_raw TEXT, account_no TEXT,
    account_recovered INTEGER, borrower_name TEXT, co_applicant_name TEXT, enterprise_name TEXT,
    mobile TEXT, address TEXT, city TEXT, pincode TEXT,
    pos INTEGER, tos INTEGER, emi INTEGER, dpd INTEGER, bucket TEXT, bucket_label TEXT,
    paid_amount INTEGER, paid_date TEXT, agent_raw TEXT, agent_id TEXT,
    ptp_date TEXT, ptp_amount INTEGER, remark TEXT, last_r_code TEXT"""

PIPELINE_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS stg_lender_monthly ({_LENDER_COLS});
CREATE TABLE IF NOT EXISTS lender_monthly ({_LENDER_COLS},
    loaded_run_id TEXT,
    PRIMARY KEY (lender, report_month, account_id));
CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, mode TEXT,
    lender TEXT, report_month TEXT, source_file TEXT, data_sheet TEXT, header_row INTEGER,
    rows_read INTEGER, rows_inserted INTEGER, rows_updated INTEGER, rows_unchanged INTEGER,
    rows_deleted INTEGER, blocking_issues INTEGER, warnings INTEGER, info INTEGER,
    status TEXT, message TEXT, backup_path TEXT);
CREATE TABLE IF NOT EXISTS dq_issues (
    run_id TEXT, lender TEXT, report_month TEXT, source_file TEXT, source_row INTEGER,
    account_no TEXT, check_name TEXT, severity TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS etl_change_log (
    run_id TEXT, lender TEXT, report_month TEXT, account_id TEXT, change_type TEXT,
    column_name TEXT, old_value TEXT, new_value TEXT);
CREATE INDEX IF NOT EXISTS ix_dq_issues_run ON dq_issues (run_id);
CREATE INDEX IF NOT EXISTS ix_change_log_run ON etl_change_log (run_id);
"""


def connect(db_path=C.DB_PATH):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)    # we issue BEGIN / COMMIT ourselves
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def py_value(v):
    """Convert pandas / numpy values into something sqlite3 can store."""
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, np.generic):
        v = v.item()
        if isinstance(v, float) and math.isnan(v):
            return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (pd.Timestamp, datetime, date)):
        return v.isoformat()[:10]
    return v


def sql_type(series):
    if pd.api.types.is_bool_dtype(series):
        return "INTEGER"
    if pd.api.types.is_integer_dtype(series):
        return "INTEGER"
    if pd.api.types.is_float_dtype(series):
        return "REAL"
    return "TEXT"


def agency_loaded(conn):
    row = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='agency_accounts_master'").fetchone()
    return row[0] == 1


def setup(db_path=C.DB_PATH, agency_dir=C.AGENCY_DIR, reset=False):
    db_path = Path(db_path)
    if db_path.exists():
        if not reset:
            raise SystemExit(f"{db_path} already exists. Use --reset to rebuild it (this deletes loaded data).")
        db_path.unlink()
    missing = [f for f in AGENCY_TABLES.values() if not (Path(agency_dir) / f).exists()]
    if missing:
        raise SystemExit(f"Agency files missing in {agency_dir}: {missing}. Run the generator first.")

    conn = connect(db_path)
    conn.execute("BEGIN")
    try:
        for table, file in AGENCY_TABLES.items():
            df = pd.read_csv(Path(agency_dir) / file, dtype={c: str for c in TEXT_COLUMNS})
            cols = [f'"{c}" {"TEXT" if c in TEXT_COLUMNS else sql_type(df[c])}' for c in df.columns]
            keys = ", ".join(AGENCY_KEYS[table])
            conn.execute(f"CREATE TABLE {table} ({', '.join(cols)}, PRIMARY KEY ({keys}))")
            placeholders = ", ".join("?" for _ in df.columns)
            rows = [tuple(py_value(v) for v in r) for r in df.itertuples(index=False, name=None)]
            conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
            print(f"  {table:28s} {len(rows):>8,} rows")
        conn.execute("CREATE INDEX ix_master_lender_no ON agency_accounts_master (lender, account_no)")
        conn.execute("COMMIT")
        conn.executescript(PIPELINE_SCHEMA)
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        db_path.unlink(missing_ok=True)
        raise
    conn.close()
    print(f"Database ready: {db_path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Create the SQLite database and load the agency working copy.")
    ap.add_argument("--db", default=str(C.DB_PATH))
    ap.add_argument("--reset", action="store_true", help="delete and rebuild an existing database")
    args = ap.parse_args(argv)
    setup(args.db, reset=args.reset)


if __name__ == "__main__":
    sys.exit(main())
