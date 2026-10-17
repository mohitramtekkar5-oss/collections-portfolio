"""
Tests for the metrics layer. Every SQL view is cross-checked against an independent
pandas calculation on the generator's CSVs, and the early-warning flags against the
generator's hidden ground truth (accounts_monthly_latent.csv).

Run from the project root:  py -m pytest -q
"""
import sqlite3

import pandas as pd
import pytest

from generator import params as GP
from metrics.build import build
from pipeline import config as C
from pipeline.db import setup
from pipeline.run import run

if not (C.AGENCY_DIR / "accounts_monthly.csv").exists():
    pytest.skip("generator output not found - run the generator first", allow_module_level=True)


def next_month(m):
    y, mo = map(int, m.split("-"))
    return f"{y + mo // 12}-{mo % 12 + 1:02d}"


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def db(tmp_path_factory):
    d = tmp_path_factory.mktemp("metrics")
    path = d / "metrics.db"
    setup(path)
    run(months=None, commit=True, db_path=path, log_dir=d / "logs", backup_dir=d / "backups")
    counts = build(path, out_dir=d / "export")
    return {"path": path, "export": d / "export", "counts": counts}


@pytest.fixture(scope="module")
def q(db):
    conn = sqlite3.connect(db["path"])
    yield lambda sql: pd.read_sql_query(sql, conn)
    conn.close()


@pytest.fixture(scope="module")
def csv():
    d = C.AGENCY_DIR
    return {
        "am": pd.read_csv(d / "accounts_monthly.csv"),
        "pay": pd.read_csv(d / "payments.csv"),
        "ptp": pd.read_csv(d / "ptp_tracker.csv"),
        "calls": pd.read_csv(d / "calls.csv"),
        "tgt": pd.read_csv(d / "agent_targets.csv"),
        "latent": pd.read_csv(d / "accounts_monthly_latent.csv"),
    }


# ---------------------------------------------------------------- build / export
def test_every_view_exported(db):
    files = {p.stem for p in db["export"].glob("v_*.csv")}
    assert files == set(db["counts"]) and len(files) == 13
    for view, n in db["counts"].items():
        assert len(pd.read_csv(db["export"] / f"{view}.csv")) == n, view


def test_working_days_match_the_calendar(q):
    cal = q("SELECT report_month, working_days FROM v_calendar").set_index("report_month").working_days
    for m in GP.REPORT_MONTHS:
        assert cal[m] == len(GP.working_days(m)), m


# ---------------------------------------------------------------- portfolio
def test_resolution_and_collection_efficiency_match_pandas(q, csv):
    sql = q("""SELECT bucket, SUM(accounts) a, SUM(resolved_accounts) r, SUM(resolved_pos) rp, SUM(pos) p,
                      SUM(collected) c, SUM(overdue_amount) o
               FROM v_portfolio_monthly GROUP BY bucket""").set_index("bucket")
    am = csv["am"]
    for b, g in am.groupby("bucket"):
        assert sql.loc[b, "a"] == len(g)
        assert sql.loc[b, "r"] == g.resolved.sum()
        assert sql.loc[b, "rp"] == g.pos[g.resolved].sum()
        assert sql.loc[b, "c"] == g.total_paid.sum()
        assert sql.loc[b, "o"] == g.overdue_amount.sum()
    rate = sql.r / sql.a
    assert list(rate.loc[GP.BUCKETS]) == sorted(rate, reverse=True), "resolution must fall from X to NPA"


def test_roll_matrix_is_complete_and_correct(q, csv):
    mx = q("SELECT * FROM v_roll_matrix")
    assert "missing" not in set(mx.to_state), "every account must either appear next month or have an exit reason"
    am = csv["am"]
    key = am.set_index(["report_month", "account_id"]).bucket.to_dict()
    am = am[am.report_month != GP.REPORT_MONTHS[-1]].copy()
    am["to_state"] = [key.get((next_month(m), a)) or w
                      for m, a, w in zip(am.report_month, am.account_id, am.withdrawn_after)]
    expected = am.groupby(["report_month", "product", "bucket", "to_state"]).size()
    got = mx.set_index(["report_month", "product", "from_bucket", "to_state"]).accounts
    got.index.names = expected.index.names
    pd.testing.assert_series_equal(got.sort_index(), expected.sort_index(), check_names=False)


# ---------------------------------------------------------------- agents
def test_caller_scorecard_matches_pandas(q, csv):
    v = q("SELECT * FROM v_caller_monthly").set_index(["report_month", "agent_id"])
    calls, ptp, pay, tgt = csv["calls"], csv["ptp"], csv["pay"], csv["tgt"]
    contact = calls.r_code.isin(["PTP", "CB", "RTP", "PAID"])
    att = calls.groupby(["report_month", "caller_id"]).size()
    con = calls[contact].groupby(["report_month", "caller_id"]).size()
    kept = ptp[ptp.status == "kept"].groupby(["report_month", "agent_id"]).size()
    due = ptp.groupby(["report_month", "agent_id"]).size()
    valid = pay[~pay.is_reversed]
    reg = valid[valid.txn_pay_type != "Settle"].groupby(["report_month", "credited_caller_id"]).amount.sum()
    t = tgt[tgt.target_type == "collection_inr"].set_index(["report_month", "agent_id"]).target_value
    for k, row in v.iterrows():
        assert row.attempts == att[k]
        assert row.contacts == con[k]
        assert row.ptps_due == due[k] and row.ptps_kept == kept.get(k, 0)
        assert row.collected_regular == reg.get(k, 0)
        assert row.target == t[k]
        assert row.achievement == pytest.approx(reg.get(k, 0) / t[k], abs=1e-4)


