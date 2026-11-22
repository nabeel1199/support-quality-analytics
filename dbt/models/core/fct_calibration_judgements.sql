-- Every evaluator's judgement in the monthly calibration sessions (was `calibration_long`).
WITH u AS (
    UNPIVOT {{ ref('stg_calibration') }}
    ON greeting, verification, accuracy, policy_compliance, empathy, documentation
    INTO NAME criterion VALUE result
)
SELECT u.*, r.is_critical
FROM u JOIN {{ ref('rubric') }} r USING (criterion)
