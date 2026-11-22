-- The difference-in-differences effect must equal coached change minus other teams' change.
with i as (select * from {{ ref('coaching_impact') }}),
expected as (
    select round(max(auto_fail_change_pts) filter (where grp = 'Team C (coached)')
               - max(auto_fail_change_pts) filter (where grp = 'Other teams'), 1) as auto_fail_effect_pts
    from i
)
select d.auto_fail_effect_pts, e.auto_fail_effect_pts as expected
from {{ ref('coaching_did') }} d, expected e
where d.auto_fail_effect_pts is distinct from e.auto_fail_effect_pts
