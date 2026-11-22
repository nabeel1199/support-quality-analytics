-- Every QA evaluation is scored once, and the QA reports add back up to the same total.
-- (Tenure excludes agents with no known hire date, so it is checked against that subset.)
with expected as (select count(*) as n from {{ ref('stg_qa_evaluations') }}),
totals as (
    select 'fct_qa_evaluations' as source, count(*) as evaluations from {{ ref('fct_qa_evaluations') }}
    union all select 'headline_kpis', qa_evaluations from {{ ref('headline_kpis') }}
    union all select 'qa_monthly', sum(evaluations) from {{ ref('qa_monthly') }}
    union all select 'qa_vs_outcomes', sum(evaluated_tickets) from {{ ref('qa_vs_outcomes') }}
    union all select 'evaluator_scoring', sum(evaluations) from {{ ref('evaluator_scoring') }}
    union all select 'qa_by_tenure', sum(evaluations) + (select count(*) from {{ ref('fct_qa_evaluations') }}
                                                         where tenure_band = 'Unknown') from {{ ref('qa_by_tenure') }}
    union all select 'fct_qa_criterion_results / 6', count(*) / 6 from {{ ref('fct_qa_criterion_results') }}
)
select * from totals where evaluations <> (select n from expected)
