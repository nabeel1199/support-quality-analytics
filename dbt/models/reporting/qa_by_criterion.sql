-- Error Pareto: which rubric criteria fail most often?
SELECT criterion,
       is_critical,
       weight,
       count(*) FILTER (WHERE result = 'fail')                                    AS fails,
       {{ pct("result = 'fail'") }}                                               AS fail_rate_pct,
       round(100.0 * count(*) FILTER (WHERE result = 'fail')
             / sum(count(*) FILTER (WHERE result = 'fail')) OVER (), 1)           AS share_of_all_fails_pct
FROM {{ ref('fct_qa_criterion_results') }}
GROUP BY ALL
ORDER BY fails DESC, criterion
