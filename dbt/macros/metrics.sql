{#- Shared metric definitions, so every report computes them the same way. -#}

{% macro pct(condition) -%}
    round(100.0 * avg(({{ condition }})::INT), 1)
{%- endmacro %}

{#- CSAT % = share of valid survey answers that are 4 or 5 ("% satisfied"). -#}
{% macro csat_pct(csat='csat') -%}
    round(100.0 * avg(({{ csat }} >= 4)::INT) FILTER (WHERE {{ csat }} IS NOT NULL), 1)
{%- endmacro %}

{#- Coached group label used by the coaching reports. -#}
{% macro coaching_group(team='team') -%}
    CASE WHEN {{ team }} = 'Team C' THEN 'Team C (coached)' ELSE 'Other teams' END
{%- endmacro %}
