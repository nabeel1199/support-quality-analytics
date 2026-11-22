SELECT month,
       count(*)                                                         AS tickets,
       {{ pct('sla_met') }}                                             AS sla_met_pct,
       round(median(resolution_hours), 1)                               AS median_resolution_hours,
       round(avg(handle_time_min), 1)                                   AS avg_handle_min,
       {{ pct('escalated') }}                                           AS escalation_pct,
       {{ pct('reopened') }}                                            AS reopen_pct,
       {{ csat_pct() }}                                                 AS csat_pct,
       count(csat)                                                      AS csat_responses
FROM {{ ref('fct_tickets') }}
GROUP BY month
ORDER BY month
