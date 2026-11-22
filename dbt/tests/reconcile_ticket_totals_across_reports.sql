-- The same ticket total in every report: headline, by month, by channel, by category, by weekday.
with totals as (
    select 'fct_tickets' as source, count(*) as tickets from {{ ref('fct_tickets') }}
    union all select 'headline_kpis', tickets from {{ ref('headline_kpis') }}
    union all select 'monthly_ops', sum(tickets) from {{ ref('monthly_ops') }}
    union all select 'channel_ops', sum(tickets) from {{ ref('channel_ops') }}
    union all select 'category_ops', sum(tickets) from {{ ref('category_ops') }}
    union all select 'sla_by_weekday', sum(tickets) from {{ ref('sla_by_weekday') }}
)
select * from totals
where tickets <> (select count(*) from {{ ref('fct_tickets') }})
