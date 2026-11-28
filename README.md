# Collections Analytics: Pipeline, Metrics and Power BI Dashboard

An end-to-end analytics project for a debt-collections agency, built on **fully synthetic data**:
a seeded data generator, a cleaning and load pipeline with data-quality checks, a tested SQL
metrics layer, and an 8-page Power BI dashboard.

> **All data is synthetic.** Every lender, borrower, agent, account and figure is fictional.
> Parameters were chosen to reproduce industry-typical collections patterns; they are not
> calibrated to any real portfolio.

![Portfolio overview](docs/screenshots/01_portfolio_overview.jpg)

---

## The problem

A collections agency works accounts on behalf of several lenders. Every month each lender sends
an allocation file in its own layout, and those files are messy: card numbers cut short by Excel,
dates in several formats, blank buckets, duplicate phone numbers, and paid amounts that disagree
with the agency's own records. Before anyone can answer *"how are we doing?"*, the files have to
be cleaned, reconciled and loaded safely, and the metrics have to be defined so they can't mislead.

This project builds that whole chain and then uses it to answer operational questions:
where resolution falls, how accounts roll between buckets, which callers and field officers
perform, whether promises to pay are kept, and which accounts need attention next.

## What's in it

| | |
|---|---|
| **Book** | 5 fictional lenders (cards, home, education, business and personal loans), about 4,000 accounts a month, April to September 2026, 23,837 account-months |
| **Team** | 10 tele-callers, 15 field officers (FOS) across Mumbai, Thane, Pune and Nashik, 3 team leads |
| **Pipeline** | 30 lender files processed: 8,845 issues fixed automatically, 1,740 flagged for review, 201 payment reconciliation gaps found |
| **Metrics** | Resolution %, roll rates, cure rate, PTP kept %, contact rate, target achievement, field-visit uplift, early-warning flags, all as SQL views |
| **Dashboard** | 8 Power BI pages (screenshots below) |

## Architecture

```mermaid
flowchart LR
    A[generator/<br>seeded synthetic book] --> B[30 messy lender<br>Excel files]
    A --> C[agency working copy]
    B --> D[pipeline/<br>read - clean - checks]
    C --> D
    D -->|one guarded transaction:<br>backup, load, checks,<br>commit or rollback| E[(SQLite)]
    E --> F[metrics/<br>SQL views]
    F --> G[CSV exports]
    G --> H[Power BI<br>8-page dashboard]
    A -.answer key.-> T[tests/]
    F -.-> T
```

