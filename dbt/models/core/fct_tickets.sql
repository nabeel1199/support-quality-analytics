-- One row per ticket after cleaning (was the `tickets` table in sql/01_clean.sql).
WITH dedup AS (
    SELECT * FROM {{ ref('stg_tickets') }}
    QUALIFY row_number() OVER (PARTITION BY ticket_id ORDER BY created_at) = 1
),
base AS (
    SELECT t.ticket_id,
           t.created_at,
           date_trunc('month', t.created_at)::DATE                     AS month,
           coalesce(nullif(trim(t.channel), ''), 'unknown')             AS channel,
           t.category,
           t.priority,
           t.agent_id,
           coalesce(a.team, 'Unknown')                                  AS team,
           datediff('day', a.hire_date, t.created_at::DATE)             AS tenure_days,
           t.handle_time_min,
           t.escalated,
           t.reopened,
           CASE WHEN t.csat BETWEEN 1 AND 5 THEN t.csat END             AS csat,
           -- Bad timestamps give NULL durations, so they drop out of averages and SLA.
           CASE WHEN t.first_response_at >= t.created_at
                THEN datediff('second', t.created_at, t.first_response_at) / 60.0 END   AS first_response_min,
           CASE WHEN t.resolved_at >= t.created_at
                THEN datediff('second', t.created_at, t.resolved_at) / 3600.0 END       AS resolution_hours,
           CASE t.priority WHEN 'P1' THEN 4 WHEN 'P2' THEN 24 ELSE 72 END   AS sla_target_hours
    FROM dedup t
    LEFT JOIN {{ ref('stg_agents') }} a USING (agent_id)
)
SELECT *,
       CASE WHEN resolution_hours IS NOT NULL THEN resolution_hours <= sla_target_hours END AS sla_met,
       CASE WHEN tenure_days IS NULL THEN 'Unknown'
            WHEN tenure_days < 90  THEN '0-3 months'
            WHEN tenure_days < 180 THEN '3-6 months'
            ELSE '6+ months' END                                                       AS tenure_band
FROM base
