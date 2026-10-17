"""
simulate_months.py - step 3 of the synthetic data generator.

Simulates April-September 2026, month by month. For every active account:
  1. update the borrower's hidden willingness (persistent, slowly drifting)
  2. decide field visits
  3. probability of resolving = calibrated bucket intercept + hidden willingness
     + product, region, caller skill and month effects + visit uplift
  4. draw the outcome: resolved or not, pay type, amount, payment date(s)
  5. build the evidence trail to match it (PTPs, calls with R codes and remarks, visits)
  6. add operational noise (late posting, reversals, wrong card cycle,
     credited caller, lender-file mismatch)
  7. month-end transition (roll forward / stay / roll back / cure / settle),
     withdrawals and new allocations

Inputs  (step 2): output/clean/accounts_opening.csv, accounts_latent.csv, agents.csv, agents_latent.csv
Outputs (output/clean/):
  accounts_master.csv, accounts_monthly.csv, payments.csv, ptp_tracker.csv,
  calls.csv, field_visits.csv, agent_targets.csv
  accounts_monthly_latent.csv  - ground truth (probabilities, EWS flags); not for the dashboard

Run from the project root:  py -m generator.simulate_months
"""
import calendar
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

from generator import params as P
from generator import generate_accounts as GA

ROOT = Path(__file__).resolve().parent.parent
OUT_CLEAN = ROOT / "output" / "clean"
OUT_DICT = ROOT / "output" / "dictionary"
K = len(P.REPORT_MONTHS)
NPA_MAX_EMIS = P.EMIS_OVERDUE["NPA"][1]
CARD_DUE_DAY = P.CARD_CYCLE_DAY + P.CARD_DUE_DAYS_AFTER_CYCLE - 30


# ================================================================ helpers
def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def month_dates(month):
    y, m = map(int, month.split("-"))
    return [date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)]


def shift_month(month, delta):
    y, m = map(int, month.split("-"))
    m += delta
    while m > 12:
        y, m = y + 1, m - 12
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}"


def bucket_from_emis(e):
    return {1: "X", 2: "B1", 3: "B2", 4: "B3"}.get(e, "NPA")


def dpd_from_emis(rng, e):
    return min(30 * (e - 1) + int(rng.integers(1, 31)), 365)


def pick(rng, mapping):
    return GA.weighted_choice(rng, mapping)


def ddmmyyyy(d):
    return d.strftime("%d-%m-%Y")


def rand_time(rng, hours):
    lo, hi = hours
    minutes = int(rng.integers(lo * 60, hi * 60))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def max_streak(codes, target):
    best = run = 0
    for c in codes:
        run = run + 1 if c == target else 0
        best = max(best, run)
    return best


class Skills:
    """Agent skill, interpolated across the 6 months (only the trainee changes)."""
    def __init__(self, agents_latent):
        self.s = {r.agent_id: (float(r.skill_start), float(r.skill_end))
                  for r in agents_latent.itertuples() if pd.notna(r.skill_start)}

    def at(self, agent_id, k):
        s0, s1 = self.s[agent_id]
        return s0 + (s1 - s0) * k / (K - 1)


def build_pay_mix():
    """Pay-type mix per (product, bucket), split into resolving and non-resolving parts."""
    mix = {}
    for product in {c["product"] for c in P.LENDERS.values()}:
        tweak = P.PRODUCT_PAY_TYPE_TWEAK.get(product, {})
        for b in P.BUCKETS:
            w = {t: P.PAY_TYPE_MIX[b][t] * tweak.get(t, 1.0) for t in P.PAY_TYPES}
            s = sum(w.values())
            w = {t: v / s for t, v in w.items()}
            res = {t: w[t] for t in P.RESOLVING_TYPES if w[t] > 0}
            non = {t: w[t] for t in P.PAY_TYPES if t not in P.RESOLVING_TYPES and w[t] > 0}
            mix[(product, b)] = {"res": res, "non": non, "r_share": sum(res.values())}
    return mix


def expected_reversal_rate():
    cn = sum(v for k, v in P.PREFERRED_PAY_MODE.items() if k in ("Cheque", "NACH"))
    return cn * P.OPS_NOISE["reversal_pct_cheque_nach"] + (1 - cn) * P.OPS_NOISE["reversal_pct"]


# ================================================================ the model
def score(acc, k, skills, caller_skill=True, month_effect=True):
    mult = P.PRODUCT_RESOLUTION_MULT[acc["product"]] * P.REGIONS[acc["region"]]["mult"]
    if month_effect:
        mult *= P.MONTH_INDEX[P.REPORT_MONTHS[k]]
    s = P.BETA_LATENT * acc["z"] + math.log(mult)
    if caller_skill:
        s += P.CALLER_SKILL_BETA * math.log(skills.at(acc["caller"], k))
    return s


def visit_lift(fos_skill):
    """Log-odds added by a field visit: the visit multiplies the odds of resolving."""
    return math.log(1 + (P.VISIT_ODDS_MULT_B2PLUS - 1) * fos_skill)


def expected_p(intercept, s, bucket, fos_skill):
    """Probability of resolving averaged over the chance of being visited."""
    p_plain = min(sigmoid(intercept + s), P.RESOLVE_CAP)
    if bucket not in P.B2PLUS:
        return p_plain
    p_visit = min(sigmoid(intercept + s + visit_lift(fos_skill)), P.RESOLVE_CAP)
    vp = P.VISIT_PROB[bucket]
    return vp * p_visit + (1 - vp) * p_plain


