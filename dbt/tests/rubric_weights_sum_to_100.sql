select sum(weight) as total_weight from {{ ref('rubric') }} having sum(weight) <> 100
