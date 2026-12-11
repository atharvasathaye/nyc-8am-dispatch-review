-- excess = mix effect + performance effect (identity of the shift-share split)
select * from {{ ref('rpt_zone_daypart_problems') }}
where excess_wait_min is not null and mix_effect_min is not null
  and abs(excess_wait_min - (mix_effect_min + performance_effect_min)) > 1e-6