def calibrate(accounts, skills):
    """Per-bucket intercept so the AVERAGE resolution in month 1 hits RESOLUTION_TARGET.
    Targets are lifted for expected reversals, which undo some resolutions later."""
    rev = expected_reversal_rate()
    intercepts = {}
    for b in P.BUCKETS:
        group = [a for a in accounts if a["bucket"] == b]
        scores = np.array([score(a, 0, skills, month_effect=False) for a in group])
        lifts = np.array([visit_lift(skills.at(a["fos"], 0)) for a in group])
        vp = P.VISIT_PROB[b] if b in P.B2PLUS else 0.0
        target = min(P.RESOLUTION_TARGET[b] / (1 - rev), P.RESOLVE_CAP)
        lo, hi = -15.0, 15.0
        for _ in range(60):
            mid = (lo + hi) / 2
            plain = np.minimum(1 / (1 + np.exp(-(mid + scores))), P.RESOLVE_CAP)
            visit = np.minimum(1 / (1 + np.exp(-(mid + scores + lifts))), P.RESOLVE_CAP)
            mean_p = (vp * visit + (1 - vp) * plain).mean()
            lo, hi = (mid, hi) if mean_p < target else (lo, mid)
        intercepts[b] = (lo + hi) / 2
    return intercepts


def payment_amount(rng, acc, ptype):
    """Returns (amount, EMIs credited towards the overdue)."""
    emi, e, tos = acc["emi"], acc["e"], acc["tos"]
    if ptype == "Norm":
        amt, k = emi * e, e
    elif ptype == "Stab":
        amt, k = emi, 1
    elif ptype == "RB":
        k = int(rng.integers(2, e))            # 2 .. e-1 EMIs: more than one, less than all
        amt = emi * k
    elif ptype == "RF":
        amt, k = emi * rng.uniform(*P.RF_PCT_OF_EMI), 0
    elif ptype == "Part":
        amt, k = emi * rng.uniform(*P.PART_PCT_OF_EMI), 0
    else:  # Settle
        key = "Card" if acc["product"] == "Card" else ("NPA" if acc["bucket"] == "NPA" else "Other")
        amt, k = tos * rng.uniform(*P.SETTLE_PCT_OF_TOS[key]), e
    return int(round(min(max(amt, 1), tos))), k


def expected_amount(acc, p, mix):
    """Expected REGULAR collection for target setting (no randomness, settlements excluded:
    agencies target regular collections, a one-off settlement should not decide a month)."""
    emi, e, tos = acc["emi"], acc["e"], acc["tos"]
    key = "Card" if acc["product"] == "Card" else ("NPA" if acc["bucket"] == "NPA" else "Other")
    val = {"Norm": emi * e, "Stab": emi, "RB": emi * (e + 1) / 2,
           "Settle": tos * sum(P.SETTLE_PCT_OF_TOS[key]) / 2,
           "RF": emi * sum(P.RF_PCT_OF_EMI) / 2, "Part": emi * sum(P.PART_PCT_OF_EMI) / 2}
    r = mix["r_share"]
    res_part = sum(w / r * min(val[t], tos) for t, w in mix["res"].items() if t != "Settle")
    q = min(p * (1 - r) / r / (1 - p), 0.9) if mix["non"] and p < 1 else 0.0
    non_total = sum(mix["non"].values()) or 1
    non_part = sum(w / non_total * val[t] for t, w in mix["non"].items())
    return p * res_part + (1 - p) * q * non_part


# ================================================================ dates
def loan_day_weights(rng, dates):
    n = len(dates)
    w = []
    for d in dates:
        for lo, hi, share in P.DAY_WEIGHTS_LOANS:
            hi_eff = min(hi, n)
            if lo <= d.day <= hi_eff:
                w.append(share / (hi_eff - lo + 1) * (1 + rng.uniform(-P.DAILY_NOISE, P.DAILY_NOISE)))
                break
    w = np.array(w)
    return w / w.sum()


def draw_pay_date(rng, acc, dates, loan_w):
    n = len(dates)
    if acc["habitual"]:
        return dates[int(rng.integers(24, n))]          # day 25 .. month end
    if acc["product"] == "Card":
        part = pick(rng, P.CARD_DAY_MIX)
        if part == "before_due":
            lo = max(1, CARD_DUE_DAY - P.CARD_PEAK_DAYS_BEFORE_DUE)
            return dates[int(rng.integers(lo, CARD_DUE_DAY + 1)) - 1]
        if part == "post_cycle":
            return dates[int(rng.integers(P.CARD_CYCLE_DAY, P.CARD_CYCLE_DAY + P.CARD_POST_CYCLE_BUMP_DAYS + 1)) - 1]
        return dates[int(rng.integers(0, n))]
    return dates[int(rng.choice(n, p=loan_w))]


def ptp_gap(rng):
    lo, hi = P.PTP_DATE_GAP_DAYS
    mode = sum(P.PTP_DATE_GAP_MODE) / 2
    return int(round(rng.triangular(lo, mode, hi)))


# ================================================================ remark templates
REMARKS = {
    "PTP": ["customer said he will pay {pdate}", "promised to pay Rs {amt} on {pdate}",
            "ptp {pdate} via upi", "customer agreed, will pay by {pdate}"],
    "CB": ["asked to call back in evening", "customer busy, call back tomorrow", "in meeting, call later"],
    "RNR": ["ringing", "ringing no response", "rnr"],
    "SWO": ["switched off", "phone switched off"],
    "NC": ["not reachable", "out of coverage area"],
    "RTP": ["customer refused to pay", "says no money right now, refused", "dispute raised, refused to pay"],
    "WN": ["wrong number, belongs to someone else", "wrong no"],
    "PAID": ["customer says paid on {adate}, to verify", "paid Rs {amt}, receipt asked"],
}
VISIT_NOTES = {
    "met_ptp": ["met customer, promised payment by {pdate}", "met borrower, agreed to pay by {pdate}"],
    "met_refused": ["met customer, refused to pay", "met borrower, says business down, refused"],
    "not_met_locked": ["house locked, neighbour informed", "door locked, left contact card"],
    "shifted": ["customer shifted, new address not known", "tenant changed, borrower shifted"],
    "third_party_met": ["met wife, message given", "met father, told to call back", "met brother, message given"],
}


