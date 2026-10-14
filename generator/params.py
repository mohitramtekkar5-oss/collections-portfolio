"""
params.py - every number the synthetic data generator uses.

All values are ILLUSTRATIVE, chosen to reproduce industry-typical collections
patterns. They are NOT calibrated to any real portfolio, lender or agency.

Tags in comments:
  [L] = based on arithmetic or well-known industry structure
  [G] = tuning value; change freely if the output looks wrong

Run `py -m generator.params` from the project root to validate this file.
"""
import calendar
from datetime import date

# ---------------------------------------------------------------- A. Global
SEED = 20261014
REPORT_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
CARD_CYCLE_DAY = 20                 # statement cycle closes on the 20th
CARD_DUE_DAYS_AFTER_CYCLE = 18      # [L] standard grace period -> due ~8th
WORKING_WEEKDAYS = [0, 1, 2, 3, 4, 5]   # Mon-Sat (Python: Monday = 0)
HOLIDAYS = [                        # [G] approximate public holidays, Apr-Sep 2026
    date(2026, 4, 3),               # Good Friday
    date(2026, 4, 14),              # Ambedkar Jayanti
    date(2026, 5, 1),               # Maharashtra Day
    date(2026, 8, 15),              # Independence Day
    date(2026, 9, 14),              # Ganesh Chaturthi (verify date)
]

# ------------------------------------------------------- B. Buckets (option b)
# Agency operational buckets for ALL products. NPA here = 121+ DPD.
# This is NOT the RBI asset classification (term loan NPA = 90+ DPD) -
# the data dictionary must say so.
BUCKETS = ["X", "B1", "B2", "B3", "NPA"]
DPD_RANGE = {"X": (1, 30), "B1": (31, 60), "B2": (61, 90), "B3": (91, 120), "NPA": (121, 365)}
EMIS_OVERDUE = {"X": (1, 1), "B1": (2, 2), "B2": (3, 3), "B3": (4, 4), "NPA": (5, 12)}

# ------------------------------------------------------- C. Lenders / portfolio
# POS is drawn from a lognormal around pos_median, clipped to [pos_min, pos_max].
# emi_pct_of_pos comes from the EMI formula [L]:
#   home 20 yr @ 9% = 0.90%, edu 7 yr @ 11% = 1.71%,
#   business 3 yr @ 18% = 3.6%, personal 4 yr @ 15% = 2.8%
LENDERS = {
    "Northbank Cards": {
        "product": "Card", "opening_accounts": 1350,
        "pos_min": 20_000, "pos_median": 70_000, "pos_max": 300_000,
        "emi_pct_of_pos": None, "min_due_pct_of_tos": 0.05, "tos_pos": (1.15, 1.40),
    },
    "Sahyadri Home Finance": {
        "product": "Home", "opening_accounts": 450,
        "pos_min": 800_000, "pos_median": 2_200_000, "pos_max": 6_000_000,
        "emi_pct_of_pos": 0.0090, "min_due_pct_of_tos": None, "tos_pos": (1.02, 1.08),
    },
    "Vidyarthi Edu Finance": {
        "product": "Education", "opening_accounts": 600,
        "pos_min": 200_000, "pos_median": 500_000, "pos_max": 1_500_000,
        "emi_pct_of_pos": 0.0171, "min_due_pct_of_tos": None, "tos_pos": (1.05, 1.15),
    },
    "Udyam Capital": {
        "product": "Business", "opening_accounts": 900,
        "pos_min": 300_000, "pos_median": 800_000, "pos_max": 4_000_000,
        "emi_pct_of_pos": 0.0360, "min_due_pct_of_tos": None, "tos_pos": (1.08, 1.25),
    },
    "Konkan Personal Credit": {
        "product": "Personal", "opening_accounts": 750,
        "pos_min": 50_000, "pos_median": 200_000, "pos_max": 800_000,
        "emi_pct_of_pos": 0.0280, "min_due_pct_of_tos": None, "tos_pos": (1.08, 1.25),
    },
}

