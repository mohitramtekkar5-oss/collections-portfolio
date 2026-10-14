"""
make_lender_files.py - step 4 of the synthetic data generator.

Turns the clean simulation output into the messy monthly Excel files each lender
"sends" the agency: one file per lender per month (5 x 6 = 30 files), each with its
own file name, sheet name, headers, column order and bucket labels
(see generator/lender_formats.py), plus the data-quality quirks from params.py:

  card_no_15_digits   card numbers stored as numbers - Excel zeroes the 16th digit
  duplicate_mobiles   a few rows carry another borrower's mobile
  sheet_name_typo     data sheet misspelt in some months
  junk_sheets         empty / pivot sheets around the data sheet
  header_not_row1     title rows above the header
  ptp_day_number      PTP date written as a bare day number (12, 15)
  blank_bucket        bucket left empty
  mixed_dates         dates as real dates, 'dd-mm-yyyy' text, or bare Excel serials
  agent_short_names   agent written as an upper-case first name ("DHIRAJ")
  duplicate_header    two columns with the same header (Vidyarthi: "PTP" twice)

The lender file shows the LENDER's view: its own payment amounts and dates
(which can disagree with the agency working copy), reversed payments removed,
and card payments placed in the statement cycle the lender booked them to.

Outputs:
  output/lender_files/<lender folder>/<lender file name>.xlsx
  output/lender_files/manifest.csv   - answer key: data sheet, header row, rows, paid mismatches, quirks

Run from the project root:  py -m generator.make_lender_files
"""
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font

from generator import params as P
from generator.lender_formats import FORMATS, DATE_FIELDS

ROOT = Path(__file__).resolve().parent.parent
OUT_CLEAN = ROOT / "output" / "clean"
OUT_FILES = ROOT / "output" / "lender_files"
EPOCH = date(*P.EXCEL_EPOCH)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def file_name(pattern, month):
    d = datetime.strptime(month + "-01", "%Y-%m-%d")
    return pattern.format(Mon=d.strftime("%b"), Month=d.strftime("%B"), mm=d.strftime("%m"),
                          yy=d.strftime("%y"), yyyy=d.strftime("%Y"))


def excel_serial(d):
    return (d - EPOCH).days


def load_inputs():
    text = {"account_no": str, "mobile": str, "pincode": str}
    master = pd.read_csv(OUT_CLEAN / "accounts_master.csv", dtype=text).set_index("account_id")
    am = pd.read_csv(OUT_CLEAN / "accounts_monthly.csv")
    pay = pd.read_csv(OUT_CLEAN / "payments.csv")
    ptp = pd.read_csv(OUT_CLEAN / "ptp_tracker.csv")
    agents = pd.read_csv(OUT_CLEAN / "agents.csv").set_index("agent_id")

    # Lender view of payments: reversed ones removed, lender's own amount and date,
    # card payments in the cycle month the lender booked them to.
    pay = pay[~pay.is_reversed].copy()
    pay["file_month"] = pay.lender_cycle_month.where(pay.lender_cycle_month.notna(), pay.report_month)
    paid = (pay.groupby(["file_month", "account_id"])
            .agg(paid_amount=("lender_file_amount", "sum"), paid_date=("lender_file_date", "max"))
            .reset_index())

    last_ptp = (ptp.sort_values("created_date").groupby(["report_month", "account_id"]).tail(1)
                [["report_month", "account_id", "promised_date", "promised_amount"]]
                .rename(columns={"promised_date": "ptp_date", "promised_amount": "ptp_amount"}))
    return master, am, paid, last_ptp, agents


