-- views.sql - the metrics layer (SQLite).
-- Built on the agency tables (agency_*), the system of record. Lender files only feed v_dq_by_file.
-- Every view keeps the COUNTS behind its percentages: when you aggregate in Power BI,
-- recompute a rate from the summed counts - never average the percentage columns.
-- Rebuild with:  py -m metrics.build

DROP VIEW IF EXISTS v_calendar;
DROP VIEW IF EXISTS v_dim_agents;
DROP VIEW IF EXISTS v_portfolio_monthly;
DROP VIEW IF EXISTS v_roll_rates;
DROP VIEW IF EXISTS v_roll_matrix;
DROP VIEW IF EXISTS v_collection_daily;
DROP VIEW IF EXISTS v_caller_monthly;
DROP VIEW IF EXISTS v_ptp_summary;
DROP VIEW IF EXISTS v_fos_monthly;
DROP VIEW IF EXISTS v_ews_flags;
DROP VIEW IF EXISTS v_ews_backtest;
DROP VIEW IF EXISTS v_attribution_gap;
DROP VIEW IF EXISTS v_dq_by_file;

-- Working days = days on which the call centre made calls
CREATE VIEW v_calendar AS
SELECT report_month,
       COUNT(DISTINCT call_date) AS working_days,
       SUBSTR(DATE(report_month || '-01', '+1 month'), 1, 7) AS next_month
FROM agency_calls
GROUP BY report_month;

CREATE VIEW v_dim_agents AS
SELECT agent_id, agent_name, short_name, role, desk_product, region, team_lead_id, join_date
FROM agency_agents;

-- Resolution and collection efficiency, finest grain: month x lender x region x bucket
-- resolved = Norm, Stab, RB or Settle (after reversals); collection efficiency = collected / overdue at month start
CREATE VIEW v_portfolio_monthly AS
SELECT report_month, lender, product, region, bucket,
       COUNT(*)                                            AS accounts,
       SUM(pos)                                            AS pos,
       SUM(overdue_amount)                                 AS overdue_amount,
       SUM(resolved)                                       AS resolved_accounts,
       SUM(CASE WHEN resolved = 1 THEN pos ELSE 0 END)     AS resolved_pos,
       SUM(paid)                                           AS paying_accounts,
       SUM(total_paid)                                     AS collected,
       SUM(CASE WHEN pay_type = 'Settle' THEN total_paid ELSE 0 END) AS collected_settlement,
       ROUND(1.0 * SUM(resolved) / COUNT(*), 4)            AS resolution_pct,
       ROUND(1.0 * SUM(CASE WHEN resolved = 1 THEN pos ELSE 0 END) / SUM(pos), 4) AS resolution_pct_pos,
       ROUND(1.0 * SUM(total_paid) / NULLIF(SUM(overdue_amount), 0), 4)          AS collection_efficiency
FROM agency_accounts_monthly
GROUP BY report_month, lender, product, region, bucket;

-- Month-end outcome by bucket: roll forward, roll back, cure (normalised), stabilise, settle
CREATE VIEW v_roll_rates AS
SELECT report_month, product, bucket,
       COUNT(*)                                   AS accounts,
       SUM(month_end_status = 'rolled_forward')   AS rolled_forward,
       SUM(month_end_status = 'rolled_back')      AS rolled_back,
       SUM(month_end_status = 'normalised')       AS cured,
       SUM(month_end_status = 'stabilised')       AS stabilised,
       SUM(month_end_status = 'settled')          AS settled,
       SUM(month_end_status = 'stayed')           AS stayed,
       SUM(month_end_status = 'npa_unpaid')       AS npa_unpaid,
       ROUND(1.0 * SUM(month_end_status = 'rolled_forward') / COUNT(*), 4) AS roll_forward_rate,
       ROUND(1.0 * SUM(month_end_status = 'rolled_back') / COUNT(*), 4)    AS roll_back_rate,
       ROUND(1.0 * SUM(month_end_status = 'normalised') / COUNT(*), 4)     AS cure_rate
FROM agency_accounts_monthly
GROUP BY report_month, product, bucket;

