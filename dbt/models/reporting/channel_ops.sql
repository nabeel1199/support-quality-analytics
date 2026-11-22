SELECT channel,
       count(*)                                                         AS tickets,
       round(median(first_response_min), 1)                             AS median_first_response_min,
       round(quantile_cont(first_response_min, 0.9), 1)                 AS p90_first_response_min,
       {{ pct('sla_met') }}                                             AS sla_met_pct,
       {{ csat_pct() }}                                                 AS csat_pct
FROM {{ ref('fct_tickets') }}
GROUP BY channel
ORDER BY tickets DESC, channel
