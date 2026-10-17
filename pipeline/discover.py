"""
discover.py - find lender files and work out lender + report month from the file name.
"""
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pipeline import config as C


@dataclass
class LenderFile:
    lender: str
    report_month: str      # YYYY-MM
    path: Path


def month_from_name(name, cfg):
    m = re.match(cfg["file_pattern"], name)
    if not m:
        return None
    return datetime.strptime(m.group("m"), cfg["month_format"]).strftime("%Y-%m")


def discover(lender_dir=C.LENDER_DIR, months=None, lenders=None):
    """Return (files to process, unrecognised file names)."""
    found, unknown = [], []
    for lender, cfg in C.LENDERS.items():
        if lenders and lender not in lenders:
            continue
        folder = Path(lender_dir) / cfg["folder"]
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.xlsx")):
            if path.name.startswith("~$"):          # Excel lock file of an open workbook
                continue
            month = month_from_name(path.name, cfg)
            if month is None:
                unknown.append(str(path))
            elif months is None or month in months:
                found.append(LenderFile(lender, month, path))
    found.sort(key=lambda f: (f.report_month, f.lender))
    return found, unknown