def test_ptp_summary_matches_pandas(q, csv):
    v = q("SELECT bucket, SUM(ptps_due) due, SUM(ptps_kept) kept, SUM(ptps_partly_kept) partly, SUM(ptps_broken) broken "
          "FROM v_ptp_summary GROUP BY bucket").set_index("bucket")
    ptp = csv["ptp"].merge(csv["am"][["report_month", "account_id", "bucket"]], on=["report_month", "account_id"])
    assert v.due.sum() == len(csv["ptp"])
    for b, g in ptp.groupby("bucket"):
        assert (v.loc[b, "due"], v.loc[b, "kept"], v.loc[b, "partly"], v.loc[b, "broken"]) == (
            len(g), (g.status == "kept").sum(), (g.status == "partly_kept").sum(), (g.status == "broken").sum())
    rate = v.kept / v.due
    assert list(rate.loc[GP.BUCKETS]) == sorted(rate, reverse=True), "kept rate must fall from X to NPA"


def test_planted_star_beats_planted_weak_caller(q):
    ach = q("""SELECT agent_id, 1.0 * SUM(collected_regular) / SUM(target) AS ach
               FROM v_caller_monthly GROUP BY agent_id""").set_index("agent_id").ach
    latent = pd.read_csv(C.AGENCY_DIR / "agents_latent.csv").set_index("agent_id").profile
    star, weak = latent[latent == "star"].index, latent[latent == "weak"].index
    star_caller = [a for a in star if a.startswith("TC")][0]
    weak_caller = [a for a in weak if a.startswith("TC")][0]
    assert ach[star_caller] > 1.0 > ach[weak_caller]


def test_visited_b2plus_accounts_resolve_more(q):
    r = q("""SELECT 1.0 * SUM(b2plus_visited_resolved) / SUM(b2plus_visited) AS v,
                    1.0 * SUM(b2plus_unvisited_resolved) / SUM(b2plus_unvisited) AS nv FROM v_fos_monthly""").iloc[0]
    assert r.v > r.nv


# ---------------------------------------------------------------- early warning
def test_ews_flags_match_generator_ground_truth(q, csv):
    f = q("""SELECT report_month, account_id, bucket, flag_broken_ptp, flag_rnr_streak, flag_no_visit
             FROM v_ews_flags""")
    lat = csv["latent"].set_index(["report_month", "account_id"])
    j = f.join(lat, on=["report_month", "account_id"])
    assert len(j) == len(f) and j.ews_broken_ptp_2plus.notna().all()
    assert (j.flag_broken_ptp.astype(bool) == j.ews_broken_ptp_2plus.astype(bool)).all()
    assert (j.flag_rnr_streak.astype(bool) == j.ews_rnr_streak_5plus.astype(bool)).all(), \
        "SQL gaps-and-islands RNR streak differs from the generator"
    assert (j.flag_no_visit.astype(bool) == j.ews_no_visit_b2plus.astype(bool)).all()


def test_every_flag_shows_lift_within_every_bucket(q):
    bt = q("""SELECT flag, bucket,
                     1.0 * SUM(flagged_unresolved_next) / SUM(flagged_accounts) AS flagged,
                     1.0 * SUM(unflagged_unresolved_next) / SUM(unflagged_accounts) AS unflagged
              FROM v_ews_backtest GROUP BY flag, bucket""")
    assert len(bt) == 14
    weak = bt[~(bt.flagged > bt.unflagged)]
    assert weak.empty, f"no lift for:\n{weak}"


def test_ews_backtest_uses_next_month_only(q, csv):
    """The target must come from the following month's row, never the same month."""
    f = q("SELECT report_month, account_id, unresolved_next, in_book_next_month FROM v_ews_flags")
    res = csv["am"].set_index(["report_month", "account_id"]).resolved.to_dict()
    f = f[f.in_book_next_month == 1]
    expected = [int(not res[(next_month(m), a)]) for m, a in zip(f.report_month, f.account_id)]
    assert list(f.unresolved_next) == expected
    assert not (f.report_month == GP.REPORT_MONTHS[-1]).any(), "last month has no next month to test against"


# ---------------------------------------------------------------- data quality
def test_dq_view_reports_the_reconciliation_gaps(q):
    manifest = pd.read_csv(C.LENDER_DIR / "manifest.csv")
    n = q("SELECT SUM(issues) n FROM v_dq_by_file WHERE check_name = 'paid_amount_mismatch'").n[0]
    assert n == manifest.paid_mismatch_rows.sum()
    files = q("SELECT COUNT(DISTINCT source_file) n FROM v_dq_by_file").n[0]
    assert files == len(manifest)


def test_attribution_gap_matches_payments(q, csv):
    valid = csv["pay"][~csv["pay"].is_reversed]
    differs = (valid.credited_caller_id != valid.assigned_caller_id).sum()
    assert q("SELECT SUM(payments_credited_elsewhere) n FROM v_attribution_gap").n[0] == differs
