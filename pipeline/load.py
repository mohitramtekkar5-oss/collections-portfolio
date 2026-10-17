"""
load.py - the guarded load of ONE lender file, inside ONE transaction.

  BEGIN
    clear staging, insert cleaned rows
    run SQL checks on staging (+ issues found while cleaning)
    any BLOCKING issue  -> ROLLBACK, file rejected
    else compute the change log (inserted / updated / unchanged / deleted)
         upsert staging into lender_monthly
         --commit given -> COMMIT      otherwise (dry run) -> ROLLBACK
  the run log and the issue list are written afterwards, in their own transaction,
  so they survive a rollback.
"""
from datetime import datetime

from pipeline import config as C
from pipeline.checks import run_sql_checks
from pipeline.clean import clean_records
from pipeline.read import read_table, HeaderNotFound

COLS = C.STANDARD_COLUMNS
KEY = ["lender", "report_month", "account_id"]


def _stage(conn, rows):
    conn.execute("DELETE FROM stg_lender_monthly")
    sql = f"INSERT INTO stg_lender_monthly ({', '.join(COLS)}) VALUES ({', '.join('?' for _ in COLS)})"
    conn.executemany(sql, [tuple(r[c] for c in COLS) for r in rows])


def _changes(conn, run_id, lender, month):
    """Compare staging with what is already loaded for this lender-month."""
    diff = " OR ".join(f"t.{c} IS NOT s.{c}" for c in C.TRACKED_COLUMNS)
    same_key = "t.lender = s.lender AND t.report_month = s.report_month AND t.account_id = s.account_id"
    counts = {}
    counts["inserted"] = conn.execute(
        f"SELECT COUNT(*) FROM stg_lender_monthly s WHERE NOT EXISTS (SELECT 1 FROM lender_monthly t WHERE {same_key})").fetchone()[0]
    counts["updated"] = conn.execute(
        f"SELECT COUNT(*) FROM stg_lender_monthly s JOIN lender_monthly t ON {same_key} WHERE {diff}").fetchone()[0]
    counts["unchanged"] = conn.execute(
        f"SELECT COUNT(*) FROM stg_lender_monthly s JOIN lender_monthly t ON {same_key} WHERE NOT ({diff})").fetchone()[0]
    counts["deleted"] = conn.execute(
        f"""SELECT COUNT(*) FROM lender_monthly t WHERE t.lender = ? AND t.report_month = ?
            AND NOT EXISTS (SELECT 1 FROM stg_lender_monthly s WHERE {same_key})""", (lender, month)).fetchone()[0]

    log = "INSERT INTO etl_change_log (run_id, lender, report_month, account_id, change_type, column_name, old_value, new_value) "
    conn.execute(log + f"""SELECT ?, s.lender, s.report_month, s.account_id, 'inserted', NULL, NULL, NULL
                           FROM stg_lender_monthly s WHERE NOT EXISTS (SELECT 1 FROM lender_monthly t WHERE {same_key})""", (run_id,))
    for c in C.TRACKED_COLUMNS:
        conn.execute(log + f"""SELECT ?, s.lender, s.report_month, s.account_id, 'updated', '{c}', t.{c}, s.{c}
                               FROM stg_lender_monthly s JOIN lender_monthly t ON {same_key}
                               WHERE t.{c} IS NOT s.{c}""", (run_id,))
    conn.execute(log + f"""SELECT ?, t.lender, t.report_month, t.account_id, 'deleted', NULL, NULL, NULL
                           FROM lender_monthly t WHERE t.lender = ? AND t.report_month = ?
                           AND NOT EXISTS (SELECT 1 FROM stg_lender_monthly s WHERE {same_key})""", (run_id, lender, month))
    return counts


