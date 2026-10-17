"""
read.py - find the data table inside a lender workbook.

Never trusts the sheet name or the header position: every sheet's first rows are
scanned, and the row containing most of the expected headers wins.
"""
import math
import re

import pandas as pd

from pipeline import config as C


class HeaderNotFound(Exception):
    pass


def is_blank(v):
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return v is pd.NaT


def norm_header(v):
    return "" if is_blank(v) else re.sub(r"\s+", " ", str(v)).strip().lower()


def read_table(path, cfg):
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine="openpyxl")
    expected = {norm_header(h) for h, _ in cfg["columns"]}

    best = None    # (score, sheet name, row index)
    for name, df in sheets.items():
        for i in range(min(C.HEADER_SCAN_ROWS, len(df))):
            cells = {norm_header(v) for v in df.iloc[i].tolist()}
            score = len(expected & cells) / len(expected)
            if best is None or score > best[0]:
                best = (score, name, i)
    if best is None or best[0] < C.HEADER_MATCH_MIN:
        found = f"{best[0]:.0%} on sheet {best[1]!r}" if best else "no data"
        raise HeaderNotFound(f"{path.name}: no row matches {C.HEADER_MATCH_MIN:.0%} of expected headers (best: {found})")
    score, sheet, i = best
    df = sheets[sheet]

    # Map columns by (header, occurrence) so repeated headers ("PTP", "PTP") stay apart
    wanted, counts = {}, {}
    for header, field in cfg["columns"]:
        key = norm_header(header)
        wanted[(key, counts.get(key, 0))] = field
        counts[key] = counts.get(key, 0) + 1
    seen, colmap = {}, {}
    for j, v in enumerate(df.iloc[i].tolist()):
        key = norm_header(v)
        n = seen.get(key, 0)
        seen[key] = n + 1
        if (key, n) in wanted:
            colmap[j] = wanted[(key, n)]
    missing = sorted(set(wanted.values()) - set(colmap.values()))

    records = []
    for idx in range(i + 1, len(df)):
        row = df.iloc[idx].tolist()
        if all(is_blank(v) for v in row):
            continue
        rec = {field: row[j] for j, field in colmap.items()}
        rec["source_row"] = idx + 1          # Excel row number, for the issue log
        records.append(rec)

    return {"sheet": sheet, "header_row": i + 1, "header_score": score,
            "missing_columns": missing, "records": records}