OPENING_BUCKET_MIX = {   # [G] share of opening accounts by bucket
    "Card":      {"X": 0.30, "B1": 0.25, "B2": 0.20, "B3": 0.15, "NPA": 0.10},
    "Home":      {"X": 0.40, "B1": 0.30, "B2": 0.15, "B3": 0.10, "NPA": 0.05},
    "Education": {"X": 0.20, "B1": 0.20, "B2": 0.20, "B3": 0.20, "NPA": 0.20},
    "Business":  {"X": 0.25, "B1": 0.25, "B2": 0.20, "B3": 0.15, "NPA": 0.15},
    "Personal":  {"X": 0.25, "B1": 0.25, "B2": 0.20, "B3": 0.15, "NPA": 0.15},
}

CHURN = {                                   # monthly allocation churn
    "withdraw_cured": True,                 # [L] cured accounts go back to lender
    "random_recall_pct": 0.03,              # [G]
    "book_size_band": 0.08,                 # [G] new allocations keep book within +/-8%
    "new_alloc_bucket_mix": "opening",  # new allocations follow each product's OPENING_BUCKET_MIX
}

# ------------------------------------------------------- D. Outcomes
# Resolved = did not roll forward (Norm, Stab, RB or Settle).
RESOLUTION_TARGET = {"X": 0.65, "B1": 0.40, "B2": 0.25, "B3": 0.15, "NPA": 0.05}   # [G]
PRODUCT_RESOLUTION_MULT = {                 # [G]
    "Home": 1.10, "Education": 1.05, "Personal": 1.00, "Business": 0.92, "Card": 0.95,
}

PAY_TYPES = ["Norm", "Stab", "RB", "RF", "Part", "Settle"]
PAY_TYPE_MIX = {   # [G] mix among PAYING accounts, by bucket
    "X":   {"Norm": 0.90, "Stab": 0.00, "RB": 0.00, "RF": 0.05, "Part": 0.05, "Settle": 0.00},
    "B1":  {"Norm": 0.45, "Stab": 0.40, "RB": 0.00, "RF": 0.08, "Part": 0.07, "Settle": 0.00},
    "B2":  {"Norm": 0.15, "Stab": 0.35, "RB": 0.25, "RF": 0.12, "Part": 0.10, "Settle": 0.03},
    "B3":  {"Norm": 0.08, "Stab": 0.30, "RB": 0.25, "RF": 0.15, "Part": 0.12, "Settle": 0.10},
    "NPA": {"Norm": 0.02, "Stab": 0.10, "RB": 0.10, "RF": 0.20, "Part": 0.18, "Settle": 0.40},
}
PRODUCT_PAY_TYPE_TWEAK = {"Home": {"Part": 1.5}, "Card": {"Settle": 1.5}}   # [G] then renormalise

RF_PCT_OF_EMI = (0.20, 0.90)        # [L] below 1 EMI, account still rolls
PART_PCT_OF_EMI = (0.20, 0.80)      # [G]
PART_TO_STAB_PCT = 0.30             # [G] part pays topped up to 1 EMI ...
PART_TO_STAB_DAYS = 7               # ... within this many days
SETTLE_PCT_OF_TOS = {               # [L] typical one-time-settlement ranges
    "Card": (0.35, 0.60), "NPA": (0.35, 0.60), "Other": (0.60, 0.80),
}

# ------------------------------------------------------- E. Roll rates
ROLL_FORWARD_UNPAID = 0.85          # [G] unpaid / RF accounts in X-B3
ROLL_FORWARD_CAP = 0.98
EWS_ADDERS = {                      # [G] added to roll-forward probability
    "broken_ptp_2plus": 0.15,
    "rnr_streak_5plus": 0.10,
    "no_visit_b2plus": 0.08,
}

# ------------------------------------------------------- F. Calling / R codes
CALL_ATTEMPTS = {"X": (6, 8), "B1": (5, 8), "B2": (4, 7), "B3": (4, 6), "NPA": (4, 5)}   # [G]
R_CODES = ["PTP", "CB", "RNR", "SWO", "NC", "RTP", "WN", "PAID"]
R_CODE_MIX = {      # [G] share of call outcomes
    "PTP": 0.18, "CB": 0.12, "RNR": 0.25, "SWO": 0.15,
    "NC": 0.10, "RTP": 0.06, "WN": 0.04, "PAID": 0.10,
}
R_CODE_PAY_PROB = { # [G] P(payment within 10 days)
    "PTP": (0.55, 0.70), "CB": (0.20, 0.20), "RNR": (0.08, 0.08), "SWO": (0.06, 0.06),
    "NC": (0.04, 0.04), "RTP": (0.03, 0.03), "WN": (0.01, 0.01), "PAID": (0.85, 0.85),
}

