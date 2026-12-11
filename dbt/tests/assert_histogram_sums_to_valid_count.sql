-- The wait histogram must account for every valid wait, no more, no less.
select * from {{ ref('fct_zone_hour') }}
where n_valid_wait <> (
  {% for i in range(25) %}wait_bin_{{ '%02d' % i }}{% if not loop.last %} + {% endif %}{% endfor %}
)
