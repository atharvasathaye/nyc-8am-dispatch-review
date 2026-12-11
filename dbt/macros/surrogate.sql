{# Minimal stand-in for dbt_utils.generate_surrogate_key (no package download needed). #}
{% macro dbt_utils_surrogate(cols) -%}
  md5(concat_ws('|', {% for c in cols %}coalesce(cast({{ c }} as varchar), '_null_'){% if not loop.last %}, {% endif %}{% endfor %}))
{%- endmacro %}
