"""
generate_accounts.py - step 2 of the synthetic data generator.

Builds the opening book for the first report month (April 2026):
  output/clean/agents.csv              public agent list
  output/clean/agents_latent.csv       hidden agent skill (ground truth)
  output/clean/accounts_opening.csv    public account master, opening month
  output/clean/accounts_latent.csv     hidden borrower traits (ground truth)
  output/dictionary/accounts_opening_dictionary.csv
  output/dictionary/agents_dictionary.csv

Run from the project root:  py -m generator.generate_accounts
Every number comes from generator/params.py.
"""
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

from generator import params as P

ROOT = Path(__file__).resolve().parent.parent
OUT_CLEAN = ROOT / "output" / "clean"
OUT_DICT = ROOT / "output" / "dictionary"


# ---------------------------------------------------------------- helpers
def check_params():
    """Fail fast if section N of params.py is inconsistent."""
    products = {cfg["product"] for cfg in P.LENDERS.values()}
    assert set(P.CALLER_DESK) == products, "CALLER_DESK must list every product exactly once"
    assert sum(P.CALLER_DESK.values()) == P.TELECALLERS, "CALLER_DESK must add up to TELECALLERS"
    for region, cities in P.REGION_CITIES.items():
        assert abs(sum(cities.values()) - 1) < 1e-6, f"REGION_CITIES[{region}] must sum to 1"
        for city in cities:
            assert city in P.PINCODE_PREFIX, f"PINCODE_PREFIX missing {city}"
    assert set(P.REGION_CITIES) == set(P.REGIONS), "REGION_CITIES must match REGIONS"
    assert abs(sum(P.PREFERRED_PAY_MODE.values()) - 1) < 1e-6, "PREFERRED_PAY_MODE must sum to 1"
    for lender in P.LENDERS:
        if P.LENDERS[lender]["product"] != "Card":
            assert lender in P.LOAN_ACCOUNT_PREFIX, f"LOAN_ACCOUNT_PREFIX missing {lender}"


def weighted_choice(rng, mapping, size=None):
    """Pick key(s) from {key: weight}. Returns a str, or a list of str when size is given."""
    keys = list(mapping)
    probs = np.array([mapping[k] for k in keys], dtype=float)
    probs = probs / probs.sum()
    picks = rng.choice(len(keys), size=size, p=probs)
    if size is None:
        return keys[int(picks)]
    return [keys[int(i)] for i in picks]


def random_date(rng, start, end):
    span = (end - start).days
    return start + timedelta(days=int(rng.integers(0, span + 1)))