def remark(rng, code, **kw):
    options = REMARKS[code]
    return options[int(rng.integers(len(options)))].format(**kw)


# ================================================================ simulation
def simulate():
    GA.check_params()
    rng = np.random.default_rng(P.SEED + P.SIM_SEED_OFFSET)
    fake = Faker(P.FAKER_LOCALE)
    fake.seed_instance(P.SEED + P.SIM_SEED_OFFSET)

    text_cols = {"account_no": str, "mobile": str, "pincode": str}
    opening = pd.read_csv(OUT_CLEAN / "accounts_opening.csv", dtype=text_cols)
    acc_latent = pd.read_csv(OUT_CLEAN / "accounts_latent.csv").set_index("account_id")
    agents = pd.read_csv(OUT_CLEAN / "agents.csv")
    skills = Skills(pd.read_csv(OUT_CLEAN / "agents_latent.csv"))

    callers_by_desk = agents[agents.role == "TELECALLER"].groupby("desk_product")["agent_id"].apply(list).to_dict()
    fos_by_region = agents[agents.role == "FOS"].groupby("region")["agent_id"].apply(list).to_dict()
    desk_of = {a: d for d, lst in callers_by_desk.items() for a in lst}

    def make_state(row, lat):
        return {
            "account_id": row["account_id"], "lender": row["lender"], "product": row["product"],
            "region": row["region"], "city": row["city"],
            "pos": int(row["pos"]), "tos": int(row["tos"]), "emi": int(row["emi"]),
            "e": int(row["emis_overdue"]), "dpd": int(row["dpd"]), "bucket": row["bucket"],
            "caller": row["assigned_caller_id"], "fos": row["assigned_fos_id"],
            "alloc_month": row["allocation_month"],
            "z": float(lat["latent_responsiveness"]),
            "habitual": bool(lat["latent_habitual_last_week"]),
            "paymode": lat["latent_preferred_pay_mode"],
            "active": True, "new": True, "tenure": 0,
        }

    master = opening.to_dict("records")
    accounts = [make_state(r, acc_latent.loc[r["account_id"]]) for r in master]
    for a in accounts:     # the opening book was allocated over the previous few months
        a["tenure"] = int(rng.integers(0, P.ALLOCATION_TENURE_MONTHS))
    used = {"mobiles": set(opening.mobile), "cards": set(), "loans": set()}
    for r in master:
        (used["cards"] if r["product"] == "Card" else used["loans"]).add(r["account_no"])
    seq = len(master)
    opening_total = len(master)
    lender_share = {l: c["opening_accounts"] for l, c in P.LENDERS.items()}
    region_share = {r: v["share"] for r, v in P.REGIONS.items()}

    pay_mix = build_pay_mix()
    intercepts = calibrate(accounts, skills)
    innov_sd = math.sqrt(1 - P.LATENT_PERSISTENCE ** 2)

    monthly, monthly_latent, payments, ptps, calls, visits, targets = [], [], [], [], [], [], []
    n_pay = n_ptp = n_call = n_visit = 0

    for k, month in enumerate(P.REPORT_MONTHS):
        dates = month_dates(month)
        wdays = P.working_days(month)
        wset = set(wdays)
        loan_w = loan_day_weights(rng, dates)
        active = [a for a in accounts if a["active"]]

        def snap(d):
            """Move a date to the nearest earlier working day in the month (else the next one)."""
            d0 = d
            while d not in wset and d > dates[0]:
                d -= timedelta(days=1)
            if d not in wset:
                d = d0
                while d not in wset and d < dates[-1]:
                    d += timedelta(days=1)
            return d

        # hidden willingness drifts for accounts carried over from last month
        for a in active:
            if not a["new"]:
                a["z"] = P.LATENT_PERSISTENCE * a["z"] + innov_sd * float(rng.normal())
            a["new"] = False

        # ---- monthly targets (set at month start: portfolio-based, no skill, no seasonality)
        caller_target, fos_count = {}, {}
        for a in active:
            p0 = expected_p(intercepts[a["bucket"]], score(a, k, skills, caller_skill=False, month_effect=False),
                            a["bucket"], skills.at(a["fos"], k))
            caller_target[a["caller"]] = caller_target.get(a["caller"], 0) + expected_amount(a, p0, pay_mix[(a["product"], a["bucket"])])
        for agent_id, val in sorted(caller_target.items()):
            targets.append({"report_month": month, "agent_id": agent_id, "role": "TELECALLER",
                            "desk_or_region": desk_of[agent_id], "target_type": "collection_inr",
                            "target_value": int(round(val * P.TARGET_MULT, -3))})
        visit_target = int(round(sum(P.VISITS_PER_FOS_DAY) / 2 * len(wdays)))
        for region, lst in sorted(fos_by_region.items()):
            for fos_id in lst:
                targets.append({"report_month": month, "agent_id": fos_id, "role": "FOS",
                                "desk_or_region": region, "target_type": "visits",
                                "target_value": visit_target})

        # ---- each account
        for a in active:
            b, e = a["bucket"], a["e"]
            m0, mN = dates[0], dates[-1]
            caller_skill = skills.at(a["caller"], k)
            fos_skill = skills.at(a["fos"], k)
            mix = pay_mix[(a["product"], b)]
            overdue = min(a["emi"] * e, a["tos"])

            # 2. visits
            visited = rng.random() < P.VISIT_PROB[b]
            lift = visit_lift(fos_skill) if (visited and b in P.B2PLUS) else 0.0

            # 3. probability
            p = min(sigmoid(intercepts[b] + score(a, k, skills) + lift), P.RESOLVE_CAP)

            # 4. outcome
            resolved = rng.random() < p
            txns, final_type, k_paid = [], None, 0
            if resolved:
                final_type = pick(rng, mix["res"])
                if final_type == "RB" and e < 3:
                    final_type = "Norm"
                amt, k_paid = payment_amount(rng, a, final_type)
                txns.append([draw_pay_date(rng, a, dates, loan_w), amt, final_type])
            else:
                r = mix["r_share"]
                q = min(p * (1 - r) / r / (1 - p), 0.9) if mix["non"] else 0.0
                if rng.random() < q:
                    t = pick(rng, mix["non"])
                    amt, _ = payment_amount(rng, a, t)
                    d = draw_pay_date(rng, a, dates, loan_w)
                    txns.append([d, amt, t])
                    final_type = t
                    if t == "Part" and rng.random() < P.PART_TO_STAB_PCT:
                        d2 = min(d + timedelta(days=int(rng.integers(1, P.PART_TO_STAB_DAYS + 1))), mN)
                        txns.append([d2, max(a["emi"] - amt, 1), "Part"])
                        final_type, resolved, k_paid = "Stab", True, 1

            # 6. payment rows + operational noise
            any_reversed = False
            pay_rows = []
            for d, amt, ttype in txns:
                n_pay += 1
                mode = a["paymode"] if rng.random() < P.PAY_MODE_STICKINESS else pick(rng, P.PREFERRED_PAY_MODE)
                rev_p = P.OPS_NOISE["reversal_pct_cheque_nach"] if mode in ("Cheque", "NACH") else P.OPS_NOISE["reversal_pct"]
                is_rev = rng.random() < rev_p
                any_reversed |= is_rev
                posting = d
                if rng.random() < P.OPS_NOISE["late_posting_pct"]:
                    posting = d + timedelta(days=int(rng.integers(P.OPS_NOISE["late_posting_days"][0],
                                                                  P.OPS_NOISE["late_posting_days"][1] + 1)))
                credited = a["caller"]
                if rng.random() < P.OPS_NOISE["credited_caller_differs_pct"]:
                    pool = [c for c in callers_by_desk[a["product"]] if c != a["caller"]] or \
                           [c for c in desk_of if c != a["caller"]]
                    credited = pool[int(rng.integers(len(pool)))]
                lf_amt, lf_date = amt, posting
                if rng.random() < P.OPS_NOISE["working_copy_mismatch_pct"]:
                    if rng.random() < 0.5:
                        lf_amt = int(round(amt * rng.uniform(0.9, 1.1), -2)) or amt
                    else:
                        lf_date = posting + timedelta(days=int(rng.integers(*P.LENDER_FILE_DATE_SHIFT)) * int(rng.choice([-1, 1])))
                cycle = None
                if a["product"] == "Card":
                    cycle = month
                    if (abs(d.day - P.CARD_CYCLE_DAY) <= P.OPS_NOISE["card_wrong_cycle_window_days"]
                            and rng.random() < P.OPS_NOISE["card_wrong_cycle_pct"]):
                        cycle = shift_month(month, 1 if d.day <= P.CARD_CYCLE_DAY else -1)
                pay_rows.append({
                    "payment_id": f"P{n_pay:06d}", "report_month": month, "account_id": a["account_id"],
                    "lender": a["lender"], "product": a["product"],
                    "pay_date": d.isoformat(), "posting_date": posting.isoformat(),
                    "amount": int(amt), "txn_pay_type": ttype, "pay_mode": mode,
                    "assigned_caller_id": a["caller"], "credited_caller_id": credited,
                    "is_reversed": is_rev,
                    "reversal_date": (d + timedelta(days=int(rng.integers(P.REVERSAL_DAYS[0], P.REVERSAL_DAYS[1] + 1)))).isoformat() if is_rev else None,
                    "lender_file_amount": int(lf_amt), "lender_file_date": lf_date.isoformat(),
                    "lender_cycle_month": cycle,
                })
            payments.extend(pay_rows)
            valid = [(d, amt) for (d, amt, _), row in zip(txns, pay_rows) if not row["is_reversed"]]
            total_paid = sum(amt for _, amt in valid)
            if any_reversed:
                resolved, k_paid = False, 0
                if total_paid == 0:
                    final_type = None
                elif final_type == "Stab":          # part + top-up where one leg bounced
                    final_type = "Part"

            # 5a. PTPs (a non-payer may be unreachable all month - mostly the unwilling ones)
            unreachable = (not valid) and rng.random() < sigmoid(P.UNREACHABLE_BASE - P.UNREACHABLE_BETA * a["z"])
            acct_ptps = []

            def add_ptp(created, promised, amount, status, actual_d=None, actual_amt=None, repromised=False):
                created = snap(max(min(created, mN), m0))
                promised = max(min(promised, mN), created)
                acct_ptps.append({"created_date": created, "promised_date": promised,
                                  "promised_amount": int(amount), "status": status,
                                  "actual_date": actual_d, "actual_amount": actual_amt,
                                  "repromised": repromised})

            def ask_amount():
                return overdue if rng.random() < P.ASK_FULL_OVERDUE_PCT else a["emi"]

            if valid:
                first_d = min(d for d, _ in valid)
                promised = first_d + timedelta(days=int(rng.integers(0, 3)))
                created = min(promised - timedelta(days=ptp_gap(rng)), first_d)
                if resolved:
                    if rng.random() < P.PTP_PARTLY_KEPT_RESOLVED_PCT:
                        status, p_amt = "partly_kept", int(round(total_paid * rng.uniform(1.3, 2.0)))
                    else:
                        status, p_amt = "kept", total_paid
                    n_prior = rng.poisson(P.PTP_PRIOR_BROKEN_LAMBDA[b] / caller_skill)
                else:
                    status, p_amt = "partly_kept", max(a["emi"], int(round(total_paid * rng.uniform(1.3, 2.5))))
                    n_prior = rng.poisson(P.PTP_PARTIAL_PAYER_EXTRA_LAMBDA)
                anchor = created
                for _ in range(n_prior):
                    pr = anchor - timedelta(days=int(rng.integers(1, 4)))
                    cr = pr - timedelta(days=ptp_gap(rng))
                    if cr < m0:
                        break
                    add_ptp(cr, pr, ask_amount(), "broken", repromised=True)
                    anchor = cr
                add_ptp(created, promised, p_amt, status, first_d, total_paid)
            else:
                lam = 0.0 if unreachable else P.PTP_UNRESOLVED_LAMBDA[b] * math.exp(-P.PTP_UNWILLING_BETA * a["z"])
                n_ptp_u = rng.poisson(lam)
                created_days = sorted(wdays[int(i)] for i in rng.integers(0, len(wdays), n_ptp_u))
                for j, cr in enumerate(created_days):
                    add_ptp(cr, cr + timedelta(days=ptp_gap(rng)), ask_amount(), "broken",
                            repromised=(j < len(created_days) - 1))
            acct_ptps.sort(key=lambda x: x["created_date"])
            for pt in acct_ptps:
                n_ptp += 1
                ptps.append({
                    "ptp_id": f"T{n_ptp:06d}", "report_month": month, "account_id": a["account_id"],
                    "agent_id": a["caller"], "created_date": pt["created_date"].isoformat(),
                    "promised_date": pt["promised_date"].isoformat(), "promised_amount": pt["promised_amount"],
                    "status": pt["status"],
                    "actual_date": pt["actual_date"].isoformat() if pt["actual_date"] else None,
                    "actual_amount": pt["actual_amount"], "repromised": pt["repromised"],
                })

            # 5b. calls
            lo, hi = P.CALL_ATTEMPTS[b]
            n_attempts = int(rng.integers(lo, hi + 1))
            events = [(pt["created_date"], "PTP", pt) for pt in acct_ptps]
            if valid and rng.random() < P.PAID_VERIFY_CALL_PCT:
                events.append((snap(min(max(d for d, _ in valid) + timedelta(days=int(rng.integers(1, 4))), mN)), "PAID", None))
            elif not valid and not unreachable and rng.random() < P.FALSE_PAID_CLAIM_PCT:
                events.append((wdays[int(rng.integers(len(wdays)))], "PAID", None))
            weights = P.R_CODE_WEIGHT_RESOLVED if resolved else P.R_CODE_WEIGHT_UNRESOLVED
            other_mix = {c: P.R_CODE_MIX[c] * w for c, w in weights.items()
                         if not unreachable or c in P.NONCONTACT_CODES}
            for _ in range(max(n_attempts - len(events), 0)):
                events.append((wdays[int(rng.integers(len(wdays)))], pick(rng, other_mix), None))
            events = [(d, rand_time(rng, P.CALL_HOURS), code, pt) for d, code, pt in events]
            events.sort(key=lambda x: (x[0], x[1]))
            entries = []
            for d, t, code, pt in events:
                n_call += 1
                if code == "PTP":
                    text = remark(rng, "PTP", pdate=pt["promised_date"].strftime("%d.%m.%Y"), amt=pt["promised_amount"])
                elif code == "PAID":
                    adate = (min(d for d, _ in valid) if valid else d).strftime("%d.%m.%Y")
                    text = remark(rng, "PAID", adate=adate, amt=total_paid or a["emi"])
                else:
                    text = remark(rng, code)
                calls.append({"call_id": f"C{n_call:07d}", "report_month": month, "account_id": a["account_id"],
                              "caller_id": a["caller"], "call_date": d.isoformat(), "call_time": t,
                              "r_code": code, "remark": text})
                entries.append(f"{ddmmyyyy(d)}..{text}")
            codes = [c for _, _, c, _ in events]
            call_remarks = " // ".join(reversed(entries))

            # 5c. field visits
            n_visits = 0
            if visited:
                n_visits = 1 + int(rng.random() < (P.VISITS_PER_VISITED_ACCOUNT - 1))
                vw = P.VISIT_OUTCOME_WEIGHT_RESOLVED if resolved else P.VISIT_OUTCOME_WEIGHT_UNRESOLVED
                vmix = {o: P.VISIT_OUTCOME_MIX[o] * vw[o] for o in vw}
                for _ in range(n_visits):
                    n_visit += 1
                    vd = wdays[int(rng.integers(len(wdays)))]
                    outcome = pick(rng, vmix)
                    notes = VISIT_NOTES[outcome]
                    note = notes[int(rng.integers(len(notes)))].format(
                        pdate=(vd + timedelta(days=ptp_gap(rng))).strftime("%d.%m.%Y"))
                    visits.append({"visit_id": f"V{n_visit:06d}", "report_month": month,
                                   "account_id": a["account_id"], "fos_id": a["fos"],
                                   "region": a["region"], "city": a["city"],
                                   "visit_date": vd.isoformat(), "visit_time": rand_time(rng, P.VISIT_HOURS),
                                   "outcome": outcome, "visit_note": note})

            # early-warning signals observed this month
            n_broken = sum(1 for pt in acct_ptps if pt["status"] == "broken")
            ews_broken = n_broken >= P.BROKEN_PTP_THRESHOLD
            ews_rnr = max_streak(codes, "RNR") >= P.RNR_STREAK_THRESHOLD
            ews_novisit = (b in P.B2PLUS) and not visited

            # 7. month-end transition
            withdraw, e_next = None, e
            if resolved and final_type == "Settle":
                status, withdraw = "settled", "settled"
            elif resolved and final_type == "Norm":
                status = "normalised"
                withdraw = "cured" if P.CHURN["withdraw_cured"] else None
                e_next = 1
            elif resolved and final_type == "Stab":
                status = "stabilised"
            elif resolved and final_type == "RB":
                status, e_next = "rolled_back", e - k_paid + 1
            elif b == "NPA":
                status, e_next = "npa_unpaid", min(e + 1, NPA_MAX_EMIS)
            else:
                prf = P.ROLL_FORWARD_UNPAID
                prf += P.EWS_ADDERS["broken_ptp_2plus"] * ews_broken
                prf += P.EWS_ADDERS["rnr_streak_5plus"] * ews_rnr
                prf += P.EWS_ADDERS["no_visit_b2plus"] * ews_novisit
                if rng.random() < min(prf, P.ROLL_FORWARD_CAP):
                    status, e_next = "rolled_forward", e + 1
                else:
                    status = "stayed"

            last_ptp = acct_ptps[-1] if acct_ptps else None
            monthly.append({
                "report_month": month, "account_id": a["account_id"], "lender": a["lender"],
                "product": a["product"], "region": a["region"], "allocation_month": a["alloc_month"],
                "assigned_caller_id": a["caller"], "assigned_fos_id": a["fos"],
                "pos": a["pos"], "tos": a["tos"], "emi": a["emi"], "dpd": a["dpd"], "bucket": b,
                "emis_overdue": e, "overdue_amount": overdue,
                "calls_made": len(events), "contacted": any(c in P.CONTACT_CODES for c in codes),
                "last_r_code": codes[-1] if codes else None, "call_remarks": call_remarks,
                "ptp_count": len(acct_ptps),
                "last_ptp_date": last_ptp["promised_date"].isoformat() if last_ptp else None,
                "last_ptp_amount": last_ptp["promised_amount"] if last_ptp else None,
                "visit_count": n_visits,
                "paid": total_paid > 0, "total_paid": total_paid, "pay_type": final_type,
                "last_payment_date": max(d for d, _ in valid).isoformat() if valid else None,
                "resolved": resolved, "month_end_status": status, "withdrawn_after": withdraw,
            })
            monthly_latent.append({
                "report_month": month, "account_id": a["account_id"], "z": round(a["z"], 3),
                "p_resolve": round(p, 4), "visited": visited, "caller_skill": round(caller_skill, 3),
                "ews_broken_ptp_2plus": ews_broken, "ews_rnr_streak_5plus": ews_rnr,
                "ews_no_visit_b2plus": ews_novisit,
            })

            # stash next state
            new_tos = max(a["tos"] - total_paid, 0)
            new_pos = max(int(round(a["pos"] - total_paid * a["pos"] / a["tos"])), 0) if a["tos"] else 0
            if new_tos == 0 and withdraw is None:
                withdraw = "closed"
                monthly[-1]["withdrawn_after"] = "closed"
            a["_next"] = (withdraw, e_next, new_tos, new_pos)
            a["_row"] = monthly[-1]

        # ---- apply transitions, random recalls
        for a in active:
            withdraw, e_next, new_tos, new_pos = a.pop("_next")
            a["tenure"] += 1
            row = a.pop("_row")
            if withdraw is None and a["tenure"] >= P.ALLOCATION_TENURE_MONTHS and not row["resolved"]:
                withdraw = "allocation_ended"
                row["withdrawn_after"] = withdraw
            recall_p = P.CHURN["random_recall_pct"] + (P.NPA_EXTRA_RECALL_PCT if a["bucket"] == "NPA" else 0.0)
            if withdraw is None and rng.random() < recall_p:
                withdraw = "recalled"
                row["withdrawn_after"] = "recalled"
            if withdraw:
                a["active"] = False
                continue
            a["e"] = e_next
            a["bucket"] = bucket_from_emis(e_next)
            a["dpd"] = dpd_from_emis(rng, e_next)
            a["tos"], a["pos"] = new_tos, min(new_pos, new_tos)
            if a["product"] == "Card":
                a["emi"] = max(int(round(a["tos"] * P.LENDERS[a["lender"]]["min_due_pct_of_tos"])), 1)

        # ---- new allocations for next month
        if k < K - 1:
            next_month = P.REPORT_MONTHS[k + 1]
            still = [a for a in accounts if a["active"]]
            band = P.CHURN["book_size_band"]
            desired = int(round(opening_total * (1 + rng.uniform(-band, band))))
            load = {}
            for a in still:
                load[a["caller"]] = load.get(a["caller"], 0) + 1
            for _ in range(max(desired - len(still), 0)):
                seq += 1
                lender = pick(rng, lender_share)
                product = P.LENDERS[lender]["product"]
                region = pick(rng, region_share)
                caller = min(callers_by_desk[product], key=lambda c: load.get(c, 0))
                load[caller] = load.get(caller, 0) + 1
                fos = fos_by_region[region][int(rng.integers(len(fos_by_region[region])))]
                alloc_mix = P.CHURN["new_alloc_bucket_mix"]
                if alloc_mix == "opening":
                    alloc_mix = P.OPENING_BUCKET_MIX[product]
                row, lat = GA.make_account(rng, fake, seq, lender, pick(rng, alloc_mix),
                                           region, caller, fos, next_month, used)
                master.append(row)
                accounts.append(make_state(row, lat))

    return {
        "accounts_master": pd.DataFrame(master),
        "accounts_monthly": pd.DataFrame(monthly),
        "payments": pd.DataFrame(payments),
        "ptp_tracker": pd.DataFrame(ptps),
        "calls": pd.DataFrame(calls),
        "field_visits": pd.DataFrame(visits),
        "agent_targets": pd.DataFrame(targets),
        "accounts_monthly_latent": pd.DataFrame(monthly_latent),
    }