def _upsert(conn, run_id, lender, month):
    conn.execute("""DELETE FROM lender_monthly WHERE lender = ? AND report_month = ?
                    AND NOT EXISTS (SELECT 1 FROM stg_lender_monthly s
                                    WHERE s.account_id = lender_monthly.account_id)""", (lender, month))
    cols = ", ".join(COLS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in COLS if c not in KEY)
    conn.execute(f"""INSERT INTO lender_monthly ({cols}, loaded_run_id)
                     SELECT {cols}, ? FROM stg_lender_monthly WHERE true
                     ON CONFLICT ({', '.join(KEY)}) DO UPDATE SET {updates}, loaded_run_id = excluded.loaded_run_id""",
                 (run_id,))


def _write_log(conn, run, issues):
    conn.execute("BEGIN")
    cols = list(run)
    conn.execute(f"INSERT INTO etl_run_log ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                 [run[c] for c in cols])
    conn.executemany(
        """INSERT INTO dq_issues (run_id, lender, report_month, source_file, source_row, account_no,
                                  check_name, severity, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(run["run_id"], run["lender"], run["report_month"], run["source_file"], i["source_row"],
          i["account_no"], i["check_name"], i["severity"], i["detail"]) for i in issues])
    conn.execute("COMMIT")


def process_file(conn, lf, ref, run_id, commit=False, backup_path=None):
    """Load one LenderFile. Returns the run-log row (a dict)."""
    source = lf.path.name
    run = {"run_id": run_id, "started_at": datetime.now().isoformat(timespec="seconds"), "finished_at": None,
           "mode": "commit" if commit else "dry_run", "lender": lf.lender, "report_month": lf.report_month,
           "source_file": source, "data_sheet": None, "header_row": None, "rows_read": 0,
           "rows_inserted": 0, "rows_updated": 0, "rows_unchanged": 0, "rows_deleted": 0,
           "blocking_issues": 0, "warnings": 0, "info": 0, "status": None, "message": None,
           "backup_path": str(backup_path) if backup_path else None}
    issues = []
    try:
        table = read_table(lf.path, C.LENDERS[lf.lender])
        run.update(data_sheet=table["sheet"], header_row=table["header_row"], rows_read=len(table["records"]))
        if table["missing_columns"]:
            raise HeaderNotFound(f"columns not found: {table['missing_columns']}")
        rows, issues = clean_records(lf.lender, lf.report_month, source, table["records"], ref)

        conn.execute("BEGIN")
        try:
            _stage(conn, rows)
            issues += run_sql_checks(conn)
            blocking = [i for i in issues if i["severity"] == "BLOCKING"]
            if blocking:
                conn.execute("ROLLBACK")
                names = sorted({i["check_name"] for i in blocking})
                run.update(status="REJECTED", message=f"{len(blocking)} blocking issue(s): {', '.join(names)}")
            else:
                counts = _changes(conn, run_id, lf.lender, lf.report_month)
                _upsert(conn, run_id, lf.lender, lf.report_month)
                run.update(rows_inserted=counts["inserted"], rows_updated=counts["updated"],
                           rows_unchanged=counts["unchanged"], rows_deleted=counts["deleted"])
                conn.execute("DELETE FROM stg_lender_monthly")
                if commit:
                    conn.execute("COMMIT")
                    run.update(status="COMMITTED", message="loaded")
                else:
                    conn.execute("ROLLBACK")
                    run.update(status="DRY_RUN_OK", message="checks passed; nothing written (use --commit to load)")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except HeaderNotFound as e:
        run.update(status="REJECTED", message=str(e))
    except Exception as e:                                   # anything unexpected: file rejected, run continues
        run.update(status="FAILED", message=f"{type(e).__name__}: {e}")

    run["blocking_issues"] = sum(i["severity"] == "BLOCKING" for i in issues)
    run["warnings"] = sum(i["severity"] == "WARNING" for i in issues)
    run["info"] = sum(i["severity"] == "INFO" for i in issues)
    run["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _write_log(conn, run, issues)
    run["_issues"] = issues
    return run
