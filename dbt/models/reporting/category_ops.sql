SELECT category,
       count(*)                                                         AS tickets,
       round(avg(handle_time_min), 1)                                   AS avg_handle_min,
       {{ pct('escalated') }}                                           AS escalation_pct,
       {{ pct('reopened') }}                                            AS reopen_pct,
       {{ pct('sla_met') }}                                             AS sla_met_pct,
       {{ csat_pct() }}                                                 AS csat_pct
FROM {{ ref('fct_tickets') }}
GROUP BY category
ORDER BY tickets DESC, category
