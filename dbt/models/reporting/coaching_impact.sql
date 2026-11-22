-- Coaching started on 1 Apr 2026 for Team C only. Team C's change is compared with the change for
-- all other teams (difference-in-differences). Only agents hired before Oct 2025 are included, so
-- the new-hire waves do not distort the comparison.
WITH scoped AS (
    SELECT q.*,
           {{ coaching_group('q.team') }}                                             AS grp,
           CASE WHEN q.month < DATE '2026-04-01' THEN 'before' ELSE 'after' END      AS period,
           t.reopened
    FROM {{ ref('fct_qa_evaluations') }} q
    JOIN {{ ref('fct_tickets') }} t USING (ticket_id)
    JOIN {{ ref('dim_agents') }} a ON a.agent_id = q.agent_id
    WHERE a.hire_date < DATE '2025-10-01'
),
agg AS (
    SELECT grp,
           avg(qa_score)        FILTER (WHERE period = 'before') AS score_before,
           avg(qa_score)        FILTER (WHERE period = 'after')  AS score_after,
           avg(auto_fail::INT)  FILTER (WHERE period = 'before') AS autofail_before,
           avg(auto_fail::INT)  FILTER (WHERE period = 'after')  AS autofail_after,
           count(*)                                              AS evaluations
    FROM scoped
    GROUP BY grp
)
SELECT grp,
       evaluations,
       round(score_before, 1)                     AS qa_score_before,
       round(score_after, 1)                      AS qa_score_after,
       round(score_after - score_before, 1)       AS qa_score_change,
       round(100 * autofail_before, 1)            AS auto_fail_pct_before,
       round(100 * autofail_after, 1)             AS auto_fail_pct_after,
       round(100 * (autofail_after - autofail_before), 1) AS auto_fail_change_pts
FROM agg
ORDER BY grp DESC
