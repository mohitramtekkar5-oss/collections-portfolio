"""
Tests for the lender-file pipeline, graded against the generator's answer key:
  output/lender_files/manifest.csv   (sheet, header row, row count, paid mismatches per file)
  output/clean/*.csv                 (the true accounts, buckets, promises and agents)

Run from the project root:  py -m pytest -q
"""
import shutil
import sqlite3

import openpyxl
import pandas as pd
import pytest

from pipeline import config as C
from pipeline.clean import Reference, clean_records
from pipeline.db import setup
from pipeline.discover import discover, LenderFile
from pipeline.read import read_table
from pipeline.run import run

MANIFEST_PATH = C.LENDER_DIR / "manifest.csv"
if not MANIFEST_PATH.exists():
    pytest.skip("generator output not found - run the generator first", allow_module_level=True)

MANIFEST = pd.read_csv(MANIFEST_PATH)
MANIFEST["name"] = MANIFEST.file.str.split("/").str[-1]
IDS = [f"{r.report_month}-{r.lender.split()[0]}" for r in MANIFEST.itertuples()]


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def base_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "base.db"
    setup(path)
    return path


@pytest.fixture
def fresh_db(base_db, tmp_path):
    path = tmp_path / "test.db"
    shutil.copy(base_db, path)
    return path


@pytest.fixture(scope="session")
def truth():
    am = pd.read_csv(C.AGENCY_DIR / "accounts_monthly.csv")
    ptp = pd.read_csv(C.AGENCY_DIR / "ptp_tracker.csv")
    last_ptp = ptp.sort_values("created_date").groupby(["report_month", "account_id"]).tail(1)
    return {"monthly": am.set_index(["report_month", "account_id"]),
            "ptp_date": last_ptp.set_index(["report_month", "account_id"]).promised_date.to_dict()}


@pytest.fixture(scope="session")
def cleaned(base_db):
    """Read and clean every file once; tests then inspect the results."""
    conn = sqlite3.connect(base_db)
    ref = Reference(conn)
    files, _ = discover()
    out = {}
    for lf in files:
        table = read_table(lf.path, C.LENDERS[lf.lender])
        rows, issues = clean_records(lf.lender, lf.report_month, lf.path.name, table["records"], ref)
        out[lf.path.name] = {"lf": lf, "table": table, "rows": pd.DataFrame(rows), "issues": issues}
    conn.close()
    return out


@pytest.fixture(scope="session")
def loaded(base_db, tmp_path_factory):
    """Commit every file into a copy of the database."""
    d = tmp_path_factory.mktemp("loaded")
    path = d / "loaded.db"
    shutil.copy(base_db, path)
    results = run(months=None, commit=True, db_path=path, log_dir=d / "logs", backup_dir=d / "backups")
    return path, results


# ---------------------------------------------------------------- reading
def test_every_file_discovered():
    files, unknown = discover()
    assert unknown == []
    found = {(f.lender, f.report_month, f.path.name) for f in files}
    expected = {(r.lender, r.report_month, r.name) for r in MANIFEST.itertuples()}
    assert found == expected


@pytest.mark.parametrize("i", range(len(MANIFEST)), ids=IDS)
def test_finds_data_sheet_and_header_row(cleaned, i):
    m = MANIFEST.iloc[i]
    t = cleaned[m["name"]]["table"]
    assert t["sheet"] == m.data_sheet, "picked the wrong sheet"
    assert t["header_row"] == m.header_row, "picked the wrong header row"
    assert t["missing_columns"] == []


@pytest.mark.parametrize("i", range(len(MANIFEST)), ids=IDS)
def test_reads_every_row(cleaned, i):
    m = MANIFEST.iloc[i]
    assert len(cleaned[m["name"]]["rows"]) == m.data_rows


