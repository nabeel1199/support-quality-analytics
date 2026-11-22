-- Majority view per calibration ticket x criterion: 4+ of 6 evaluators. A 3-3 split is unclear (NULL).
SELECT session_month, ticket_id, criterion,
       count(*) FILTER (WHERE result = 'fail') AS fail_votes,
       CASE WHEN count(*) FILTER (WHERE result = 'fail') >= 4 THEN 'fail'
            WHEN count(*) FILTER (WHERE result = 'fail') <= 2 THEN 'pass'
       END AS consensus
FROM {{ ref('fct_calibration_judgements') }}
GROUP BY ALL
