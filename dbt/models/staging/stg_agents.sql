select agent_id, team, hire_date
from {{ source('raw', 'agents') }}
