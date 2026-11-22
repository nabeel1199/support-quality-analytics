-- New agents vs experienced agents.
SELECT tenure_band,
       count(*)                                     AS evaluations,
       round(avg(qa_score), 1)                      AS avg_qa_score,
       {{ pct('auto_fail') }}                       AS auto_fail_pct
FROM {{ ref('fct_qa_evaluations') }}
WHERE tenure_band <> 'Unknown'
GROUP BY tenure_band
ORDER BY tenure_band
