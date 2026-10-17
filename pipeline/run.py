"""
run.py - command line for the pipeline. Dry run unless --commit is given.

  py -m pipeline.run --month 2026-04                  check every April file, write nothing
  py -m pipeline.run --month 2026-04 --commit         load April (backup first)
  py -m pipeline.run --all --commit                   load every month found
  py -m pipeline.run --month 2026-04 --lender "Udyam Capital"

Exit code 0 = every file passed, 1 = at least one file rejected or failed.
"""
import argparse
import logging
import sys
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

from pipeline import config as C
from pipeline.clean import Reference
from pipeline.db import connect, agency_loaded, PIPELINE_SCHEMA
from pipeline.discover import discover
from pipeline.load import process_file


def setup_logging(log_dir):
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    path = Path(log_dir) / f"run_{datetime.now():%Y%m%d_%H%M%S}.log"
    logger = logging.getLogger("pipeline")
    logger.setLevel(logging.INFO)
    close_logging(logger)
    fh = logging.FileHandler(path, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger, path


def close_logging(logger):
    for h in list(logger.handlers):      # close the file so Windows can move or delete it
        h.close()
        logger.removeHandler(h)


def backup(conn, backup_dir):
    Path(backup_dir).mkdir(parents=True, exist_ok=True)
    path = Path(backup_dir) / f"collections_{datetime.now():%Y%m%d_%H%M%S}.db"
    conn.execute("VACUUM INTO ?", (str(path),))
    return path


def run(months=None, lenders=None, commit=False, db_path=C.DB_PATH, lender_dir=C.LENDER_DIR,
        log_dir=C.LOG_DIR, backup_dir=C.BACKUP_DIR, files=None):
    log, log_path = setup_logging(log_dir)
    conn = connect(db_path)
    if not agency_loaded(conn):
        conn.close()
        close_logging(log)
        raise SystemExit("Agency tables not found. Run first:  py -m pipeline.setup_db")
    conn.executescript(PIPELINE_SCHEMA)

    if files is None:
        files, unknown = discover(lender_dir, months, lenders)
        for u in unknown:
            log.warning(f"Unrecognised file name, skipped: {u}")
    if not files:
        conn.close()
        close_logging(log)
        raise SystemExit("No lender files found for that selection.")

    mode = "COMMIT" if commit else "DRY RUN (nothing will be written - add --commit to load)"
    log.info(f"Mode: {mode}")
    log.info(f"Files: {len(files)}   database: {db_path}")
    backup_path = backup(conn, backup_dir) if commit else None
    if backup_path:
        log.info(f"Backup: {backup_path}")

    ref = Reference(conn)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    log.info("")
    log.info(f"{'month':8s} {'lender':24s} {'sheet':13s} {'hdr':>3s} {'rows':>5s} {'ins':>5s} {'upd':>4s} "
             f"{'same':>5s} {'block':>5s} {'warn':>5s} {'info':>5s}  status")
    for n, lf in enumerate(files, start=1):
        run_id = f"{stamp}-{n:02d}-{uuid.uuid4().hex[:4]}"
        r = process_file(conn, lf, ref, run_id, commit=commit, backup_path=backup_path)
        results.append(r)
        log.info(f"{r['report_month']:8s} {r['lender'][:24]:24s} {str(r['data_sheet'])[:13]!s:13s} "
                 f"{str(r['header_row'] or '-'):>3s} {r['rows_read']:>5} {r['rows_inserted']:>5} "
                 f"{r['rows_updated']:>4} {r['rows_unchanged']:>5} {r['blocking_issues']:>5} "
                 f"{r['warnings']:>5} {r['info']:>5}  {r['status']}")
        if r["status"] in ("REJECTED", "FAILED"):
            log.info(f"         -> {r['message']}")

    # issue summary
    counts = Counter((i["severity"], i["check_name"]) for r in results for i in r["_issues"])
    log.info("")
    log.info("Issues by check (all files):")
    order = {"BLOCKING": 0, "WARNING": 1, "INFO": 2}
    for (sev, name), k in sorted(counts.items(), key=lambda x: (order[x[0][0]], x[0][1])):
        log.info(f"  {sev:8s} {name:26s} {k:>6,}")
    status = Counter(r["status"] for r in results)
    log.info("")
    log.info("Result: " + ", ".join(f"{k} {v}" for k, v in sorted(status.items())))
    log.info(f"Run log: table etl_run_log, issues: table dq_issues, text log: {log_path}")
    conn.close()
    close_logging(log)
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description="Clean and load lender files (dry run unless --commit).")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--month", action="append", help="report month YYYY-MM (repeatable)")
    group.add_argument("--all", action="store_true", help="every month found")
    ap.add_argument("--lender", action="append", help="limit to a lender (repeatable)")
    ap.add_argument("--commit", action="store_true", help="actually write to the database")
    ap.add_argument("--db", default=str(C.DB_PATH))
    args = ap.parse_args(argv)

    if args.lender:
        bad = [l for l in args.lender if l not in C.LENDERS]
        if bad:
            raise SystemExit(f"Unknown lender(s): {bad}. Known: {list(C.LENDERS)}")
    results = run(months=None if args.all else args.month, lenders=args.lender,
                  commit=args.commit, db_path=args.db)
    return 0 if all(r["status"] in ("COMMITTED", "DRY_RUN_OK") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