# ================================================================ dictionaries
DICTS = {
    "accounts_monthly": [
        ("report_month", "text (YYYY-MM)", "Month of this snapshot."),
        ("account_id", "text", "Key to accounts_master."),
        ("lender / product / region", "text", "Copied from the master for convenience."),
        ("allocation_month", "text", "Month the account was first allocated."),
        ("assigned_caller_id / assigned_fos_id", "text", "Owners this month."),
        ("pos / tos / emi", "integer (INR)", "Balances at month start. Card emi = minimum due."),
        ("dpd / bucket / emis_overdue / overdue_amount", "mixed", "Delinquency at month start (see bucket definition in accounts_opening dictionary)."),
        ("calls_made", "integer", "Call attempts this month."),
        ("contacted", "boolean", "At least one right-party contact (PTP, CB, RTP or PAID)."),
        ("last_r_code / call_remarks", "text", "Latest R code; dated remarks, newest first, joined by ' // '."),
        ("ptp_count / last_ptp_date / last_ptp_amount", "mixed", "Promises made this month and the latest one."),
        ("visit_count", "integer", "Field visits this month."),
        ("paid / total_paid", "mixed", "Any non-reversed payment; total non-reversed amount."),
        ("pay_type", "text", "Final pay type for the month: Norm, Stab, RB, RF, Part, Settle, or empty."),
        ("last_payment_date", "date", "Latest non-reversed payment date."),
        ("resolved", "boolean", "Did not roll forward: Norm, Stab, RB or Settle (after reversals)."),
        ("month_end_status", "text", "normalised, stabilised, rolled_back, rolled_forward, stayed, settled or npa_unpaid."),
        ("withdrawn_after", "text", "Why the account left the book after this month: cured, settled, recalled, allocation_ended (lender pulled it back after the allocation period), closed, or empty."),
    ],
    "payments": [
        ("payment_id", "text", "One row per transaction."),
        ("pay_date / posting_date", "date", "Date paid; date it appeared in the system (late posting 1-2 days)."),
        ("amount", "integer (INR)", "Transaction amount."),
        ("txn_pay_type", "text", "Pay type of this transaction. A Part followed by a Part top-up makes the month a Stab."),
        ("pay_mode", "text", "UPI, NACH, Cash, Cheque or NEFT."),
        ("assigned_caller_id / credited_caller_id", "text", "Owner vs the caller who got credit (they differ ~10%)."),
        ("is_reversed / reversal_date", "mixed", "Bounced payment and when the bounce was reported."),
        ("lender_file_amount / lender_file_date", "mixed", "What the lender's file says; differs from the working copy ~4%."),
        ("lender_cycle_month", "text", "Cards only: statement cycle month the lender booked it to (can differ near the 20th)."),
    ],
    "ptp_tracker": [
        ("ptp_id", "text", "One row per promise."),
        ("agent_id", "text", "Caller who took the promise."),
        ("created_date / promised_date / promised_amount", "mixed", "When made, when due, how much."),
        ("status", "text", "kept, partly_kept or broken."),
        ("actual_date / actual_amount", "mixed", "Payment that answered the promise, if any."),
        ("repromised", "boolean", "A broken promise followed by a new promise in the same month."),
    ],
    "calls": [
        ("call_id", "text", "One row per call attempt."),
        ("caller_id", "text", "Assigned tele-caller."),
        ("call_date / call_time", "mixed", "Working days, 09:00-19:00."),
        ("r_code", "text", "PTP, CB, RNR, SWO, NC, RTP, WN or PAID."),
        ("remark", "text", "Free-text remark for this attempt."),
    ],
    "field_visits": [
        ("visit_id", "text", "One row per visit (DCR)."),
        ("fos_id / region / city", "text", "Field officer and location."),
        ("visit_date / visit_time", "mixed", "Working days, 10:00-18:00."),
        ("outcome", "text", "met_ptp, met_refused, not_met_locked, shifted or third_party_met."),
        ("visit_note", "text", "Free-text note."),
    ],
    "agent_targets": [
        ("report_month / agent_id / role", "text", "Who and when."),
        ("desk_or_region", "text", "Product desk (callers) or region (FOS)."),
        ("target_type / target_value", "mixed", "collection_inr for callers: regular collection excluding settlements, portfolio-based, set at month start. visits for FOS."),
    ],
}