# ------------------------------------------------------- G. PTP life cycle
PTP_OUTCOME_MIX = {"kept": 0.55, "partly_kept": 0.15, "broken": 0.30}
PTP_KEPT_BUCKET_ADJ = {"X": 0.10, "B1": 0.05, "B2": 0.00, "B3": -0.08, "NPA": -0.15}   # [G]
PTP_FOLLOWUP_AGENT_BONUS = 0.08     # [G] top-skill agents
PTP_DATE_GAP_DAYS = (1, 10)         # [G]
PTP_DATE_GAP_MODE = (3, 5)          # [G]
PTP_REPROMISE_PCT = 0.40            # [G] of broken PTPs
PTP_PARTLY_KEPT_PCT = (0.30, 0.80)  # [G] of promised amount

# ------------------------------------------------------- H. Timing
DAY_WEIGHTS_LOANS = [(1, 10, 0.45), (11, 20, 0.25), (21, 27, 0.12), (28, 31, 0.18)]   # [G]
CARD_PEAK_DAYS_BEFORE_DUE = 5       # [L] card payments cluster before due date
CARD_POST_CYCLE_BUMP_DAYS = 3       # [G] small bump just after the 20th
HABITUAL_LAST_WEEK_PCT = 0.05       # [G] accounts that always pay days 25-31
MONTH_INDEX = {                     # [G] Sep = quarter-end push
    "2026-04": 0.95, "2026-05": 1.00, "2026-06": 0.98,
    "2026-07": 1.02, "2026-08": 1.00, "2026-09": 1.05,
}
DAILY_NOISE = 0.10                  # [G]

# ------------------------------------------------------- I. Geography / team
REGIONS = {                         # [G] share of accounts, FOS count, resolution multiplier
    "Mumbai": {"share": 0.40, "fos": 6, "mult": 1.00},
    "Thane":  {"share": 0.25, "fos": 4, "mult": 0.97},
    "Pune":   {"share": 0.22, "fos": 3, "mult": 1.03},
    "Nashik": {"share": 0.13, "fos": 2, "mult": 0.90},
}
TELECALLERS = 10
TEAM_LEADS = 3
SKILL_MEAN, SKILL_SD, SKILL_CLIP = 1.0, 0.12, (0.70, 1.35)   # [G]
FORCED_CAST = {                     # gives the dashboard a story
    "star_caller": 1.35, "weak_caller": 0.72,
    "trainee_caller_start": 0.75, "trainee_caller_end": 1.05,
    "star_fos": 1.35, "weak_fos": 0.72,
}
VISIT_PROB = {"X": 0.05, "B1": 0.20, "B2": 0.55, "B3": 0.70, "NPA": 0.70}   # [G]
VISITS_PER_VISITED_ACCOUNT = 1.5    # [G] revisits
VISITS_PER_FOS_DAY = (5, 8)         # [L]
VISIT_ODDS_MULT_B2PLUS = 1.8        # [G] a visit multiplies the odds of resolving (B2+), scaled by FOS skill
VISIT_OUTCOME_MIX = {               # [G]
    "met_ptp": 0.30, "met_refused": 0.10, "not_met_locked": 0.35,
    "shifted": 0.10, "third_party_met": 0.15,
}

# ------------------------------------------------------- J. Targets
TARGET_MULT = 1.10                  # [G] target = 1.10 x expected collection

# ------------------------------------------------------- K. Operational noise
OPS_NOISE = {                       # [G]
    "late_posting_pct": 0.08, "late_posting_days": (1, 2),
    "reversal_pct": 0.03, "reversal_pct_cheque_nach": 0.06,
    "credited_caller_differs_pct": 0.10,
    "working_copy_mismatch_pct": 0.04,
    "card_wrong_cycle_pct": 0.06, "card_wrong_cycle_window_days": 2,
}

