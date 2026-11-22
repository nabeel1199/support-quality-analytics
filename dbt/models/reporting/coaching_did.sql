SELECT round(max(qa_score_change)     FILTER (WHERE grp = 'Team C (coached)')
           - max(qa_score_change)     FILTER (WHERE grp = 'Other teams'), 1) AS qa_score_effect_pts,
       round(max(auto_fail_change_pts) FILTER (WHERE grp = 'Team C (coached)')
           - max(auto_fail_change_pts) FILTER (WHERE grp = 'Other teams'), 1) AS auto_fail_effect_pts
FROM {{ ref('coaching_impact') }}
