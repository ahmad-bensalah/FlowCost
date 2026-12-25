{% macro bronze(path) -%}
  read_parquet('{{ var("bronze") }}/{{ path }}', union_by_name=true, hive_partitioning=true)
{%- endmacro %}

{% macro site_from_name(col) -%}
  regexp_extract({{ col }}, 'flowcost-((apt|stn)-[0-9]{2})', 1)
{%- endmacro %}
