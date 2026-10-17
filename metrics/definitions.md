# Metric definitions

All metrics are SQL views in `metrics/views.sql`, built on the agency tables (`agency_*`),
which are the system of record. The lender files only feed the data-quality view.
Build and export: `py -m metrics.build` -> `output/metrics/v_*.csv`.

**Aggregating rule:** every view keeps the counts behind its rates. When slicing in Power BI,
recompute a rate from the summed counts (e.g. `SUM(resolved_accounts) / SUM(accounts)`);
never average a percentage column.

## Buckets

Agency operational buckets, derived from days past due (DPD): X 1-30, B1 31-60, B2 61-90,
B3 91-120, NPA 121+. This is **not** the RBI asset classification (term-loan NPA = 90+ DPD);
one lender reports the RBI-style label and the pipeline derives the agency bucket from DPD.

## Portfolio (`v_portfolio_monthly`, `v_roll_rates`, `v_roll_matrix`, `v_collection_daily`)

| Metric | Definition | Why this way |
|---|---|---|
| Resolution % | Accounts that paid **Norm, Stab, RB or Settle** (after reversals) / allocated accounts. By count and by POS. | "Resolved" = the account did not roll forward. A bounced payment does not count. |
| Collection efficiency | Collected (non-reversed) / overdue amount at month start | Measures money, not accounts. Can exceed 100% in NPA because settlements are paid on total outstanding; `collected_settlement` lets you exclude them. |
| Roll-forward rate | Accounts whose month-end status is `rolled_forward` / accounts in the bucket at month start | |
| Roll-back rate | Accounts rolled back one bucket (RB payment) / accounts in the bucket | |
| Cure rate | Accounts normalised (all overdue cleared) / accounts in the bucket | Cured accounts are returned to the lender. |
| Transition matrix | Bucket this month -> bucket next month, or the exit reason: `cured`, `settled`, `recalled`, `allocation_ended` | Shows where every account went; nothing is "missing". |
| Day-of-month curve | Non-reversed payments by pay date | Salary-week peak and card due-date peak. |

## Agents and promises (`v_caller_monthly`, `v_ptp_summary`, `v_fos_monthly`, `v_attribution_gap`)

| Metric | Definition | Why this way |
|---|---|---|
| Working days | Days on which the call centre made calls | Taken from the data, not a hard-coded calendar. |
| Contact rate (attempt) | Right-party contacts (PTP, CB, RTP, PAID) / call attempts | Dialler efficiency. |
| Contact rate (account) | Accounts contacted at least once / accounts called | Reach of the book. |
| PTP kept rate | Kept / promises due in the month, by count and by amount. By caller in `v_caller_monthly`, by caller x bucket x product in `v_ptp_summary` | **Partly kept is not kept** - counting it would inflate the rate from ~58% to ~74%. |
| Collection credited | Non-reversed payments credited to the caller | Collection follows the **credited** caller, as incentives do. `v_attribution_gap` shows how much is credited to someone other than the assigned caller. |
| Achievement | Regular collection (excluding settlements) / monthly target | Targets are set on regular collection; one settlement should not decide an agent's month. |
| FOS productivity | Visits per working day; outcome mix; resolution of visited vs unvisited B2+ accounts | |

## Early warning (`v_ews_flags`, `v_ews_backtest`)

Flags are computed for accounts in X-B3 from what the agency can see during the month:

| Flag | Rule |
|---|---|
| `flag_broken_ptp` | 2 or more broken promises in the month |
| `flag_rnr_streak` | 5 or more consecutive "ringing, no response" calls (SQL gaps-and-islands) |
| `flag_no_visit` | Account in B2 or B3 with no field visit |

**Backtest target: the account fails to resolve NEXT month.**

- *Next* month, so there is no same-month leakage. A broken promise and non-payment in the
  same month are two views of the same event.
- *Fails to resolve*, not *rolls forward*. A flagged B3 account that rolls into NPA cannot
  roll forward again, so a roll-forward target makes the riskiest accounts look safest.
- Compared *within bucket*. B3 accounts resolve less than X accounts whatever their flags,
  and mixing buckets hides the effect.

Flagged-account samples are small (roughly 25-70 per bucket for the PTP and RNR flags), so read
the lift as directional.