def luhn_check_digit(body):
    """Check digit that would make `body + digit` pass the Luhn test."""
    total = 0
    for i, ch in enumerate(reversed(body)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def luhn_valid(number):
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def fake_card_number(rng, used):
    """16 digits, prefix 9, deliberately FAILS Luhn - can never be a real card."""
    n_random = P.CARD_LENGTH - 1 - len(P.CARD_PREFIX)
    while True:
        body = P.CARD_PREFIX + "".join(str(d) for d in rng.integers(0, 10, n_random))
        check = luhn_check_digit(body)
        if P.CARD_FAIL_LUHN:
            check = (check + 1) % 10
        number = body + str(check)
        if number not in used:
            used.add(number)
            return number


def fake_loan_number(rng, used, prefix):
    while True:
        number = prefix + "".join(str(d) for d in rng.integers(0, 10, P.LOAN_ACCOUNT_DIGITS))
        if number not in used:
            used.add(number)
            return number


def fake_mobile(rng, used):
    """10 digits starting 1-5. Indian mobiles start 6-9, so these can never be real."""
    while True:
        number = str(int(rng.choice(P.MOBILE_FIRST_DIGITS))) + "".join(str(d) for d in rng.integers(0, 10, 9))
        if number not in used:
            used.add(number)
            return number


def draw_skill(rng):
    lo, hi = P.SKILL_CLIP
    return round(float(np.clip(rng.normal(P.SKILL_MEAN, P.SKILL_SD), lo, hi)), 3)


# ---------------------------------------------------------------- agents
def build_agents(rng, fake):
    public, latent = [], []
    used_first = set()

    def new_name():
        # Unique first names, so a short name like "DHIRAJ" maps to exactly one agent.
        while True:
            first, last = fake.first_name(), fake.last_name()
            if first not in used_first and " " not in first:
                used_first.add(first)
                return first, last

    join_lo, join_hi = (date(*d) for d in P.AGENT_JOIN_RANGE)

    def add(agent_id, role, desk, region, tl_id, profile, s_start, s_end, join):
        first, last = new_name()
        public.append({
            "agent_id": agent_id, "agent_name": f"{first} {last}", "short_name": first.upper(),
            "role": role, "desk_product": desk, "region": region,
            "team_lead_id": tl_id, "join_date": join.isoformat(),
        })
        latent.append({"agent_id": agent_id, "profile": profile,
                       "skill_start": s_start, "skill_end": s_end})

    # Team leads
    for tl_id in P.TEAM_LEAD_SCOPE:
        add(tl_id, "TEAM_LEAD", None, None, None, "lead", None, None, random_date(rng, join_lo, join_hi))

    caller_tl = next(t for t, s in P.TEAM_LEAD_SCOPE.items() if s["role"] == "TELECALLER")

    # Tele-callers, one desk per product
    cast_done = set()
    n = 0
    for product, count in P.CALLER_DESK.items():
        for _ in range(count):
            n += 1
            profile, s_start, join = "normal", draw_skill(rng), random_date(rng, join_lo, join_hi)
            s_end = s_start
            for role_name, desk in P.CALLER_CAST_DESK.items():
                if desk == product and role_name not in cast_done:
                    cast_done.add(role_name)
                    if role_name == "star_caller":
                        profile, s_start = "star", P.FORCED_CAST["star_caller"]
                    elif role_name == "weak_caller":
                        profile, s_start = "weak", P.FORCED_CAST["weak_caller"]
                    else:
                        profile = "trainee"
                        s_start = P.FORCED_CAST["trainee_caller_start"]
                        join = date(*P.TRAINEE_JOIN_DATE)
                    s_end = (P.FORCED_CAST["trainee_caller_end"] if profile == "trainee" else s_start)
                    break
            add(f"TC{n:02d}", "TELECALLER", product, None, caller_tl, profile, s_start, s_end, join)

    # Field officers, by region
    cast_done = set()
    n = 0
    for region, cfg in P.REGIONS.items():
        tl_id = next(t for t, s in P.TEAM_LEAD_SCOPE.items()
                     if s["role"] == "FOS" and region in s["regions"])
        for _ in range(cfg["fos"]):
            n += 1
            profile, s_start = "normal", draw_skill(rng)
            for role_name, reg in P.FOS_CAST_REGION.items():
                if reg == region and role_name not in cast_done:
                    cast_done.add(role_name)
                    profile = "star" if role_name == "star_fos" else "weak"
                    s_start = P.FORCED_CAST[role_name]
                    break
            add(f"FO{n:02d}", "FOS", None, region, tl_id, profile, s_start, s_start,
                random_date(rng, join_lo, join_hi))

    return pd.DataFrame(public), pd.DataFrame(latent)


# ---------------------------------------------------------------- accounts
def build_accounts(rng, fake, agents):
    callers_by_desk = (agents[agents.role == "TELECALLER"]
                       .groupby("desk_product")["agent_id"].apply(list).to_dict())
    fos_by_region = (agents[agents.role == "FOS"]
                     .groupby("region")["agent_id"].apply(list).to_dict())
    region_share = {r: v["share"] for r, v in P.REGIONS.items()}
    first_month = P.REPORT_MONTHS[0]

    rows, latent = [], []
    used_mobiles, used_cards, used_loans = set(), set(), set()
    seq = 0

    for lender, cfg in P.LENDERS.items():
        product, n = cfg["product"], cfg["opening_accounts"]
        buckets = weighted_choice(rng, P.OPENING_BUCKET_MIX[product], n)
        regions = weighted_choice(rng, region_share, n)
        sigma = math.log(cfg["pos_max"] / cfg["pos_min"]) / P.POS_SIGMA_DIVISOR
        pos_arr = np.clip(rng.lognormal(math.log(cfg["pos_median"]), sigma, n),
                          cfg["pos_min"], cfg["pos_max"])
        callers = callers_by_desk[product]

        for i in range(n):
            seq += 1
            bucket, region = buckets[i], regions[i]
            city = weighted_choice(rng, P.REGION_CITIES[region])

            # Exposure
            pos = int(round(float(pos_arr[i])))
            tos = int(round(pos * rng.uniform(*cfg["tos_pos"])))
            if product == "Card":
                emi = int(round(tos * cfg["min_due_pct_of_tos"]))      # minimum amount due
                account_no = fake_card_number(rng, used_cards)
            else:
                emi = int(round(pos * cfg["emi_pct_of_pos"]))
                account_no = fake_loan_number(rng, used_loans, P.LOAN_ACCOUNT_PREFIX[lender])

            # Delinquency: EMIs overdue follows from DPD, so the two always agree
            lo, hi = P.DPD_RANGE[bucket]
            dpd = int(rng.integers(lo, hi + 1))
            e_lo, e_hi = P.EMIS_OVERDUE[bucket]
            emis_overdue = min(max(math.ceil(dpd / 30), e_lo), e_hi)
            overdue = min(emi * emis_overdue, tos)

            # People
            first, last = fake.first_name(), fake.last_name()
            borrower = f"{first} {last}"
            co_app = None
            if rng.random() < P.CO_APPLICANT_PCT[product]:
                co_last = last if rng.random() < P.CO_APPLICANT_SAME_SURNAME_PCT else fake.last_name()
                co_app = f"{fake.first_name()} {co_last}"
            enterprise = None
            if product == "Business":
                enterprise = f"{last} {rng.choice(P.ENTERPRISE_SUFFIXES)}"

            rows.append({
                # identity
                "account_id": f"A{seq:05d}", "lender": lender, "product": product,
                "account_no": account_no,
                # borrower
                "borrower_name": borrower, "co_applicant_name": co_app, "enterprise_name": enterprise,
                "mobile": fake_mobile(rng, used_mobiles),
                "address": f"{fake.street_address().replace(chr(10), ', ')}, {city}",
                "city": city, "region": region, "state": P.STATE,
                "pincode": P.PINCODE_PREFIX[city] + f"{int(rng.integers(1, 100)):03d}",
                # exposure
                "pos": pos, "tos": tos, "emi": emi,
                # delinquency
                "dpd": dpd, "bucket": bucket, "emis_overdue": emis_overdue, "overdue_amount": overdue,
                # allocation
                "allocation_month": first_month,
                "assigned_caller_id": callers[i % len(callers)],
                "assigned_fos_id": str(rng.choice(fos_by_region[region])),
            })
            latent.append({
                "account_id": f"A{seq:05d}",
                "latent_responsiveness": round(float(rng.normal(0, P.RESPONSIVENESS_SD)), 3),
                "latent_habitual_last_week": bool(rng.random() < P.HABITUAL_LAST_WEEK_PCT),
                "latent_preferred_pay_mode": weighted_choice(rng, P.PREFERRED_PAY_MODE),
            })

    return pd.DataFrame(rows), pd.DataFrame(latent)


# ---------------------------------------------------------------- dictionaries
ACCOUNTS_DICT = [
    ("account_id", "text", "Internal synthetic key, unique per account (A00001...)."),
    ("lender", "text", "Fictional lender that allocated the account."),
    ("product", "text", "Card, Home, Education, Business or Personal."),
    ("account_no", "text", "Lender account number. Cards: 16 digits, prefix 9, deliberately fails Luhn. Loans: lender prefix + 10 digits. Store as text, never as a number."),
    ("borrower_name", "text", "Fake name (Faker en_IN)."),
    ("co_applicant_name", "text", "Co-applicant, if any (always for Education, often for Home)."),
    ("enterprise_name", "text", "Business name for Business loans."),
    ("mobile", "text", "10 digits starting 1-5, so it can never be a real Indian mobile number."),
    ("address", "text", "Fake street address plus city."),
    ("city", "text", "City within the region."),
    ("region", "text", "Operating region: Mumbai, Thane, Pune or Nashik."),
    ("state", "text", "Always Maharashtra."),
    ("pincode", "text", "Real 3-digit postal zone prefix for the city plus 3 random digits."),
    ("pos", "integer (INR)", "Principal outstanding."),
    ("tos", "integer (INR)", "Total outstanding = POS plus interest, charges and fees."),
    ("emi", "integer (INR)", "Monthly instalment. For cards: minimum amount due (5% of TOS)."),
    ("dpd", "integer (days)", "Days past due at month start."),
    ("bucket", "text", "Agency operational bucket: X 1-30, B1 31-60, B2 61-90, B3 91-120, NPA 121+ DPD. Not the RBI asset classification (term-loan NPA = 90+ DPD)."),
    ("emis_overdue", "integer", "Instalments overdue = ceil(DPD / 30), capped at 12."),
    ("overdue_amount", "integer (INR)", "EMI x EMIs overdue, capped at TOS."),
    ("allocation_month", "text (YYYY-MM)", "Month the account was allocated to the agency."),
    ("assigned_caller_id", "text", "Tele-caller who owns the account (agents.agent_id)."),
    ("assigned_fos_id", "text", "Field officer for the account's region (agents.agent_id)."),
]
AGENTS_DICT = [
    ("agent_id", "text", "TL = team lead, TC = tele-caller, FO = field officer."),
    ("agent_name", "text", "Fake full name. First names are unique so short names map to one agent."),
    ("short_name", "text", "Upper-case first name, as agents often appear in raw lender files."),
    ("role", "text", "TEAM_LEAD, TELECALLER or FOS."),
    ("desk_product", "text", "Product desk for tele-callers."),
    ("region", "text", "Region for field officers."),
    ("team_lead_id", "text", "Reporting team lead."),
    ("join_date", "date", "Date the agent joined."),
]


def write_dictionary(entries, path):
    pd.DataFrame(entries, columns=["column", "type", "description"]).to_csv(path, index=False, encoding="utf-8-sig")


# ---------------------------------------------------------------- summary
def summarise(agents, accounts):
    print(f"\nAgents: {len(agents)}  ->  {agents.role.value_counts().to_dict()}")
    print(f"Accounts: {len(accounts)}")

    print("\nAccounts by lender:")
    print(accounts.lender.value_counts().to_string())

    print("\nBucket mix by product (share of accounts):")
    mix = pd.crosstab(accounts["product"], accounts["bucket"], normalize="index")
    print(mix[P.BUCKETS].round(2).to_string())

    print("\nPOS by product (INR):")
    print(accounts.groupby("product")["pos"].describe(percentiles=[0.5])[["min", "50%", "max"]]
          .round(0).astype(int).to_string())

    print("\nRegion share:")
    print(accounts.region.value_counts(normalize=True).round(3).to_string())

    print("\nAccounts per tele-caller:")
    print(accounts.assigned_caller_id.value_counts().sort_index().to_string())

    cards = accounts.loc[accounts["product"] == "Card", "account_no"]
    checks = {
        "account_no unique": accounts.account_no.is_unique,
        "mobile unique": accounts.mobile.is_unique,
        "all mobiles start 1-5": accounts.mobile.str[0].isin([str(d) for d in P.MOBILE_FIRST_DIGITS]).all(),
        "all card numbers fail Luhn": (~cards.map(luhn_valid)).all(),
        "all card numbers 16 digits": (cards.str.len() == P.CARD_LENGTH).all(),
        "overdue <= TOS": (accounts.overdue_amount <= accounts.tos).all(),
        "POS <= TOS": (accounts.pos <= accounts.tos).all(),
    }
    print("\nSafety and consistency checks:")
    for name, ok in checks.items():
        print(f"  {'OK ' if ok else 'BAD'} {name}")
    return all(checks.values())


# ---------------------------------------------------------------- main
def main():
    check_params()
    rng = np.random.default_rng(P.SEED)
    fake = Faker(P.FAKER_LOCALE)
    fake.seed_instance(P.SEED)

    agents, agents_latent = build_agents(rng, fake)
    accounts, accounts_latent = build_accounts(rng, fake, agents)

    OUT_CLEAN.mkdir(parents=True, exist_ok=True)
    OUT_DICT.mkdir(parents=True, exist_ok=True)
    agents.to_csv(OUT_CLEAN / "agents.csv", index=False, encoding="utf-8-sig")
    agents_latent.to_csv(OUT_CLEAN / "agents_latent.csv", index=False, encoding="utf-8-sig")
    accounts.to_csv(OUT_CLEAN / "accounts_opening.csv", index=False, encoding="utf-8-sig")
    accounts_latent.to_csv(OUT_CLEAN / "accounts_latent.csv", index=False, encoding="utf-8-sig")
    write_dictionary(ACCOUNTS_DICT, OUT_DICT / "accounts_opening_dictionary.csv")
    write_dictionary(AGENTS_DICT, OUT_DICT / "agents_dictionary.csv")

    ok = summarise(agents, accounts)
    print(f"\nFiles written to {OUT_CLEAN} and {OUT_DICT}")
    print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")


if __name__ == "__main__":
    main()
