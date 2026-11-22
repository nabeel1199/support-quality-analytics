-- Raw ticket loads, unchanged: duplicates and bad values are handled in fct_tickets
-- and counted in data_quality, so nothing is lost silently.
select ticket_id, created_at, first_response_at, resolved_at, channel, category, priority,
       agent_id, handle_time_min, escalated, reopened, csat
from {{ source('raw', 'tickets') }}
