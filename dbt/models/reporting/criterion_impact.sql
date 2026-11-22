-- Per criterion: how much does failing it change the customer outcome?
SELECT l.criterion,
       round(100.0 * avg((t.csat >= 4)::INT) FILTER (WHERE l.result = 'pass' AND t.csat IS NOT NULL), 1) AS csat_pct_when_passed,
       round(100.0 * avg((t.csat >= 4)::INT) FILTER (WHERE l.result = 'fail' AND t.csat IS NOT NULL), 1) AS csat_pct_when_failed,
       round(100.0 * avg(t.reopened::INT)    FILTER (WHERE l.result = 'pass'), 1)                       AS reopen_pct_when_passed,
       round(100.0 * avg(t.reopened::INT)    FILTER (WHERE l.result = 'fail'), 1)                       AS reopen_pct_when_failed,
       count(t.csat) FILTER (WHERE l.result = 'fail')                                                   AS csat_responses_when_failed
FROM {{ ref('fct_qa_criterion_results') }} l
JOIN {{ ref('fct_tickets') }} t USING (ticket_id)
GROUP BY l.criterion
ORDER BY csat_pct_when_passed - csat_pct_when_failed DESC, criterion
