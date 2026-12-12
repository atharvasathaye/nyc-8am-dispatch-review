{# Time band = weekday/weekend x daypart. Same definition as reliability/contract.py TIME_BAND_SQL. #}
{% macro time_band_sql(ts) -%}
(case when isodow({{ ts }}) >= 6 then 'weekend_' else 'weekday_' end) ||
(case when hour({{ ts }}) < 6 then 'overnight'
      when hour({{ ts }}) < 10 then 'am_peak'
      when hour({{ ts }}) < 16 then 'midday'
      when hour({{ ts }}) < 20 then 'pm_peak'
      else 'evening' end)
{%- endmacro %}
