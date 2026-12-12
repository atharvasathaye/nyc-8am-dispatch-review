{% macro coverage_bounds() %}
    {#- First and last calendar day covered by the loaded source months. TLC files are split by
        pickup time, so a file also holds a few trips requested late on the previous month's last
        day; those partial days fall outside this window and are kept out of the marts. -#}
    select cast(strptime(min(source_month), '%Y-%m') as date) as d0,
           cast(strptime(max(source_month), '%Y-%m') + interval 1 month - interval 1 day as date) as d1
    from {{ ref('int_trips__zone_hour') }}
{% endmacro %}