-- Transition matrix: bucket this month -> bucket next month, or the reason the account left the book
CREATE VIEW v_roll_matrix AS
SELECT m.report_month, m.product, m.bucket AS from_bucket,
       COALESCE(n.bucket, m.withdrawn_after, 'missing') AS to_state,
       COUNT(*) AS accounts
FROM agency_accounts_monthly m
JOIN v_calendar c ON c.report_month = m.report_month
LEFT JOIN agency_accounts_monthly n
       ON n.account_id = m.account_id AND n.report_month = c.next_month
WHERE m.report_month < (SELECT MAX(report_month) FROM agency_accounts_monthly)
GROUP BY m.report_month, m.product, m.bucket, COALESCE(n.bucket, m.withdrawn_after, 'missing');

-- Day-of-month collection curve (non-reversed payments)
CREATE VIEW v_collection_daily AS
SELECT pay_date, report_month,
       CAST(STRFTIME('%d', pay_date) AS INTEGER) AS day_of_month,
       lender, product,
       COUNT(*)    AS payments,
       SUM(amount) AS amount
FROM agency_payments
WHERE is_reversed = 0
GROUP BY pay_date, report_month, lender, product;

-- Tele-caller scorecard. Collection is credited to the CREDITED caller (how incentives are paid);
-- achievement = regular collection (excluding settlements) / target.
CREATE VIEW v_caller_monthly AS
WITH book AS (
    SELECT report_month, assigned_caller_id AS agent_id,
           COUNT(*) AS accounts, SUM(resolved) AS resolved_accounts, SUM(total_paid) AS collected_on_own_book
    FROM agency_accounts_monthly GROUP BY 1, 2),
calls AS (
    SELECT report_month, caller_id AS agent_id,
           COUNT(*) AS attempts,
           SUM(r_code IN ('PTP', 'CB', 'RTP', 'PAID')) AS contacts,
           COUNT(DISTINCT account_id) AS accounts_called,
           COUNT(DISTINCT CASE WHEN r_code IN ('PTP', 'CB', 'RTP', 'PAID') THEN account_id END) AS accounts_contacted
    FROM agency_calls GROUP BY 1, 2),
ptp AS (
    SELECT report_month, agent_id,
           COUNT(*) AS ptps_due,
           SUM(status = 'kept') AS ptps_kept,
           SUM(status = 'partly_kept') AS ptps_partly_kept,
           SUM(status = 'broken') AS ptps_broken,
           SUM(promised_amount) AS promised_amount,
           SUM(CASE WHEN status = 'kept' THEN promised_amount ELSE 0 END) AS kept_amount
    FROM agency_ptp_tracker GROUP BY 1, 2),
coll AS (
    SELECT report_month, credited_caller_id AS agent_id,
           SUM(amount) AS collected_credited,
           SUM(CASE WHEN txn_pay_type <> 'Settle' THEN amount ELSE 0 END) AS collected_regular
    FROM agency_payments WHERE is_reversed = 0 GROUP BY 1, 2),
tgt AS (
    SELECT report_month, agent_id, target_value AS target
    FROM agency_agent_targets WHERE target_type = 'collection_inr')
SELECT b.report_month, b.agent_id, a.agent_name, a.desk_product, a.team_lead_id,
       cal.working_days,
       b.accounts, b.resolved_accounts,
       ROUND(1.0 * b.resolved_accounts / b.accounts, 4)                AS resolution_pct,
       c.attempts, c.contacts, c.accounts_called, c.accounts_contacted,
       ROUND(1.0 * c.contacts / c.attempts, 4)                         AS contact_rate_attempt,
       ROUND(1.0 * c.accounts_contacted / c.accounts_called, 4)        AS contact_rate_account,
       ROUND(1.0 * c.attempts / cal.working_days, 1)                   AS attempts_per_day,
       ROUND(1.0 * c.contacts / cal.working_days, 1)                   AS contacts_per_day,
       COALESCE(p.ptps_due, 0) AS ptps_due, COALESCE(p.ptps_kept, 0) AS ptps_kept,
       COALESCE(p.ptps_partly_kept, 0) AS ptps_partly_kept, COALESCE(p.ptps_broken, 0) AS ptps_broken,
       ROUND(1.0 * p.ptps_kept / NULLIF(p.ptps_due, 0), 4)             AS ptp_kept_rate,
       ROUND(1.0 * p.kept_amount / NULLIF(p.promised_amount, 0), 4)    AS ptp_kept_rate_amount,
       COALESCE(k.collected_credited, 0) AS collected_credited,
       COALESCE(k.collected_regular, 0)  AS collected_regular,
       b.collected_on_own_book,
       t.target,
       ROUND(1.0 * COALESCE(k.collected_regular, 0) / NULLIF(t.target, 0), 4) AS achievement
