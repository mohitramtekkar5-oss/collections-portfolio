"""
lender_formats.py - how each fictional lender lays out its monthly allocation/feedback file.

Every layout here is invented for this project. Each lender uses its own file name,
sheet name, header names, column order and bucket labels - that is the point:
the pipeline must map five different layouts onto one standard schema.

Canonical fields used on the right-hand side:
  account_no, borrower_name, co_applicant_name, enterprise_name, mobile, address, city,
  pincode, pos, tos, emi, dpd, bucket, paid_amount, paid_date, agent, ptp_date,
  ptp_amount, remark, last_r_code
"""

FORMATS = {
    "Northbank Cards": {
        "file_name": "NB_Cards_Alloc_{Mon}{yy}.xlsx",
        "sheet": "Allocation", "sheet_typos": ["Alocation", "Allocaton", "Allocation "],
        "junk_sheets_before": ["Summary"], "junk_sheets_after": ["Sheet1"],
        "title": "NORTHBANK CARDS - COLLECTION AGENCY ALLOCATION",
        "columns": [
            ("CARD NO", "account_no"), ("CUSTOMER NAME", "borrower_name"), ("MOBILE NO", "mobile"),
            ("CITY", "city"), ("PINCODE", "pincode"), ("PRIN BAL", "pos"), ("CURR BAL", "tos"),
            ("MIN DUE", "emi"), ("DPD", "dpd"), ("BKT", "bucket"), ("PAYMENT AMT", "paid_amount"),
            ("PAYMENT DT", "paid_date"), ("AGENT", "agent"), ("PTP DT", "ptp_date"),
            ("PTP AMT", "ptp_amount"), ("REMARKS", "remark"),
        ],
        "bucket_labels": {"X": 0, "B1": 1, "B2": 2, "B3": 3, "NPA": "WO"},
    },
    "Sahyadri Home Finance": {
        "file_name": "SHF Allocation {Month} {yyyy}.xlsx",
        "sheet": "Data", "sheet_typos": [],
        "junk_sheets_before": [], "junk_sheets_after": [],
        "title": "Sahyadri Home Finance Ltd. | Collections - Agency Allocation",
        "columns": [
            ("Loan Account No", "account_no"), ("Borrower", "borrower_name"),
            ("Co-Borrower", "co_applicant_name"), ("Contact", "mobile"),
            ("Property Address", "address"), ("Property City", "city"), ("Pin", "pincode"),
            ("Principal O/S", "pos"), ("Total Due", "tos"), ("EMI Amt", "emi"),
            ("Days Past Due", "dpd"), ("Asset Class", "bucket"),
            ("Last Payment Amount", "paid_amount"), ("Last Payment Date", "paid_date"),
            ("Collector", "agent"), ("Next Action Date", "ptp_date"),
        ],
        # The lender reports its own asset classification (SMA / NPA), not the agency bucket:
        # B3 and agency-NPA both show as "NPA". The pipeline must derive the bucket from DPD.
        "bucket_labels": {"X": "SMA-0", "B1": "SMA-1", "B2": "SMA-2", "B3": "NPA", "NPA": "NPA"},
    },
    "Vidyarthi Edu Finance": {
        "file_name": "VEF_ALLOC_{mm}{yyyy}.xlsx",
        "sheet": "Allocation", "sheet_typos": [],
        "junk_sheets_before": [], "junk_sheets_after": [],
        "title": None,
        "columns": [
            ("LAN", "account_no"), ("Student Name", "borrower_name"),
            ("Co-Applicant (Parent)", "co_applicant_name"), ("Mobile", "mobile"), ("City", "city"),
            ("POS", "pos"), ("TOS", "tos"), ("EMI", "emi"), ("DPD", "dpd"), ("Bucket", "bucket"),
            ("Amount Received", "paid_amount"), ("Receipt Date", "paid_date"),
            ("Agent Name", "agent"), ("PTP", "ptp_date"), ("PTP", "ptp_amount"),
            ("Feedback", "last_r_code"),
        ],
        "bucket_labels": {"X": "0-30", "B1": "31-60", "B2": "61-90", "B3": "91-120", "NPA": "120+"},
    },
    "Udyam Capital": {
        "file_name": "Udyam alloc {Mon}-{yy} final.xlsx",
        "sheet": "Allocation", "sheet_typos": ["Allocaton", "Alloction", "allocation"],
        "junk_sheets_before": ["Pivot"], "junk_sheets_after": ["Sheet2"],
        "title": None,
        "columns": [
            ("Agreement No", "account_no"), ("Customer Name", "borrower_name"),
            ("Firm Name", "enterprise_name"), ("Mob", "mobile"), ("Branch", "city"),
            ("Principal Outstanding", "pos"), ("Total Outstanding", "tos"), ("Instalment", "emi"),
            ("DPD Days", "dpd"), ("DPD Bucket", "bucket"), ("Collection Amt", "paid_amount"),
            ("Collection Date", "paid_date"), ("Agent", "agent"), ("PTP Date", "ptp_date"),
            ("PTP Amount", "ptp_amount"),
        ],
        "bucket_labels": {"X": "BKT-X", "B1": "BKT-1", "B2": "BKT-2", "B3": "BKT-3", "NPA": "NPA"},
    },
    "Konkan Personal Credit": {
        "file_name": "KPC_PL_{yyyy}-{mm}.xlsx",
        "sheet": "PL_Allocation", "sheet_typos": [],
        "junk_sheets_before": [], "junk_sheets_after": [],
        "title": None,
        "columns": [
            ("Account Number", "account_no"), ("Name of Customer", "borrower_name"), ("Phone", "mobile"),
            ("Location", "city"), ("POS Amount", "pos"), ("Total Outstanding", "tos"), ("EMI", "emi"),
            ("Overdue Days", "dpd"), ("Bkt", "bucket"), ("Paid Amount", "paid_amount"),
            ("Paid On", "paid_date"), ("Telecaller", "agent"), ("Promise Date", "ptp_date"),
            ("Promise Amount", "ptp_amount"), ("Remarks", "remark"),
        ],
        "bucket_labels": {"X": "X", "B1": "1", "B2": "2", "B3": "3", "NPA": "NPA"},
    },
}

DATE_FIELDS = ["paid_date", "ptp_date"]
