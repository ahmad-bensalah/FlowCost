{{ config(severity = 'warn') }}
-- Last month of data: every required tag should cover at least min_tag_coverage of the cost.
select * from {{ ref('rpt_tag_coverage') }}
where month = (select max(month) from {{ ref('rpt_tag_coverage') }})
  and coverage < {{ var('min_tag_coverage') }}