FROM book b
JOIN agency_agents a ON a.agent_id = b.agent_id
JOIN v_calendar cal ON cal.report_month = b.report_month
LEFT JOIN calls c ON c.report_month = b.report_month AND c.agent_id = b.agent_id
LEFT JOIN ptp p   ON p.report_month = b.report_month AND p.agent_id = b.agent_id
LEFT JOIN coll k  ON k.report_month = b.report_month AND k.agent_id = b.agent_id
LEFT JOIN tgt t   ON t.report_month = b.report_month AND t.agent_id = b.agent_id;

-- Promise-to-pay outcomes by caller, bucket and product (PTP tracker page)
-- Kept rate = kept / due; partly kept is reported separately, never counted as kept.
CREATE VIEW v_ptp_summary AS
SELECT p.report_month, p.agent_id, m.bucket, m.product,
       COUNT(*)                                        AS ptps_due,
       SUM(p.status = 'kept')                          AS ptps_kept,
       SUM(p.status = 'partly_kept')                   AS ptps_partly_kept,
       SUM(p.status = 'broken')                        AS ptps_broken,
       SUM(p.repromised)                               AS ptps_repromised,
       SUM(p.promised_amount)                          AS promised_amount,
       SUM(CASE WHEN p.status = 'kept' THEN p.promised_amount ELSE 0 END) AS kept_amount,
       SUM(CASE WHEN p.status IN ('kept', 'partly_kept') THEN COALESCE(p.actual_amount, 0) ELSE 0 END) AS collected_against_ptp,
       ROUND(1.0 * SUM(p.status = 'kept') / COUNT(*), 4) AS ptp_kept_rate
FROM agency_ptp_tracker p
JOIN agency_accounts_monthly m ON m.report_month = p.report_month AND m.account_id = p.account_id
GROUP BY p.report_month, p.agent_id, m.bucket, m.product;

-- Field officer scorecard
CREATE VIEW v_fos_monthly AS
WITH vis AS (
    SELECT report_month, fos_id AS agent_id,
           COUNT(*) AS visits, COUNT(DISTINCT account_id) AS accounts_visited,
           SUM(outcome = 'met_ptp') AS met_ptp, SUM(outcome = 'met_refused') AS met_refused,
           SUM(outcome = 'not_met_locked') AS not_met_locked, SUM(outcome = 'shifted') AS shifted,
           SUM(outcome = 'third_party_met') AS third_party_met
    FROM agency_field_visits GROUP BY 1, 2),
book AS (
    SELECT report_month, assigned_fos_id AS agent_id,
           COUNT(*) AS accounts,
           SUM(bucket IN ('B2', 'B3', 'NPA')) AS b2plus_accounts,
           SUM(bucket IN ('B2', 'B3', 'NPA') AND visit_count > 0) AS b2plus_visited,
           SUM(bucket IN ('B2', 'B3', 'NPA') AND visit_count > 0 AND resolved = 1) AS b2plus_visited_resolved,
           SUM(bucket IN ('B2', 'B3', 'NPA') AND visit_count = 0) AS b2plus_unvisited,
           SUM(bucket IN ('B2', 'B3', 'NPA') AND visit_count = 0 AND resolved = 1) AS b2plus_unvisited_resolved
    FROM agency_accounts_monthly GROUP BY 1, 2),
tgt AS (
    SELECT report_month, agent_id, target_value AS visit_target
    FROM agency_agent_targets WHERE target_type = 'visits')
