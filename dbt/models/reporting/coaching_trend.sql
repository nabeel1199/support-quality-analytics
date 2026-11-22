-- Quarterly trend (monthly samples per team are small and noisy).
SELECT date_trunc('quarter', q.month)::DATE AS quarter,
       {{ coaching_group('q.team') }}       AS grp,
       {{ pct('q.auto_fail') }}             AS auto_fail_pct,
       round(avg(q.qa_score), 1)            AS avg_qa_score
FROM {{ ref('fct_qa_evaluations') }} q
JOIN {{ ref('dim_agents') }} a ON a.agent_id = q.agent_id
WHERE a.hire_date < DATE '2025-10-01'
GROUP BY ALL
ORDER BY grp, quarter
