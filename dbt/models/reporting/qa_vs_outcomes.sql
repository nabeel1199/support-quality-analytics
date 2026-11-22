-- Do QA findings show up in what customers experience? QA results joined to ticket outcomes.
SELECT CASE WHEN q.auto_fail THEN 'Critical error found' ELSE 'No critical error' END AS qa_result,
       count(*)                                                                     AS evaluated_tickets,
       {{ pct('t.reopened') }}                                                      AS reopen_pct,
       {{ pct('t.escalated') }}                                                     AS escalation_pct,
       count(t.csat)                                                                AS csat_responses,
       {{ csat_pct('t.csat') }}                                                     AS csat_pct
FROM {{ ref('fct_qa_evaluations') }} q
JOIN {{ ref('fct_tickets') }} t USING (ticket_id)
GROUP BY ALL
ORDER BY qa_result