- **generator/**: builds the synthetic book with a fixed seed, so every run produces identical data.
  It also writes the messy lender files and keeps a hidden "answer key" used only by the tests.
- **pipeline/**: finds each lender's file, maps its layout, cleans it, runs the data-quality checks,
  and loads it in a single transaction (backup, load, checks, change log, then commit or roll back).
  It runs as a **dry run unless `--commit` is given**.
- **metrics/**: SQL views for every KPI. Definitions are in [`metrics/definitions.md`](metrics/definitions.md).
- **tests/**: grade the pipeline and the metrics against the generator's answer key and an independent
  pandas calculation.

## Quick start (Windows, PowerShell)

Requires Python 3 and the packages in `requirements.txt`.

```powershell
py -m pip install -r requirements.txt

# 1. Generate the synthetic data (about 30 seconds)
py -m generator.params               # validate parameters
py -m generator.generate_accounts    # agents + opening book
py -m generator.simulate_months      # April-September 2026
py -m generator.make_lender_files    # 30 messy lender Excel files

# 2. Build the database and load the agency working copy
py -m pipeline.setup_db

# 3. Run the pipeline - dry run first, then commit
py -m pipeline.run --month 2026-04
py -m pipeline.run --all --commit

# 4. Build the metric views and export them for Power BI
py -m metrics.build                  # -> output/metrics/v_*.csv

# 5. Test the pipeline and metrics against the generator's answer key
py -m pytest -q
```

`pipeline.run` options: `--month YYYY-MM` (repeatable) or `--all`, `--lender NAME` (repeatable),
`--commit` to write to the database, `--db PATH` to use another database file.

The dashboard file `dashboard/collections_portfolio.pbix` opens with its data already loaded.
To refresh it from your own run, point its data sources at your `output/metrics/` folder.

## Data-quality checks

Each lender's file breaks in its own way, so every check is reported per file in a run log.

| Check | What it catches | Severity | Found |
|---|---|---|---|
| Card number recovered | 16-digit card numbers cut to 15 digits by Excel | INFO (fixed) | 6,971 |
| Date format fixed | Dates as dd-mm-yyyy text, Excel serial numbers, or day numbers only | INFO (fixed) | 1,874 |
| Duplicate mobile | The same mobile number on more than one account | WARNING | 1,391 |
| Paid amount mismatch | Lender's paid amount disagrees with the agency's record (reconciliation gap) | WARNING | 201 |
| Blank bucket | Delinquency bucket missing | WARNING | 148 |

Rows read across all 30 files: **23,837**, matching the account-months in the metrics layer exactly.

## Dashboard

| Page | Question it answers |
|---|---|
| 1. Portfolio Overview | Where does resolution fall, and how do products compare within a bucket? |
| 2. Roll and Flow | Where do accounts move each month, and why do they leave the book? |
| 3. Collections | When and how does money come in, and how much of it is repeatable? |
| 4. Tele-callers | Which callers perform, and what separates the best from the rest? |
| 5. Field (FOS) | Do visits pay off, and is the field team deployed well? |
| 6. PTP Tracker | Are promises kept, and where do they break? |
| 7. Early Warning | Which accounts need attention next, and do the flags predict trouble? |
| 8. Data Quality | What did the pipeline catch in each lender's file? |

Buckets are the agency's operational stages: **X** (current-cycle due), **B1**, **B2**, **B3**
(increasingly overdue) and **NPA**.

| | |
|---|---|
| ![Roll and Flow](docs/screenshots/02_roll_and_flow.jpg) | ![Collections](docs/screenshots/03_collections.jpg) |
| ![Tele-callers](docs/screenshots/04_tele_callers.jpg) | ![Field FOS](docs/screenshots/05_field_fos.jpg) |
| ![PTP Tracker](docs/screenshots/06_ptp_tracker.jpg) | ![Early Warning](docs/screenshots/07_early_warning.jpg) |
| ![Data Quality](docs/screenshots/08_data_quality.jpg) | |

## Findings worth knowing

1. **Pooled rates can reverse the ranking.** Home loans resolve better than business loans overall
   (28.15% vs 26.08%), yet business loans do better in every single bucket. Home simply has a larger
   share of early-stage accounts. Every rate on the dashboard is therefore split by bucket.
2. **Two different roll views, both correct.** "Month-end status" (from this month's payments) and
   "where the account appears in next month's file" give different roll-forward rates for B3
   (75% vs 51.5%), because about a quarter of B3 accounts are withdrawn by the lender before they
   reach NPA. Page 2 shows both and labels them.
3. **The first early-warning backtest was wrong.** It made the riskiest accounts look safest, because
   NPA accounts cannot roll any further. The corrected test asks whether a flag predicts that an
   account is still unresolved next month, within each bucket.
4. **The most common flag is the weakest.** In September, 514 of the 598 flagged accounts carry only
   the "no field visit" flag, which adds just 2-3 points to next-month failure in B2 and B3.
   Repeated unanswered calls (RNR streak) add 6-10 points in every bucket. Accounts are ranked by a
   simple, explainable priority rule (2 x strong flags + 1 x no-visit), not a fitted model.
5. **Most field visits never meet the borrower.** Only 38% of visits reach the borrower; the rest find
   the door locked, meet a third party, or find the borrower has moved.
6. **Settlements are propping up collections.** Regular EMI collections fell from Rs 2.6 Cr in April to
   Rs 1.8 Cr in September; settlements make up 42.5% of the Rs 22.48 Cr collected.

## Known limitations

- **Synthetic data.** The patterns are industry-typical by design; they are not evidence about any
  real portfolio.
- **Every payment follows a promise.** The generator gives every payer a PTP first. Real books also
  have walk-in and auto-debit payments with no promise, which would lower the PTP-linked share.
- **Small samples.** Strong early-warning flags cover only 84 accounts in September, and per-officer
  visit uplift rests on a few hundred accounts each. Read those as indicative, not as rankings.
- **No October file.** Next-month outcomes (exits, next-month roll, the backtest) stop at August.
- **The early-warning rule is a heuristic.** It is chosen for being explainable and is backtested,
  but it is not a trained or validated model.

## Tech stack

Python (pandas, NumPy, Faker), SQLite, SQL views, pytest, Power BI (Power Query, DAX), Git.

---

*Built by Mohit Ramtekkar as a portfolio project. All data is synthetic.*
