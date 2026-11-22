-- Each evaluator's agreement with the majority, and the direction of disagreement.
SELECT c.evaluator_id,
       CASE WHEN c.is_critical THEN 'Critical criteria' ELSE 'Soft-skill criteria' END AS criteria_type,
       count(*)                                                                         AS judgements,
       {{ pct('c.result = k.consensus') }}                                              AS agreement_pct,
       count(*) FILTER (WHERE c.result = 'fail' AND k.consensus = 'pass')               AS stricter_than_consensus,
       count(*) FILTER (WHERE c.result = 'pass' AND k.consensus = 'fail')               AS more_lenient_than_consensus
FROM {{ ref('fct_calibration_judgements') }} c
JOIN {{ ref('fct_calibration_consensus') }} k USING (session_month, ticket_id, criterion)
WHERE k.consensus IS NOT NULL
GROUP BY ALL
ORDER BY criteria_type, evaluator_id
