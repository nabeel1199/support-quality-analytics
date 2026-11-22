-- Every raw ticket row is accounted for: cleaned tickets + duplicate rows removed = raw rows.
with raw as (select count(*) as n from {{ ref('stg_tickets') }}),
     clean as (select count(*) as n from {{ ref('fct_tickets') }}),
     dupes as (select rows_affected as n from {{ ref('data_quality') }} where ord = 1)
select raw.n as raw_rows, clean.n as clean_rows, dupes.n as duplicates_removed
from raw, clean, dupes
where clean.n + dupes.n <> raw.n
