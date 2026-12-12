{#
  Wait-time histogram bins (minutes): 0-1, 1-2, ..., 19-20, 20-25, 25-30, 30-35, 35-40, 40-45 (each [lo, hi), the last [40, 45]).
  Storing a histogram instead of percentiles keeps the aggregate additive: p50/p90 can be
  recomputed at any roll-up (zone, borough, city; hour, daypart, day) without trip-level data.
#}
{% macro wait_bin_edges() -%}
  {{ return([0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,25,30,35,40,45]) }}
{%- endmacro %}

{% macro wait_histogram_columns(wait_minutes_expr, valid_expr) -%}
  {%- set edges = wait_bin_edges() -%}
  {%- for i in range(edges | length - 1) %}
    {#- the last bin is closed on the right: a wait of exactly the cap (45:00) is valid #}
    count(*) filter (where {{ valid_expr }} and {{ wait_minutes_expr }} >= {{ edges[i] }}
                     and {{ wait_minutes_expr }} {{ '<=' if loop.last else '<' }} {{ edges[i+1] }}) as wait_bin_{{ '%02d' % i }}{% if not loop.last %},{% endif %}
  {%- endfor %}
{%- endmacro %}

{% macro sum_histogram_columns() -%}
  {%- set edges = wait_bin_edges() -%}
  {%- for i in range(edges | length - 1) %}
    sum(wait_bin_{{ '%02d' % i }}) as wait_bin_{{ '%02d' % i }}{% if not loop.last %},{% endif %}
  {%- endfor %}
{%- endmacro %}

{#
  Quantiles from histogram columns. `relation` must expose the key columns plus wait_bin_00..24.
  Unpivots the bins, accumulates counts and interpolates linearly inside the bin that crosses q.
#}
{% macro histogram_quantiles(relation, keys, quantiles=[0.5, 0.9]) -%}
  {%- set key_list = keys | join(', ') -%}
  select {{ key_list }}
  {%- for q in quantiles %},
    -- the first bin whose running count reaches q, interpolated inside that bin
    arg_min(lower_min + ({{ q }} * tot - (cum - cnt)) / cnt * (upper_min - lower_min), bin_idx)
      filter (where cum >= {{ q }} * tot and cnt > 0)
      as wait_p{{ (q * 100) | int }}_min
  {%- endfor %}
  from (
    select {{ key_list }}, b.bin_idx, b.lower_min, b.upper_min, u.cnt,
           sum(u.cnt) over (partition by {{ key_list }} order by b.bin_idx
                            rows between unbounded preceding and current row) as cum,
           sum(u.cnt) over (partition by {{ key_list }}) as tot
    from (
      unpivot (select {{ key_list }}, columns('^wait_bin_\d\d$') from {{ relation }})
      on columns('^wait_bin_\d\d$') into name bin_name value cnt
    ) u
    join {{ ref('wait_bins') }} b on b.bin_name = u.bin_name
  ) x
  group by {{ key_list }}
{%- endmacro %}


{% macro tail_wait_filter() -%}
(not is_duplicate and not is_dst_ambiguous and wait_s > {{ var('max_valid_wait_minutes') }} * 60
 and wait_s <= {{ var('tail_wait_upper_minutes') }} * 60)
{%- endmacro %}