# ---------------------------------------------------------------- cleaning, graded against the truth
def test_every_account_matched_to_the_right_account(cleaned, truth):
    for name, c in cleaned.items():
        lf, rows = c["lf"], c["rows"]
        assert rows.account_id.notna().all(), f"{name}: unmatched accounts"
        expected = set(truth["monthly"].loc[lf.report_month].query("lender == @lf.lender").index)
        assert set(rows.account_id) == expected, f"{name}: wrong account set"
        assert not [i for i in c["issues"] if i["severity"] == "BLOCKING"], f"{name}: blocking issue while cleaning"


def test_cut_card_numbers_recovered(cleaned, base_db):
    conn = sqlite3.connect(base_db)
    master = dict(conn.execute("SELECT account_id, account_no FROM agency_accounts_master"))
    conn.close()
    recovered = 0
    for c in cleaned.values():
        if c["lf"].lender != "Northbank Cards":
            continue
        rows = c["rows"]
        assert (rows.account_no == rows.account_id.map(master)).all()
        assert (rows.account_no_raw.str.len() == 16).all() and (rows.account_no_raw.str[-1] == "0").all()
        recovered += rows.account_recovered.sum()
    assert recovered > 0


def test_bucket_derived_from_dpd_matches_agency(cleaned, truth):
    for name, c in cleaned.items():
        rows = c["rows"]
        true_bucket = [truth["monthly"].loc[(r.report_month, r.account_id), "bucket"] for r in rows.itertuples()]
        assert list(rows.bucket) == true_bucket, f"{name}: bucket differs from agency"


def test_ptp_dates_parsed_in_every_format(cleaned, truth):
    checked = 0
    for name, c in cleaned.items():
        for r in c["rows"].itertuples():
            got = None if pd.isna(r.ptp_date) else r.ptp_date
            assert got == truth["ptp_date"].get((r.report_month, r.account_id)), \
                f"{name} row {r.source_row}: ptp_date {got}"
            checked += got is not None
        assert not [i for i in c["issues"] if i["check_name"] == "unparsed_date"], f"{name}: unparsed dates"
    assert checked > 0


def test_agents_resolved_from_full_and_short_names(cleaned, truth):
    for name, c in cleaned.items():
        rows = c["rows"]
        expected = [truth["monthly"].loc[(r.report_month, r.account_id), "assigned_caller_id"] for r in rows.itertuples()]
        assert list(rows.agent_id) == expected, f"{name}: agent mapping wrong"
    short = sum((c["rows"].agent_raw.str.isupper()).sum() for c in cleaned.values())
    assert short > 0, "test data should contain short names"


# ---------------------------------------------------------------- loading
def test_all_files_commit(loaded):
    _, results = loaded
    assert {r["status"] for r in results} == {"COMMITTED"}


def test_reconciliation_finds_every_paid_mismatch(loaded):
    path, _ = loaded
    conn = sqlite3.connect(path)
    found = dict(conn.execute("""SELECT source_file, COUNT(*) FROM dq_issues
                                 WHERE check_name = 'paid_amount_mismatch' GROUP BY source_file"""))
    conn.close()
    for r in MANIFEST.itertuples():
        assert found.get(r.name, 0) == r.paid_mismatch_rows, r.name
    assert sum(found.values()) == MANIFEST.paid_mismatch_rows.sum()


def test_commit_takes_a_backup_first(fresh_db, tmp_path):
    backups = tmp_path / "backups"
    results = run(months=["2026-04"], lenders=["Udyam Capital"], commit=True, db_path=fresh_db,
                  log_dir=tmp_path, backup_dir=backups)
    saved = list(backups.glob("*.db"))
    assert len(saved) == 1 and results[0]["backup_path"] == str(saved[0])
    conn = sqlite3.connect(saved[0])
    assert conn.execute("SELECT COUNT(*) FROM lender_monthly").fetchone()[0] == 0, "backup is taken BEFORE loading"
    conn.close()


