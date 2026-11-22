-- One row: the headline figures for the whole year.
SELECT count(*)                                                         AS tickets,
       count(DISTINCT agent_id) FILTER (WHERE team <> 'Unknown')       AS agents,
       {{ pct('sla_met') }}                                             AS sla_met_pct,
       round(median(resolution_hours), 1)                               AS median_resolution_hours,
       round(avg(handle_time_min), 1)                                   AS avg_handle_min,
       {{ pct('escalated') }}                                           AS escalation_pct,
       {{ pct('reopened') }}                                            AS reopen_pct,
       round(100.0 * count(csat) / count(*), 1)                         AS survey_response_pct,
       {{ csat_pct() }}                                                 AS csat_pct,
       (SELECT round(avg(qa_score), 1) FROM {{ ref('fct_qa_evaluations') }})               AS avg_qa_score,
       (SELECT {{ pct('auto_fail') }} FROM {{ ref('fct_qa_evaluations') }})                AS auto_fail_pct,
       (SELECT count(*) FROM {{ ref('fct_qa_evaluations') }})                              AS qa_evaluations
FROM {{ ref('fct_tickets') }}
