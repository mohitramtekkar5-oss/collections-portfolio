"""
clean.py - turn the raw records of one lender file into standard rows, plus an issue list.

Fixes made here (each logged as an issue so nothing is silent):
  - account numbers: matched to the agency master; card numbers that lost their
    16th digit in Excel are recovered by their first 15 digits (only if unique)
  - dates: real dates, 'dd-mm-yyyy' text, Excel serials and bare day numbers
  - bucket: derived from DPD; the lender's label is only a cross-check
  - agent: full name or upper-case short name -> agent_id
"""
from datetime import date, datetime, timedelta

import pandas as pd

from pipeline import config as C
from pipeline.read import is_blank


# ---------------------------------------------------------------- reference data
class Reference:
    """Agency-side lookups, loaded once per run from the database."""

    def __init__(self, conn):
        self.exact, self.prefix = {}, {}
        for lender, account_no, account_id in conn.execute(
                "SELECT lender, account_no, account_id FROM agency_accounts_master"):
            self.exact[(lender, account_no)] = account_id
            if len(account_no) > C.CARD_SIGNIFICANT_DIGITS:
                key = (lender, account_no[:C.CARD_SIGNIFICANT_DIGITS])
                self.prefix.setdefault(key, []).append(account_id)
        self.account_no_of = {v: k[1] for k, v in self.exact.items()}
        self.agent_by_name, self.agent_by_short = {}, {}
        for agent_id, name, short in conn.execute(
                "SELECT agent_id, agent_name, short_name FROM agency_agents"):
            self.agent_by_name[name.strip().lower()] = agent_id
            self.agent_by_short[short.strip().upper()] = agent_id


# ---------------------------------------------------------------- value parsers
def to_text(v):
    if is_blank(v):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def to_digits(v):
    """Account and mobile numbers: numbers stored as numbers become digit strings."""
    if is_blank(v):
        return None
    if isinstance(v, (int, float)):
        return str(int(v))
    s = str(v).strip().replace(" ", "")
    return s[:-2] if s.endswith(".0") else s


def to_int(v):
    if is_blank(v):
        return None
    if isinstance(v, str):
        v = v.replace(",", "").strip()
        if v == "":
            return None
    return int(round(float(v)))


def parse_date(v, report_month):
    """Returns (date or None, how it was stored)."""
    if is_blank(v):
        return None, None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.date(), "date"
    if isinstance(v, date):
        return v, "date"
    if isinstance(v, str):
        s = v.strip()
        for fmt in C.TEXT_DATE_FORMATS:
            try:
                return datetime.strptime(s, fmt).date(), "text"
            except ValueError:
                pass
        if s.isdigit():
            v = int(s)
        else:
            return None, "invalid"
    if isinstance(v, (int, float)) and float(v).is_integer():
        n = int(v)
        if n >= C.EXCEL_SERIAL_MIN:
            return C.EXCEL_EPOCH + timedelta(days=n), "serial"
        if 1 <= n <= 31:                     # bare day number: belongs to the report month
            y, m = map(int, report_month.split("-"))
            try:
                return date(y, m, n), "day_number"
            except ValueError:
                return None, "invalid"
    return None, "invalid"


def bucket_from_dpd(dpd):
    if dpd is None or dpd < 1:
        return None
    for name, lo, hi in C.BUCKET_DPD:
        if dpd >= lo and (hi is None or dpd <= hi):
            return name
    return None


def norm_label(v):
    s = to_text(v)
    return None if s is None else s.upper() if s.isalpha() else s


# ---------------------------------------------------------------- main
def clean_records(lender, report_month, source_file, records, ref):
    cfg = C.LENDERS[lender]
    labels = {norm_label(k): v for k, v in cfg["bucket_labels"].items()}
    rows, issues = [], []

    def issue(rec, check, detail, account_no=None):
        issues.append({"source_row": rec["source_row"], "account_no": account_no,
                       "check_name": check, "severity": C.SEVERITY[check], "detail": detail})

    for rec in records:
        row = {c: None for c in C.STANDARD_COLUMNS}
        row.update(lender=lender, report_month=report_month, source_file=source_file,
                   source_row=rec["source_row"])

        # account number -> account_id
        raw = to_digits(rec.get("account_no"))
        row["account_no_raw"] = raw
        row["account_recovered"] = 0
        if raw is not None:
            account_id = ref.exact.get((lender, raw))
            if account_id:
                row["account_no"], row["account_id"] = raw, account_id
            elif raw.isdigit() and len(raw) > C.CARD_SIGNIFICANT_DIGITS:
                hits = ref.prefix.get((lender, raw[:C.CARD_SIGNIFICANT_DIGITS]), [])
                if len(hits) == 1:
                    row["account_id"] = hits[0]
                    row["account_no"] = ref.account_no_of[hits[0]]
                    row["account_recovered"] = 1
                    issue(rec, "card_number_recovered", f"matched on first {C.CARD_SIGNIFICANT_DIGITS} digits", raw)
                elif len(hits) > 1:
                    issue(rec, "ambiguous_account", f"first {C.CARD_SIGNIFICANT_DIGITS} digits match {len(hits)} accounts", raw)
                else:
                    issue(rec, "unmatched_account", "not in agency master", raw)
            else:
                issue(rec, "unmatched_account", "not in agency master", raw)

        # simple fields
        for f in ["borrower_name", "co_applicant_name", "enterprise_name", "address", "city",
                  "remark", "last_r_code"]:
            row[f] = to_text(rec.get(f))
        row["pincode"] = to_digits(rec.get("pincode"))
        row["mobile"] = to_digits(rec.get("mobile"))
        for f in ["pos", "tos", "emi", "dpd", "paid_amount", "ptp_amount"]:
            row[f] = to_int(rec.get(f))

        # dates
        for f in ["paid_date", "ptp_date"]:
            d, kind = parse_date(rec.get(f), report_month)
            row[f] = d.isoformat() if d else None
            if kind == "invalid":
                issue(rec, "unparsed_date", f"{f}: {rec.get(f)!r}", raw)
            elif kind in ("text", "serial", "day_number"):
                issue(rec, "date_format_fixed", f"{f}: {kind} {rec.get(f)!r} -> {row[f]}", raw)

        # bucket: derived from DPD, lender label only cross-checked
        row["bucket"] = bucket_from_dpd(row["dpd"])
        label = norm_label(rec.get("bucket_label"))
        row["bucket_label"] = label
        if label is None:
            issue(rec, "blank_bucket", f"derived {row['bucket']} from DPD {row['dpd']}", raw)
        elif label not in labels:
            issue(rec, "unknown_bucket_label", f"label {label!r}", raw)
        elif row["bucket"] not in labels[label]:
            issue(rec, "bucket_label_mismatch", f"lender says {label!r}, DPD {row['dpd']} means {row['bucket']}", raw)

        # agent
        agent = to_text(rec.get("agent_raw"))
        row["agent_raw"] = agent
        if agent:
            row["agent_id"] = ref.agent_by_name.get(agent.lower()) or ref.agent_by_short.get(agent.upper())
            if row["agent_id"] is None:
                issue(rec, "unknown_agent", f"agent {agent!r}", raw)

        rows.append(row)
    return rows, issues
