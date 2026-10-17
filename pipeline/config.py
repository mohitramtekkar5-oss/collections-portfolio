"""
config.py - everything the pipeline needs to know about the lenders' files.

This is the pipeline's OWN configuration, written by looking at the files - it does
not import anything from generator/. In real life an analyst writes this mapping once
per lender and updates it when a lender changes its layout.
"""
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LENDER_DIR = ROOT / "output" / "lender_files"     # incoming lender files
AGENCY_DIR = ROOT / "output" / "clean"            # agency working copy (system of record)
DB_PATH = ROOT / "data" / "collections.db"
BACKUP_DIR = ROOT / "backups"
LOG_DIR = ROOT / "logs"

# ---------------------------------------------------------------- reading
HEADER_SCAN_ROWS = 10        # look for the header in the first 10 rows of every sheet
HEADER_MATCH_MIN = 0.70      # a row is the header if it contains >= 70% of the expected headers

# ---------------------------------------------------------------- cleaning
EXCEL_EPOCH = date(1899, 12, 30)   # Excel serial day 0 (Windows date system)
EXCEL_SERIAL_MIN = 30000           # whole numbers >= 30000 are Excel serial dates (1982 onwards)
TEXT_DATE_FORMATS = ["%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d"]
CARD_SIGNIFICANT_DIGITS = 15       # Excel keeps 15 significant digits; longer numbers lose the rest
MOBILE_DIGITS = 10

# Agency operational buckets, derived from DPD. The lender's own bucket column is only a cross-check.
BUCKET_DPD = [("X", 1, 30), ("B1", 31, 60), ("B2", 61, 90), ("B3", 91, 120), ("NPA", 121, None)]

# ---------------------------------------------------------------- checks
# BLOCKING: any failure rolls the whole file back.  WARNING: logged, file still loads.
# INFO: a fix the pipeline made, logged for audit.
SEVERITY = {
    "unmatched_account": "BLOCKING",         # account number not found in the agency master
    "ambiguous_account": "BLOCKING",         # cut card number matches more than one account
    "not_allocated_this_month": "BLOCKING",  # account exists but was not allocated to us this month
    "duplicate_account_row": "BLOCKING",     # same account twice in one file
    "pos_gt_tos": "BLOCKING",                # principal greater than total outstanding
    "missing_required": "BLOCKING",          # account no, POS, TOS or DPD empty
    "bucket_label_mismatch": "WARNING",      # lender's bucket label disagrees with DPD
    "unknown_bucket_label": "WARNING",
    "blank_bucket": "WARNING",
    "unknown_agent": "WARNING",
    "invalid_mobile": "WARNING",
    "duplicate_mobile": "WARNING",           # same mobile on two accounts - business decides who owns it
    "unparsed_date": "WARNING",
    "paid_amount_mismatch": "WARNING",       # lender's paid amount differs from the agency working copy
    "card_number_recovered": "INFO",
    "date_format_fixed": "INFO",
}
REQUIRED_FIELDS = ["account_no", "pos", "tos", "dpd"]

# Columns compared when a file is loaded again (change log)
TRACKED_COLUMNS = ["pos", "tos", "emi", "dpd", "bucket", "paid_amount", "paid_date",
                   "agent_id", "ptp_date", "ptp_amount", "mobile"]

