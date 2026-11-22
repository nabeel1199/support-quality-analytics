-- One row per QA evaluation x criterion (was `qa_long`). Long format is easier to aggregate.
WITH u AS (
    UNPIVOT {{ ref('stg_qa_evaluations') }}
    ON greeting, verification, accuracy, policy_compliance, empathy, documentation
    INTO NAME criterion VALUE result
)
SELECT u.evaluation_id, u.ticket_id, u.agent_id, u.evaluator_id, u.evaluated_at,
       u.criterion, u.result, r.weight, r.is_critical
FROM u
JOIN {{ ref('rubric') }} r USING (criterion)
