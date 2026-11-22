select session_month, ticket_id, evaluator_id,
       greeting, verification, accuracy, policy_compliance, empathy, documentation
from {{ source('raw', 'calibration') }}
