-- One row per QA evaluation (was `qa_scored`). Score = % of rubric points passed.
-- A failed critical criterion (verification, accuracy, policy compliance) is an auto-fail.
SELECT l.evaluation_id,
       l.ticket_id,
       l.agent_id,
       l.evaluator_id,
       t.team,
       t.tenure_band,
       t.month,
       100.0 * sum(l.weight) FILTER (WHERE l.result = 'pass') / sum(l.weight)    AS qa_score,
       bool_or(l.result = 'fail' AND l.is_critical)                              AS auto_fail,
       count(*) FILTER (WHERE l.result = 'fail')                                  AS criteria_failed
FROM {{ ref('fct_qa_criterion_results') }} l
JOIN {{ ref('fct_tickets') }} t USING (ticket_id)
GROUP BY ALL