SELECT b.report_month, b.agent_id, a.agent_name, a.region, a.team_lead_id, cal.working_days,
       b.accounts, COALESCE(v.visits, 0) AS visits, COALESCE(v.accounts_visited, 0) AS accounts_visited,
       ROUND(1.0 * COALESCE(v.visits, 0) / cal.working_days, 1) AS visits_per_day,
       t.visit_target,
       ROUND(1.0 * COALESCE(v.visits, 0) / NULLIF(t.visit_target, 0), 4) AS visit_achievement,
       v.met_ptp, v.met_refused, v.not_met_locked, v.shifted, v.third_party_met,
       b.b2plus_accounts, b.b2plus_visited, b.b2plus_visited_resolved,
       b.b2plus_unvisited, b.b2plus_unvisited_resolved,
       ROUND(1.0 * b.b2plus_visited_resolved / NULLIF(b.b2plus_visited, 0), 4)     AS b2plus_visited_resolution,
       ROUND(1.0 * b.b2plus_unvisited_resolved / NULLIF(b.b2plus_unvisited, 0), 4) AS b2plus_unvisited_resolution
FROM book b
JOIN agency_agents a ON a.agent_id = b.agent_id
JOIN v_calendar cal ON cal.report_month = b.report_month
LEFT JOIN vis v ON v.report_month = b.report_month AND v.agent_id = b.agent_id
LEFT JOIN tgt t ON t.report_month = b.report_month AND t.agent_id = b.agent_id;

-- Early-warning flags, accounts in X-B3, from what the agency can observe this month:
--   flag_broken_ptp  2+ broken promises        flag_rnr_streak  5+ consecutive RNR calls
--   flag_no_visit    B2/B3 with no field visit
-- unresolved_next = the account did NOT resolve next month - the backtest target.
-- (Roll-forward next month is NOT used as the target: a flagged B3 account that rolls to NPA
--  cannot roll forward again, so it would wrongly look safer.)
CREATE VIEW v_ews_flags AS
WITH ordered AS (
    SELECT report_month, account_id, (r_code = 'RNR') AS is_rnr,
           ROW_NUMBER() OVER (PARTITION BY report_month, account_id
                              ORDER BY call_date, call_time, call_id) AS rn_all,
           ROW_NUMBER() OVER (PARTITION BY report_month, account_id, (r_code = 'RNR')
                              ORDER BY call_date, call_time, call_id) AS rn_grp
    FROM agency_calls),
runs AS (                                   -- gaps-and-islands: each unbroken run of RNR calls
    SELECT report_month, account_id, rn_all - rn_grp AS island, COUNT(*) AS run_length
    FROM ordered WHERE is_rnr = 1
    GROUP BY report_month, account_id, rn_all - rn_grp),
streaks AS (
    SELECT report_month, account_id, MAX(run_length) AS max_rnr_streak
    FROM runs GROUP BY report_month, account_id),
broken AS (
    SELECT report_month, account_id, COUNT(*) AS broken_ptps
    FROM agency_ptp_tracker WHERE status = 'broken' GROUP BY report_month, account_id),
flags AS (
    SELECT m.report_month, m.account_id, m.lender, m.product, m.region, m.bucket,
           m.assigned_caller_id, m.assigned_fos_id, m.pos, m.overdue_amount,
           COALESCE(b.broken_ptps, 0)    AS broken_ptps,
           COALESCE(s.max_rnr_streak, 0) AS max_rnr_streak,
           m.visit_count,
           (COALESCE(b.broken_ptps, 0) >= 2)                 AS flag_broken_ptp,
           (COALESCE(s.max_rnr_streak, 0) >= 5)              AS flag_rnr_streak,
           (m.bucket IN ('B2', 'B3') AND m.visit_count = 0)  AS flag_no_visit,
           m.month_end_status, c.next_month
    FROM agency_accounts_monthly m
    JOIN v_calendar c ON c.report_month = m.report_month
    LEFT JOIN broken b  ON b.report_month = m.report_month AND b.account_id = m.account_id
    LEFT JOIN streaks s ON s.report_month = m.report_month AND s.account_id = m.account_id
    WHERE m.bucket IN ('X', 'B1', 'B2', 'B3'))