def test_reload_is_idempotent(loaded, tmp_path):
    path, _ = loaded
    results = run(months=["2026-04"], commit=True, db_path=path, log_dir=tmp_path, backup_dir=tmp_path)
    for r in results:
        assert r["status"] == "COMMITTED"
        assert (r["rows_inserted"], r["rows_updated"], r["rows_deleted"]) == (0, 0, 0)
        assert r["rows_unchanged"] == r["rows_read"]


def test_dry_run_writes_nothing_but_the_log(fresh_db, tmp_path):
    backups = tmp_path / "backups"
    results = run(months=["2026-05"], commit=False, db_path=fresh_db, log_dir=tmp_path, backup_dir=backups)
    conn = sqlite3.connect(fresh_db)
    assert conn.execute("SELECT COUNT(*) FROM lender_monthly").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM etl_change_log").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM etl_run_log WHERE status = 'DRY_RUN_OK'").fetchone()[0] == len(results)
    conn.close()
    assert not backups.exists(), "dry run should not take a backup"


def _corrupt_copy(tmp_path, file_name, header, row_offset, value):
    m = MANIFEST[MANIFEST.name == file_name].iloc[0]
    src = C.ROOT / m.file
    dst = tmp_path / file_name
    wb = openpyxl.load_workbook(src)
    ws = wb[m.data_sheet]
    col = next(c.column for c in ws[int(m.header_row)] if c.value == header)
    ws.cell(row=int(m.header_row) + row_offset, column=col, value=value)
    wb.save(dst)
    return m, dst


def test_blocking_issue_rolls_back_the_whole_file(fresh_db, tmp_path):
    m, bad = _corrupt_copy(tmp_path, "VEF_ALLOC_042026.xlsx", "TOS", 1, 1)       # TOS = 1 < POS
    lf = LenderFile(m.lender, m.report_month, bad)
    results = run(commit=True, db_path=fresh_db, log_dir=tmp_path, backup_dir=tmp_path, files=[lf])
    assert results[0]["status"] == "REJECTED"
    conn = sqlite3.connect(fresh_db)
    assert conn.execute("SELECT COUNT(*) FROM lender_monthly").fetchone()[0] == 0, "nothing may be loaded"
    assert conn.execute("SELECT COUNT(*) FROM stg_lender_monthly").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dq_issues WHERE check_name = 'pos_gt_tos'").fetchone()[0] == 1
    assert conn.execute("SELECT status FROM etl_run_log").fetchone()[0] == "REJECTED"
    conn.close()


def test_unknown_account_is_blocking(fresh_db, tmp_path):
    m, bad = _corrupt_copy(tmp_path, "KPC_PL_2026-04.xlsx", "Account Number", 5, "KPC0000000000")
    lf = LenderFile(m.lender, m.report_month, bad)
    results = run(commit=True, db_path=fresh_db, log_dir=tmp_path, backup_dir=tmp_path, files=[lf])
    assert results[0]["status"] == "REJECTED"
    assert any(i["check_name"] == "unmatched_account" for i in results[0]["_issues"])


def test_one_bad_file_does_not_block_the_others(fresh_db, tmp_path):
    m, bad = _corrupt_copy(tmp_path, "VEF_ALLOC_042026.xlsx", "TOS", 1, 1)
    good, _ = discover(months=["2026-04"], lenders=["Udyam Capital"])
    files = [LenderFile(m.lender, m.report_month, bad)] + good
    results = run(commit=True, db_path=fresh_db, log_dir=tmp_path, backup_dir=tmp_path, files=files)
    assert [r["status"] for r in results] == ["REJECTED", "COMMITTED"]


def test_unreadable_layout_is_rejected(fresh_db, tmp_path):
    path = tmp_path / "KPC_PL_2026-04.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["something", "else", "entirely"])
    wb.active.append([1, 2, 3])
    wb.save(path)
    results = run(commit=True, db_path=fresh_db, log_dir=tmp_path, backup_dir=tmp_path,
                  files=[LenderFile("Konkan Personal Credit", "2026-04", path)])
    assert results[0]["status"] == "REJECTED"
    assert "expected headers" in results[0]["message"]
