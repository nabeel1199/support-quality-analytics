-- Agent scorecard for the last quarter (Jul–Sep 2026).
-- Agents with fewer than 12 evaluations are not ranked: too few to be fair.
WITH ops AS (
    SELECT agent_id, team, max(tenure_band) AS tenure_band,
           count(*)                                                          AS tickets,
           round(avg(handle_time_min), 1)                                    AS avg_handle_min,
           {{ pct('sla_met') }}                                              AS sla_met_pct,
           {{ pct('reopened') }}                                             AS reopen_pct,
           {{ csat_pct() }}                                                  AS csat_pct,
           count(csat)                                                       AS csat_responses
    FROM {{ ref('fct_tickets') }}
    WHERE month >= DATE '2026-07-01' AND team <> 'Unknown'
    GROUP BY agent_id, team
),
qa AS (
    SELECT agent_id,
           count(*)                               AS evaluations,
           round(avg(qa_score), 1)                AS avg_qa_score,
           {{ pct('auto_fail') }}                 AS auto_fail_pct
    FROM {{ ref('fct_qa_evaluations') }}
    WHERE month >= DATE '2026-07-01'
    GROUP BY agent_id
)
SELECT o.*, q.evaluations, q.avg_qa_score, q.auto_fail_pct,
       CASE WHEN q.evaluations >= 12
            THEN rank() OVER (PARTITION BY q.evaluations >= 12 ORDER BY q.avg_qa_score DESC) END AS qa_rank,
       CASE WHEN q.evaluations >= 12
             AND q.avg_qa_score < (SELECT quantile_cont(avg_qa_score, 0.1) FROM qa WHERE evaluations >= 12)
            THEN 'Coaching priority' END                                                     AS flag
FROM ops o
LEFT JOIN qa q USING (agent_id)
ORDER BY qa_rank NULLS LAST, agent_id