SELECT f.report_month, f.account_id, f.lender, f.product, f.region, f.bucket,
       f.assigned_caller_id, f.assigned_fos_id, f.pos, f.overdue_amount,
       f.broken_ptps, f.max_rnr_streak, f.visit_count,
       f.flag_broken_ptp, f.flag_rnr_streak, f.flag_no_visit,
       f.flag_broken_ptp + f.flag_rnr_streak + f.flag_no_visit AS flag_count,
       (f.flag_broken_ptp + f.flag_rnr_streak + f.flag_no_visit > 0) AS any_flag,
       f.month_end_status,
       (n.account_id IS NOT NULL)                AS in_book_next_month,
       n.bucket                                  AS next_month_bucket,
       n.month_end_status                        AS next_month_status,
       (n.resolved = 0)                          AS unresolved_next
FROM flags f
LEFT JOIN agency_accounts_monthly n ON n.account_id = f.account_id AND n.report_month = f.next_month;

-- Backtest: does each flag predict that the account will NOT resolve NEXT month? (no same-month leakage)
-- Compared WITHIN bucket (B3 accounts resolve less than X accounts whatever their flags).
-- Population: X-B3 accounts still in the book next month; flag_no_visit only applies to B2-B3.
CREATE VIEW v_ews_backtest AS
WITH base AS (SELECT * FROM v_ews_flags WHERE in_book_next_month = 1),
long AS (
    SELECT report_month, bucket, 'broken_ptp_2plus' AS flag, flag_broken_ptp AS flagged, unresolved_next AS bad FROM base
    UNION ALL
    SELECT report_month, bucket, 'rnr_streak_5plus', flag_rnr_streak, unresolved_next FROM base
    UNION ALL
    SELECT report_month, bucket, 'no_visit_b2_b3', flag_no_visit, unresolved_next FROM base WHERE bucket IN ('B2', 'B3')
    UNION ALL
    SELECT report_month, bucket, 'any_flag', any_flag, unresolved_next FROM base)
SELECT report_month, bucket, flag,
       SUM(flagged = 1)                       AS flagged_accounts,
       SUM(flagged = 1 AND bad = 1)           AS flagged_unresolved_next,
       SUM(flagged = 0)                       AS unflagged_accounts,
       SUM(flagged = 0 AND bad = 1)           AS unflagged_unresolved_next,
       ROUND(1.0 * SUM(flagged = 1 AND bad = 1) / NULLIF(SUM(flagged = 1), 0), 4) AS flagged_unresolved_rate,
       ROUND(1.0 * SUM(flagged = 0 AND bad = 1) / NULLIF(SUM(flagged = 0), 0), 4) AS unflagged_unresolved_rate
FROM long
GROUP BY report_month, bucket, flag;

-- Credited caller vs assigned caller: how much collection moves between agents
CREATE VIEW v_attribution_gap AS
SELECT report_month, product,
       COUNT(*)                                                         AS payments,
       SUM(credited_caller_id <> assigned_caller_id)                    AS payments_credited_elsewhere,
       SUM(amount)                                                      AS amount,
       SUM(CASE WHEN credited_caller_id <> assigned_caller_id THEN amount ELSE 0 END) AS amount_credited_elsewhere
FROM agency_payments
WHERE is_reversed = 0
GROUP BY report_month, product;

-- Data quality of the lender files: latest committed load of each lender-month
CREATE VIEW v_dq_by_file AS
WITH latest AS (
    SELECT lender, report_month, MAX(run_id) AS run_id
    FROM etl_run_log WHERE status = 'COMMITTED' GROUP BY lender, report_month)
SELECT r.report_month, r.lender, r.source_file, r.run_id, r.rows_read,
       i.severity, i.check_name, COUNT(i.check_name) AS issues
FROM latest l
JOIN etl_run_log r ON r.run_id = l.run_id
LEFT JOIN dq_issues i ON i.run_id = r.run_id
GROUP BY r.report_month, r.lender, r.source_file, r.run_id, r.rows_read, i.severity, i.check_name;