# ------------------------------------------------------- L. Raw lender file quirks
RAW_FILE_QUIRKS = {
    "Northbank Cards":        ["card_no_15_digits", "sheet_name_typo", "junk_sheets", "header_not_row1", "agent_short_names", "duplicate_mobiles"],
    "Sahyadri Home Finance":  ["mixed_dates", "header_not_row1", "agent_short_names", "duplicate_mobiles"],
    "Vidyarthi Edu Finance":  ["blank_bucket", "duplicate_header", "agent_short_names", "duplicate_mobiles"],
    "Udyam Capital":          ["sheet_name_typo", "junk_sheets", "ptp_day_number", "mixed_dates", "agent_short_names", "duplicate_mobiles"],
    "Konkan Personal Credit": ["ptp_day_number", "blank_bucket", "agent_short_names", "duplicate_mobiles"],
}
QUIRK_RATES = {                     # [G]
    "duplicate_mobiles": 0.03, "ptp_day_number": 0.15, "blank_bucket": 0.02,
    "mixed_dates": 0.25, "agent_short_names": 0.40, "header_row_range": (3, 5),
}

# ------------------------------------------------------- M. Synthetic-safety rules
MOBILE_FIRST_DIGITS = [1, 2, 3, 4, 5]   # [L] Indian mobiles start 6-9, so these can never be real
CARD_PREFIX = "9"                       # not a card-network prefix
CARD_LENGTH = 16
CARD_FAIL_LUHN = True                   # generated card numbers deliberately fail the Luhn check
FAKER_LOCALE = "en_IN"


# ------------------------------------------------------- N. Account generation
REGION_CITIES = {                   # [G] city within each region, with weights
    "Mumbai": {"Mumbai": 1.00},
    "Thane":  {"Thane": 0.35, "Kalyan": 0.20, "Dombivli": 0.15, "Navi Mumbai": 0.20, "Bhiwandi": 0.10},
    "Pune":   {"Pune": 0.70, "Pimpri-Chinchwad": 0.30},
    "Nashik": {"Nashik": 0.85, "Malegaon": 0.15},
}
PINCODE_PREFIX = {                  # [L] first 3 digits of the real postal zone; last 3 are random
    "Mumbai": "400", "Thane": "400", "Kalyan": "421", "Dombivli": "421", "Navi Mumbai": "400",
    "Bhiwandi": "421", "Pune": "411", "Pimpri-Chinchwad": "411", "Nashik": "422", "Malegaon": "423",
}
STATE = "Maharashtra"

CALLER_DESK = {                     # tele-callers per product desk; must add up to TELECALLERS
    "Card": 3, "Home": 1, "Education": 2, "Business": 2, "Personal": 2,
}
CALLER_CAST_DESK = {"star_caller": "Card", "weak_caller": "Business", "trainee_caller": "Personal"}
FOS_CAST_REGION = {"star_fos": "Mumbai", "weak_fos": "Thane"}
TEAM_LEAD_SCOPE = {                 # which team lead manages whom
    "TL01": {"role": "TELECALLER", "regions": None},
    "TL02": {"role": "FOS", "regions": ["Mumbai", "Nashik"]},
    "TL03": {"role": "FOS", "regions": ["Thane", "Pune"]},
}
TRAINEE_JOIN_DATE = (2026, 3, 16)
AGENT_JOIN_RANGE = ((2022, 1, 1), (2025, 12, 31))

CO_APPLICANT_PCT = {                # [G] share of accounts with a co-applicant
    "Home": 0.60, "Education": 1.00, "Business": 0.00, "Personal": 0.10, "Card": 0.00,
}
CO_APPLICANT_SAME_SURNAME_PCT = 0.80   # [G] spouse / parent
ENTERPRISE_SUFFIXES = [
    "Traders", "Enterprises", "Textiles", "Auto Spares", "Foods", "Hardware",
    "Logistics", "Electricals", "Fabricators", "Medical Stores",
]
LOAN_ACCOUNT_PREFIX = {             # fictional prefixes, one per loan lender
    "Sahyadri Home Finance": "SHF", "Vidyarthi Edu Finance": "VEF",
    "Udyam Capital": "UDC", "Konkan Personal Credit": "KPC",
}
LOAN_ACCOUNT_DIGITS = 10
POS_SIGMA_DIVISOR = 5.0             # [G] lognormal sigma = ln(pos_max / pos_min) / 5

