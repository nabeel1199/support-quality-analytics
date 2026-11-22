select evaluation_id, ticket_id, agent_id, evaluator_id, evaluated_at,
       greeting, verification, accuracy, policy_compliance, empathy, documentation
from {{ source('raw', 'qa_evaluations') }}
