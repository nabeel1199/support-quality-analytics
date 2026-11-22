SELECT month,
       count(*)                                     AS evaluations,
       round(avg(qa_score), 1)                      AS avg_qa_score,
       {{ pct('auto_fail') }}                       AS auto_fail_pct
FROM {{ ref('fct_qa_evaluations') }}
GROUP BY month
ORDER BY month
