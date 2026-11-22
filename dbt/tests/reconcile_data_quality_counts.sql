-- The problems data_quality reports must match what is left in the cleaned table.
with dq as (select ord, rows_affected from {{ ref('data_quality') }}),
checks as (
    select 4 as ord, count(*) as observed from {{ ref('fct_tickets') }} where team = 'Unknown'
    union all
    select 5, count(*) from {{ ref('fct_tickets') }} where channel = 'unknown'
)
select checks.ord, dq.rows_affected, checks.observed
from checks join dq using (ord)
where dq.rows_affected <> checks.observed