# Hidden borrower traits (ground truth the later steps use; never shown on the dashboard)
RESPONSIVENESS_SD = 1.0             # [G] latent willingness/ability to pay, N(0, 1)
PREFERRED_PAY_MODE = {              # [G]
    "UPI": 0.35, "NACH": 0.30, "Cash": 0.15, "Cheque": 0.10, "NEFT": 0.10,
}

# ------------------------------------------------------- P. Monthly simulation (step 3)
SIM_SEED_OFFSET = 1                 # step 3 uses SEED + 1, so editing step 3 never changes step 2 output
LATENT_PERSISTENCE = 0.90           # [G] month-to-month persistence of hidden willingness (AR(1))
BETA_LATENT = 1.0                   # [G] effect of hidden willingness on the log-odds of resolving
CALLER_SKILL_BETA = 2.0             # [G] log-odds += 2 x ln(skill): star 1.35 -> odds x1.8, weak 0.72 -> odds x0.5
ALLOCATION_TENURE_MONTHS = 3        # [L] lenders allocate for ~90 days, then recall accounts not resolved that month
RESOLVE_CAP = 0.98
RESOLVING_TYPES = ["Norm", "Stab", "RB", "Settle"]
B2PLUS = ["B2", "B3", "NPA"]

# PTPs
PTP_PRIOR_BROKEN_LAMBDA = {"X": 0.15, "B1": 0.20, "B2": 0.25, "B3": 0.30, "NPA": 0.35}   # [G] broken PTPs before a payer finally pays (divided by caller skill)
PTP_UNRESOLVED_LAMBDA = {"X": 0.32, "B1": 0.32, "B2": 0.26, "B3": 0.20, "NPA": 0.13}     # [G] empty promises by reachable non-payers
PTP_UNWILLING_BETA = 0.7            # [G] less willing borrowers make more empty promises: lambda x exp(-0.7 z)
PTP_PARTIAL_PAYER_EXTRA_LAMBDA = 0.2   # [G]
PTP_PARTLY_KEPT_RESOLVED_PCT = 0.08    # [G] payer promised more than they finally paid
ASK_FULL_OVERDUE_PCT = 0.40         # [G] broken PTPs where the promise was the full overdue (else 1 EMI)

# Calls (PTP and PAID calls are placed from events; other attempts drawn from R_CODE_MIX x these weights)
R_CODE_WEIGHT_RESOLVED = {"CB": 1.5, "RNR": 0.6, "SWO": 0.6, "NC": 0.8, "RTP": 0.3, "WN": 0.5}     # [G]
R_CODE_WEIGHT_UNRESOLVED = {"CB": 0.8, "RNR": 1.4, "SWO": 1.3, "NC": 1.2, "RTP": 1.6, "WN": 1.0}   # [G]
UNREACHABLE_BASE = -0.3            # [G] non-payer unreachable all month with prob sigmoid(base - beta x z)
UNREACHABLE_BETA = 1.0              # [G] so unreachability is concentrated in unwilling borrowers
NONCONTACT_CODES = ["RNR", "SWO", "NC", "WN"]
PAID_VERIFY_CALL_PCT = 0.70         # [G] payer gets a "PAID" verification call
FALSE_PAID_CLAIM_PCT = 0.05         # [G] non-payer claims "already paid"
CONTACT_CODES = ["PTP", "CB", "RTP", "PAID"]   # right-party contact
CALL_HOURS = (9, 19)
VISIT_HOURS = (10, 18)
VISIT_OUTCOME_WEIGHT_RESOLVED = {"met_ptp": 2.0, "met_refused": 0.4, "not_met_locked": 0.8, "shifted": 0.5, "third_party_met": 1.0}     # [G]
VISIT_OUTCOME_WEIGHT_UNRESOLVED = {"met_ptp": 0.7, "met_refused": 1.5, "not_met_locked": 1.2, "shifted": 1.3, "third_party_met": 1.0}   # [G]

# Payments
NPA_EXTRA_RECALL_PCT = 0.03         # [G] lenders pull back aged NPA accounts on top of CHURN random recall

