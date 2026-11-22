-- The five data problems found in the raw tickets, how many rows each affects and how it is handled.
-- Reconciliation tests check these counts against the cleaned tables.
with raw_tickets as (select * from {{ ref('stg_tickets') }}),
     agents as (select * from {{ ref('stg_agents') }})

SELECT 1 AS ord, 'Duplicate rows (same ticket ID loaded twice)' AS check_name,
       count(*) - count(DISTINCT ticket_id) AS rows_affected,
       'Removed (one row kept per ticket)' AS action
FROM raw_tickets
UNION ALL
SELECT 2, 'Resolved before it was created (bad timestamp)',
       count(DISTINCT ticket_id) FILTER (WHERE resolved_at < created_at), 'Kept for volume, excluded from time metrics'
FROM raw_tickets
UNION ALL
SELECT 3, 'CSAT outside the 1–5 scale',
       count(DISTINCT ticket_id) FILTER (WHERE csat IS NOT NULL AND csat NOT BETWEEN 1 AND 5), 'Set to NULL (no valid survey)'
FROM raw_tickets
UNION ALL
SELECT 4, 'Agent ID not found in the agent list',
       count(DISTINCT ticket_id) FILTER (WHERE agent_id NOT IN (SELECT agent_id FROM agents)), 'Kept, team = Unknown'
FROM raw_tickets
UNION ALL
SELECT 5, 'Channel not recorded',
       count(DISTINCT ticket_id) FILTER (WHERE channel IS NULL OR trim(channel) = ''), 'Labelled "unknown"'
FROM raw_tickets
ORDER BY ord