# ================================================================ sanity report
def report(t):
    am, pay, ptp, calls, vis, tgt, lat = (t["accounts_monthly"], t["payments"], t["ptp_tracker"],
                                         t["calls"], t["field_visits"], t["agent_targets"],
                                         t["accounts_monthly_latent"])
    agents_latent = pd.read_csv(OUT_CLEAN / "agents_latent.csv").set_index("agent_id")
    pct = lambda x: f"{x:.0%}"
    print("\n" + "=" * 70 + "\nSANITY REPORT\n" + "=" * 70)

    print("\n1. Book size and bucket mix by month")
    mix = pd.crosstab(am.report_month, am.bucket, normalize="index")[P.BUCKETS]
    mix.insert(0, "accounts", am.groupby("report_month").size())
    print(mix.round(2).to_string())

    print("\n2. Resolution by bucket (all months) vs target")
    rows = []
    for b in P.BUCKETS:
        g = am[am.bucket == b]
        rows.append({"bucket": b, "target": pct(P.RESOLUTION_TARGET[b]), "by_count": pct(g.resolved.mean()),
                     "by_pos": pct((g.pos * g.resolved).sum() / g.pos.sum())})
    print(pd.DataFrame(rows).to_string(index=False))
    print("   by product:", {p: pct(v) for p, v in am.groupby("product").resolved.mean().items()})

    print("\n3. Roll rates: bucket this month -> next month (accounts still in the book), plus exits")
    nxt = am[["report_month", "account_id", "bucket"]].copy()
    nxt["report_month"] = nxt.report_month.map(lambda m: shift_month(m, -1))
    j = am.merge(nxt, on=["report_month", "account_id"], how="left", suffixes=("", "_next"))
    j = j[j.report_month != P.REPORT_MONTHS[-1]]
    j["to"] = j.bucket_next.fillna(j.withdrawn_after.fillna("?"))
    order = P.BUCKETS + ["cured", "settled", "recalled", "allocation_ended", "closed"]
    rr = pd.crosstab(j.bucket, j.to, normalize="index").reindex(index=P.BUCKETS, columns=order, fill_value=0)
    print(rr.round(2).to_string())

    print("\n4. PTP outcomes (target kept 55 / partly 15 / broken 30)")
    print("   overall:", {s: pct(v) for s, v in ptp.status.value_counts(normalize=True).items()})
    pb = ptp.merge(am[["report_month", "account_id", "bucket"]], on=["report_month", "account_id"])
    print(pd.crosstab(pb.bucket, pb.status, normalize="index").reindex(P.BUCKETS).round(2).to_string())

    print("\n5. Calls")
    print(f"   attempts: {len(calls):,}   contact rate per attempt: {pct(calls.r_code.isin(P.CONTACT_CODES).mean())}"
          f"   accounts contacted at least once in the month: {pct(am.contacted.mean())}")
    print("   R code share:", {c: pct(v) for c, v in calls.r_code.value_counts(normalize=True).items()})

    print("\n6. Payments")
    valid = pay[~pay.is_reversed]
    print(f"   transactions: {len(pay):,}   reversed: {pct(pay.is_reversed.mean())}   "
          f"late posted: {pct((pay.pay_date != pay.posting_date).mean())}   "
          f"credited caller differs: {pct((pay.assigned_caller_id != pay.credited_caller_id).mean())}")
    day = pd.to_datetime(valid.pay_date).dt.day
    loans = valid["product"] != "Card"
    bands = pd.cut(day[loans], [0, 10, 20, 27, 31], labels=["1-10", "11-20", "21-27", "28-31"])
    print("   loan payment day bands (target 45/25/12/18):", {k: pct(v) for k, v in bands.value_counts(normalize=True).sort_index().items()})
    cday = day[~loans]
    print(f"   card payments on days 3-8: {pct(cday.between(3, 8).mean())}")
    coll = valid.groupby("report_month").amount.sum() / 1e7
    print("   collection by month (INR crore):", {m: round(v, 2) for m, v in coll.items()})

    print("\n7. Tele-callers: regular collection (excl. settlements) vs target, all months")
    regular = valid[valid.txn_pay_type != "Settle"]
    ct = tgt[tgt.target_type == "collection_inr"].groupby("agent_id").target_value.sum()
    cc = regular.groupby("credited_caller_id").amount.sum()
    res = am.groupby("assigned_caller_id").resolved.mean()
    df = pd.DataFrame({"profile": agents_latent.profile, "achievement": cc / ct, "resolution": res}).loc[ct.index]
    df["achievement"] = df.achievement.map(pct)
    df["resolution"] = df.resolution.map(pct)
    print(df.to_string())
    trainee = agents_latent.index[agents_latent.profile == "trainee"][0]
    tm = tgt[tgt.agent_id == trainee].set_index("report_month").target_value
    ta = regular[regular.credited_caller_id == trainee].groupby("report_month").amount.sum()
    print(f"   trainee {trainee} achievement by month:", {m: pct(ta.get(m, 0) / v) for m, v in tm.items()})

    print("\n8. Field visits")
    ld = lat.merge(am[["report_month", "account_id", "bucket", "resolved"]], on=["report_month", "account_id"])
    b2 = ld[ld.bucket.isin(P.B2PLUS)]
    print(f"   B2+ resolution: visited {pct(b2[b2.visited].resolved.mean())} vs not visited {pct(b2[~b2.visited].resolved.mean())}")
    per_day = vis.groupby(["report_month", "fos_id"]).size().groupby("report_month").mean()
    wd = {m: len(P.working_days(m)) for m in P.REPORT_MONTHS}
    print("   visits per FOS per working day:", {m: round(v / wd[m], 1) for m, v in per_day.items()})

    print("\n9. Early warning: do this month's signals predict FAILING TO RESOLVE next month?")
    print("   (X-B3 accounts still in the book next month, compared within bucket; no-visit applies to B2-B3)")
    nxt = am[["report_month", "account_id", "resolved"]].copy()
    nxt["report_month"] = nxt.report_month.map(lambda m: shift_month(m, -1))
    lj = ld.merge(nxt, on=["report_month", "account_id"], how="inner", suffixes=("", "_next"))
    lj = lj[lj.bucket != "NPA"].copy()
    lj["unresolved_next"] = ~lj.resolved_next.astype(bool)
    for flag in ["ews_broken_ptp_2plus", "ews_rnr_streak_5plus", "ews_no_visit_b2plus"]:
        base = lj[lj.bucket.isin(["B2", "B3"])] if flag == "ews_no_visit_b2plus" else lj
        g = base.groupby(["bucket", flag]).unresolved_next.mean().unstack()
        parts = [f"{b} {pct(g.loc[b].get(True, float('nan')))} vs {pct(g.loc[b].get(False, float('nan')))}"
                 for b in [x for x in P.BUCKETS if x in g.index]]
        print(f"   {flag:24s} flagged vs not: " + ",  ".join(parts) + f"   (n flagged = {int(base[flag].sum())})")


def main():
    t = simulate()
    OUT_CLEAN.mkdir(parents=True, exist_ok=True)
    OUT_DICT.mkdir(parents=True, exist_ok=True)
    for name, df in t.items():
        df.to_csv(OUT_CLEAN / f"{name}.csv", index=False, encoding="utf-8-sig")
    for name, entries in DICTS.items():
        GA.write_dictionary(entries, OUT_DICT / f"{name}_dictionary.csv")
    print("Rows written:")
    for name, df in t.items():
        print(f"  {name + '.csv':32s} {len(df):>8,}")
    report(t)


if __name__ == "__main__":
    main()
