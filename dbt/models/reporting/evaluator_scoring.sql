-- Does the calibration bias show up in live QA? Each evaluator's average vs the overall average.
SELECT evaluator_id,
       count(*)                                                                                   AS evaluations,
       round(avg(qa_score), 1)                                                                    AS avg_qa_score,
       round(avg(qa_score) - (SELECT avg(qa_score) FROM {{ ref('fct_qa_evaluations') }}), 1)      AS diff_vs_overall
FROM {{ ref('fct_qa_evaluations') }}
GROUP BY evaluator_id
ORDER BY evaluator_id