CARD_DAY_MIX = {"before_due": 0.70, "post_cycle": 0.15, "anytime": 0.15}   # [G]
PAY_MODE_STICKINESS = 0.80          # [G] payments made in the account's preferred mode
REVERSAL_DAYS = (3, 10)             # [L] bounce reported 3-10 days after payment
LENDER_FILE_DATE_SHIFT = (1, 3)     # [G] lender file date differs by 1-3 days

# Early-warning thresholds (used by the roll-forward adders in section E)
RNR_STREAK_THRESHOLD = 5
BROKEN_PTP_THRESHOLD = 2

# ------------------------------------------------------- Q. Messy lender files (step 4)
LENDER_FILE_SEED_OFFSET = 2         # step 4 uses SEED + 2
SHEET_TYPO_PCT = 0.50               # [G] files where the data sheet name has a typo (lenders with sheet_name_typo)
MIXED_DATE_TEXT_SHARE = 0.50        # [G] of mixed-format date cells: half 'dd-mm-yyyy' text, half bare Excel serial
CARD_EXCEL_DIGITS = 15              # [L] Excel keeps 15 significant digits; the 16th becomes 0
EXCEL_EPOCH = (1899, 12, 30)        # [L] Excel serial day 0 (Windows date system)

# ======================================================= validation
def working_days(month):
    """Mon-Sat working days in a 'YYYY-MM' month, minus HOLIDAYS."""
    y, m = map(int, month.split("-"))
    n = calendar.monthrange(y, m)[1]
    days = [date(y, m, d) for d in range(1, n + 1)]
    return [d for d in days if d.weekday() in WORKING_WEEKDAYS and d not in HOLIDAYS]


def _check_sum(name, mix, tol=1e-6):
    s = sum(mix.values())
    ok = abs(s - 1.0) < tol
    print(f"  {'OK ' if ok else 'BAD'} {name}: sums to {s:.4f}")
    return ok


def validate():
    ok = True
    print("Probability mixes (each must sum to 1):")
    for p, mix in OPENING_BUCKET_MIX.items():
        ok &= _check_sum(f"opening bucket mix - {p}", mix)
    for b, mix in PAY_TYPE_MIX.items():
        ok &= _check_sum(f"pay type mix - {b}", mix)
    ok &= _check_sum("R code mix", R_CODE_MIX)
    ok &= _check_sum("PTP outcome mix", PTP_OUTCOME_MIX)
    ok &= _check_sum("region share", {k: v["share"] for k, v in REGIONS.items()})
    ok &= _check_sum("visit outcome mix", VISIT_OUTCOME_MIX)
    ok &= _check_sum("loan day-of-month weights", {f"{a}-{b}": w for a, b, w in DAY_WEIGHTS_LOANS})

    total = sum(l["opening_accounts"] for l in LENDERS.values())
    fos = sum(r["fos"] for r in REGIONS.values())
    visited = 0.0
    for l in LENDERS.values():
        mix = OPENING_BUCKET_MIX[l["product"]]
        visited += l["opening_accounts"] * sum(mix[b] * VISIT_PROB[b] for b in BUCKETS)
    need = visited * VISITS_PER_VISITED_ACCOUNT
    avg_wd = sum(len(working_days(m)) for m in REPORT_MONTHS) / len(REPORT_MONTHS)
    capacity = fos * avg_wd * (sum(VISITS_PER_FOS_DAY) / 2)

    print("\nCapacity checks:")
    print(f"  Opening accounts:          {total}")
    print(f"  Accounts per tele-caller:  {total / TELECALLERS:.0f}")
    print(f"  FOS:                       {fos}")
    print(f"  Avg working days / month:  {avg_wd:.1f}")
    print(f"  Field visits needed/month: {need:.0f}")
    print(f"  Field visit capacity:      {capacity:.0f}")
    util = need / capacity
    util_ok = 0.80 <= util <= 1.00
    print(f"  {'OK ' if util_ok else 'BAD'} FOS utilisation: {util:.0%} (target 80-100%)")
    ok &= util_ok

    print("\nALL CHECKS PASSED" if ok else "\nSOME CHECKS FAILED - fix before generating")
    return ok


if __name__ == "__main__":
    validate()
