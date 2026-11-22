-- Does the day a ticket arrives affect whether it meets SLA? (weekend staffing / Monday backlog)
SELECT isodow(created_at)                                               AS weekday_num,
       dayname(created_at)                                              AS weekday,
       priority,
       count(*)                                                         AS tickets,
       {{ pct('sla_met') }}                                             AS sla_met_pct
FROM {{ ref('fct_tickets') }}
GROUP BY ALL
ORDER BY priority, weekday_num