def build_rows(month, lender, master, am, paid, last_ptp, agents):
    """Canonical rows for one lender-month, before any formatting or quirks."""
    m = am[(am.report_month == month) & (am.lender == lender)].copy()
    m = m.merge(paid[paid.file_month == month].drop(columns="file_month"), on="account_id", how="left")
    m = m.merge(last_ptp[last_ptp.report_month == month].drop(columns="report_month"),
                on="account_id", how="left")
    static = master.loc[m.account_id, ["account_no", "borrower_name", "co_applicant_name",
                                       "enterprise_name", "mobile", "address", "city", "pincode"]]
    m = pd.concat([m.reset_index(drop=True), static.reset_index(drop=True)], axis=1)
    m["agent_full"] = agents.loc[m.assigned_caller_id, "agent_name"].values
    m["agent_short"] = agents.loc[m.assigned_caller_id, "short_name"].values
    m["remark"] = m.call_remarks.fillna("").str.split(" // ").str[0]
    # where the lender's paid amount disagrees with the agency working copy (answer key for reconciliation)
    m["paid_mismatch"] = m.paid_amount.fillna(0).round() != m.total_paid.fillna(0).round()
    return m


def to_date(value):
    if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
        return None
    return date.fromisoformat(str(value)[:10])


def write_file(rng, lender, fmt, month, rows):
    quirks = set(P.RAW_FILE_QUIRKS[lender])
    applied = []
    n = len(rows)

    # ---- values per canonical field
    def col(field):
        return rows[field].tolist() if field in rows else [None] * n

    values = {f: col(f) for _, f in fmt["columns"]}
    values["agent"] = rows["agent_full"].tolist()
    values["bucket"] = [fmt["bucket_labels"][b] for b in rows["bucket"]]
    for f in DATE_FIELDS:
        values[f] = [to_date(v) for v in col(f)]
    for f in ["paid_amount", "ptp_amount"]:
        values[f] = [None if pd.isna(v) else int(v) for v in col(f)]
    for f in ["co_applicant_name", "enterprise_name", "remark"]:
        if f in values:
            values[f] = [None if (v is None or pd.isna(v) or v == "") else v for v in values[f]]

    # ---- quirks
    if "card_no_15_digits" in quirks:
        values["account_no"] = [int(str(a)[:P.CARD_EXCEL_DIGITS] + "0" * (len(str(a)) - P.CARD_EXCEL_DIGITS))
                                for a in values["account_no"]]
        applied.append("card_no_15_digits")
    if "duplicate_mobiles" in quirks and n > 1:
        k = max(1, int(round(n * P.QUIRK_RATES["duplicate_mobiles"])))
        targets = rng.choice(n, size=k, replace=False)
        for t in targets:
            src = int(rng.integers(n))
            values["mobile"][t] = values["mobile"][src if src != t else (t + 1) % n]
        applied.append(f"duplicate_mobiles:{k}")
    if "agent_short_names" in quirks:
        short = rows["agent_short"].tolist()
        flip = rng.random(n) < P.QUIRK_RATES["agent_short_names"]
        values["agent"] = [s if f else a for a, s, f in zip(values["agent"], short, flip)]
        applied.append(f"agent_short_names:{int(flip.sum())}")
    if "blank_bucket" in quirks:
        blank = rng.random(n) < P.QUIRK_RATES["blank_bucket"]
        values["bucket"] = [None if b else v for v, b in zip(values["bucket"], blank)]
        applied.append(f"blank_bucket:{int(blank.sum())}")
    date_style = {f: ["date"] * n for f in DATE_FIELDS}
    if "mixed_dates" in quirks:
        cnt = 0
        for f in DATE_FIELDS:
            for i in range(n):
                if values[f][i] is not None and rng.random() < P.QUIRK_RATES["mixed_dates"]:
                    date_style[f][i] = "text" if rng.random() < P.MIXED_DATE_TEXT_SHARE else "serial"
                    cnt += 1
        applied.append(f"mixed_dates:{cnt}")
    if "ptp_day_number" in quirks:
        cnt = 0
        for i in range(n):
            if values["ptp_date"][i] is not None and rng.random() < P.QUIRK_RATES["ptp_day_number"]:
                date_style["ptp_date"][i] = "day"
                cnt += 1
        applied.append(f"ptp_day_number:{cnt}")

    # ---- sheet name and header position
    sheet = fmt["sheet"]
    if "sheet_name_typo" in quirks and fmt["sheet_typos"] and rng.random() < P.SHEET_TYPO_PCT:
        sheet = fmt["sheet_typos"][int(rng.integers(len(fmt["sheet_typos"])))]
        applied.append(f"sheet_name_typo:{sheet!r}")
    header_row = 1
    if "header_not_row1" in quirks:
        lo, hi = P.QUIRK_RATES["header_row_range"]
        header_row = int(rng.integers(lo, hi + 1))
        applied.append(f"header_not_row1:{header_row}")
    if "duplicate_header" in quirks:
        applied.append("duplicate_header")

    # ---- workbook
    wb = Workbook()
    wb.remove(wb.active)
    for name in fmt["junk_sheets_before"]:
        ws = wb.create_sheet(name)
        if name in ("Summary", "Pivot"):
            ws.append(["Bucket", "Accounts"])
            for label, count in pd.Series(values["bucket"]).value_counts(dropna=False).items():
                ws.append([str(label), int(count)])
    ws = wb.create_sheet(sheet)
    if header_row > 1:
        d = datetime.strptime(month + "-01", "%Y-%m-%d")
        lines = [fmt["title"] or lender.upper(), f"Report month: {d.strftime('%b-%Y')}"]
        for r in range(1, header_row):
            ws.cell(row=r, column=1, value=lines[r - 1] if r - 1 < len(lines) else None)
        ws.cell(row=1, column=1).font = Font(bold=True)
    for c, (header, _) in enumerate(fmt["columns"], start=1):
        ws.cell(row=header_row, column=c, value=header).font = Font(bold=True)

    for i in range(n):
        r = header_row + 1 + i
        for c, (_, field) in enumerate(fmt["columns"], start=1):
            v = values[field][i]
            cell = ws.cell(row=r, column=c)
            if field in DATE_FIELDS and v is not None:
                style = date_style[field][i]
                if style == "text":
                    cell.value = v.strftime("%d-%m-%Y")
                elif style == "serial":
                    cell.value = excel_serial(v)
                elif style == "day":
                    cell.value = v.day
                else:
                    cell.value = v
                    cell.number_format = "dd-mm-yyyy"
            else:
                cell.value = v
                if field == "account_no" and isinstance(v, int):
                    cell.number_format = "0"
    for name in fmt["junk_sheets_after"]:
        wb.create_sheet(name)

    folder = OUT_FILES / slug(lender)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name(fmt["file_name"], month)
    wb.save(path)
    return {"file": str(path.relative_to(ROOT)).replace("\\", "/"), "lender": lender, "report_month": month,
            "data_sheet": sheet, "sheet_order": " | ".join(wb.sheetnames), "header_row": header_row,
            "data_rows": n, "paid_mismatch_rows": int(rows["paid_mismatch"].sum()),
            "quirks_applied": "; ".join(applied)}


def main():
    rng = np.random.default_rng(P.SEED + P.LENDER_FILE_SEED_OFFSET)
    master, am, paid, last_ptp, agents = load_inputs()
    manifest = []
    for month in P.REPORT_MONTHS:
        for lender, fmt in FORMATS.items():
            rows = build_rows(month, lender, master, am, paid, last_ptp, agents)
            manifest.append(write_file(rng, lender, fmt, month, rows))
            print(f"  {manifest[-1]['file']:70s} {len(rows):>5} rows")
    man = pd.DataFrame(manifest)
    man.to_csv(OUT_FILES / "manifest.csv", index=False, encoding="utf-8-sig")
    print(f"\n{len(man)} files, {man.data_rows.sum():,} rows. Manifest: {OUT_FILES / 'manifest.csv'}")
    print(f"Rows where the lender's paid amount disagrees with the agency working copy: "
          f"{man.paid_mismatch_rows.sum():,} - the pipeline's reconciliation check should find these.")


if __name__ == "__main__":
    main()
