select agent_id, team, hire_date from {{ ref('stg_agents') }}