# ---------------------------------------------------------------- lenders
# columns: (header in the lender's file, standard field). Order matters only for
# repeated headers - Vidyarthi has two columns both headed "PTP" (date, then amount).
LENDERS = {
    "Northbank Cards": {
        "folder": "northbank_cards", "product": "Card",
        "file_pattern": r"^NB_Cards_Alloc_(?P<m>[A-Za-z]{3}\d{2})\.xlsx$", "month_format": "%b%y",
        "columns": [
            ("CARD NO", "account_no"), ("CUSTOMER NAME", "borrower_name"), ("MOBILE NO", "mobile"),
            ("CITY", "city"), ("PINCODE", "pincode"), ("PRIN BAL", "pos"), ("CURR BAL", "tos"),
            ("MIN DUE", "emi"), ("DPD", "dpd"), ("BKT", "bucket_label"), ("PAYMENT AMT", "paid_amount"),
            ("PAYMENT DT", "paid_date"), ("AGENT", "agent_raw"), ("PTP DT", "ptp_date"),
            ("PTP AMT", "ptp_amount"), ("REMARKS", "remark"),
        ],
        "bucket_labels": {"0": ["X"], "1": ["B1"], "2": ["B2"], "3": ["B3"], "WO": ["NPA"]},
    },
    "Sahyadri Home Finance": {
        "folder": "sahyadri_home_finance", "product": "Home",
        "file_pattern": r"^SHF Allocation (?P<m>[A-Za-z]+ \d{4})\.xlsx$", "month_format": "%B %Y",
        "columns": [
            ("Loan Account No", "account_no"), ("Borrower", "borrower_name"),
            ("Co-Borrower", "co_applicant_name"), ("Contact", "mobile"),
            ("Property Address", "address"), ("Property City", "city"), ("Pin", "pincode"),
            ("Principal O/S", "pos"), ("Total Due", "tos"), ("EMI Amt", "emi"),
            ("Days Past Due", "dpd"), ("Asset Class", "bucket_label"),
            ("Last Payment Amount", "paid_amount"), ("Last Payment Date", "paid_date"),
            ("Collector", "agent_raw"), ("Next Action Date", "ptp_date"),
        ],
        # The lender reports its RBI-style asset class, not our bucket: "NPA" covers both B3 and NPA.
        "bucket_labels": {"SMA-0": ["X"], "SMA-1": ["B1"], "SMA-2": ["B2"], "NPA": ["B3", "NPA"]},
    },
    "Vidyarthi Edu Finance": {
        "folder": "vidyarthi_edu_finance", "product": "Education",
        "file_pattern": r"^VEF_ALLOC_(?P<m>\d{6})\.xlsx$", "month_format": "%m%Y",
        "columns": [
            ("LAN", "account_no"), ("Student Name", "borrower_name"),
            ("Co-Applicant (Parent)", "co_applicant_name"), ("Mobile", "mobile"), ("City", "city"),
            ("POS", "pos"), ("TOS", "tos"), ("EMI", "emi"), ("DPD", "dpd"), ("Bucket", "bucket_label"),
            ("Amount Received", "paid_amount"), ("Receipt Date", "paid_date"),
            ("Agent Name", "agent_raw"), ("PTP", "ptp_date"), ("PTP", "ptp_amount"),
            ("Feedback", "last_r_code"),
        ],
        "bucket_labels": {"0-30": ["X"], "31-60": ["B1"], "61-90": ["B2"], "91-120": ["B3"], "120+": ["NPA"]},
    },
    "Udyam Capital": {
        "folder": "udyam_capital", "product": "Business",
        "file_pattern": r"^Udyam alloc (?P<m>[A-Za-z]{3}-\d{2}) final\.xlsx$", "month_format": "%b-%y",
        "columns": [
            ("Agreement No", "account_no"), ("Customer Name", "borrower_name"),
            ("Firm Name", "enterprise_name"), ("Mob", "mobile"), ("Branch", "city"),
            ("Principal Outstanding", "pos"), ("Total Outstanding", "tos"), ("Instalment", "emi"),
            ("DPD Days", "dpd"), ("DPD Bucket", "bucket_label"), ("Collection Amt", "paid_amount"),
            ("Collection Date", "paid_date"), ("Agent", "agent_raw"), ("PTP Date", "ptp_date"),
            ("PTP Amount", "ptp_amount"),
        ],
        "bucket_labels": {"BKT-X": ["X"], "BKT-1": ["B1"], "BKT-2": ["B2"], "BKT-3": ["B3"], "NPA": ["NPA"]},
    },
    "Konkan Personal Credit": {
        "folder": "konkan_personal_credit", "product": "Personal",
        "file_pattern": r"^KPC_PL_(?P<m>\d{4}-\d{2})\.xlsx$", "month_format": "%Y-%m",
        "columns": [
            ("Account Number", "account_no"), ("Name of Customer", "borrower_name"), ("Phone", "mobile"),
            ("Location", "city"), ("POS Amount", "pos"), ("Total Outstanding", "tos"), ("EMI", "emi"),
            ("Overdue Days", "dpd"), ("Bkt", "bucket_label"), ("Paid Amount", "paid_amount"),
            ("Paid On", "paid_date"), ("Telecaller", "agent_raw"), ("Promise Date", "ptp_date"),
            ("Promise Amount", "ptp_amount"), ("Remarks", "remark"),
        ],
        "bucket_labels": {"X": ["X"], "1": ["B1"], "2": ["B2"], "3": ["B3"], "NPA": ["NPA"]},
    },
}

# Standard row produced by cleaning (the columns of lender_monthly)
STANDARD_COLUMNS = [
    "lender", "report_month", "account_id", "source_file", "source_row",
    "account_no_raw", "account_no", "account_recovered",
    "borrower_name", "co_applicant_name", "enterprise_name", "mobile", "address", "city", "pincode",
    "pos", "tos", "emi", "dpd", "bucket", "bucket_label",
    "paid_amount", "paid_date", "agent_raw", "agent_id", "ptp_date", "ptp_amount",
    "remark", "last_r_code",
]
