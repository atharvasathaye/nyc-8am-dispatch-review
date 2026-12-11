{% macro raw_dir() -%}{{ env_var('DR_RAW_DIR', '../data/raw') }}{%- endmacro %}
{% macro reference_dir() -%}{{ env_var('DR_REFERENCE_DIR', '../data/reference') }}{%- endmacro %}
{% macro snapshot_dir() -%}{{ env_var('DR_SNAPSHOT_DIR', '../data/snapshot') }}{%- endmacro %}

{# SQL predicate limiting a trip-level query to the months being (re)processed. #}
{% macro month_filter(column) -%}
  {%- set months = var('process_months', []) -%}
  {%- if months | length > 0 -%}
    {{ column }} in ({% for m in months %}'{{ m }}'{% if not loop.last %}, {% endif %}{% endfor %})
  {%- else -%}
    true
  {%- endif -%}
{%- endmacro %}
