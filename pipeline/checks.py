"""
checks.py - data-quality checks written in SQL, run against the staging table.

Each check returns the rows that FAIL it: (source_row, account_no, detail).
Severity comes from config.SEVERITY. Checks that need Python (account matching,
date parsing, bucket labels, agents) run during cleaning in clean.py.
"""
from pipeline import config as C

SQL_CHECKS = {
    "missing_required": """
        SELECT source_row, account_no_raw, 'empty: ' ||
               TRIM(CASE WHEN account_no_raw IS NULL THEN 'account_no ' ELSE '' END ||
                    CASE WHEN pos IS NULL THEN 'pos ' ELSE '' END ||
                    CASE WHEN tos IS NULL THEN 'tos ' ELSE '' END ||
                    CASE WHEN dpd IS NULL THEN 'dpd' ELSE '' END)
        FROM stg_lender_monthly
        WHERE account_no_raw IS NULL OR pos IS NULL OR tos IS NULL OR dpd IS NULL""",

    "duplicate_account_row": """
        SELECT s.source_row, s.account_no, 'account appears ' || d.n || ' times in the file'
        FROM stg_lender_monthly s
        JOIN (SELECT account_id, COUNT(*) AS n FROM stg_lender_monthly
              WHERE account_id IS NOT NULL GROUP BY account_id HAVING COUNT(*) > 1) d
          ON d.account_id = s.account_id""",

    "pos_gt_tos": """
        SELECT source_row, account_no, 'POS ' || pos || ' > TOS ' || tos
        FROM stg_lender_monthly WHERE pos > tos""",

    "not_allocated_this_month": """
        SELECT s.source_row, s.account_no, 'account ' || s.account_id || ' not allocated to the agency in ' || s.report_month
        FROM stg_lender_monthly s
        WHERE s.account_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM agency_accounts_monthly a
                          WHERE a.account_id = s.account_id AND a.report_month = s.report_month)""",

    "invalid_mobile": f"""
        SELECT source_row, account_no, 'mobile ' || COALESCE(mobile, '(empty)')
        FROM stg_lender_monthly
        WHERE mobile IS NULL OR LENGTH(mobile) <> {C.MOBILE_DIGITS} OR mobile GLOB '*[^0-9]*'""",

    "duplicate_mobile": """
        SELECT s.source_row, s.account_no, 'mobile ' || s.mobile || ' on ' || d.n || ' accounts'
        FROM stg_lender_monthly s
        JOIN (SELECT mobile, COUNT(*) AS n FROM stg_lender_monthly
              WHERE mobile IS NOT NULL GROUP BY mobile HAVING COUNT(*) > 1) d
          ON d.mobile = s.mobile""",

    # Reconciliation: lender file vs agency working copy, same account, same month
    "paid_amount_mismatch": """
        SELECT s.source_row, s.account_no,
               'lender ' || COALESCE(s.paid_amount, 0) || ' vs agency ' || CAST(COALESCE(a.total_paid, 0) AS INTEGER)
        FROM stg_lender_monthly s
        JOIN agency_accounts_monthly a
          ON a.account_id = s.account_id AND a.report_month = s.report_month
        WHERE COALESCE(s.paid_amount, 0) <> CAST(ROUND(COALESCE(a.total_paid, 0)) AS INTEGER)""",
}


def run_sql_checks(conn):
    issues = []
    for name, sql in SQL_CHECKS.items():
        for source_row, account_no, detail in conn.execute(sql):
            issues.append({"source_row": source_row, "account_no": account_no,
                           "check_name": name, "severity": C.SEVERITY[name], "detail": detail})
    return issues
