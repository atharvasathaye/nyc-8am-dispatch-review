{#
  Pickup-delay histogram for the pickup cohort (minutes). Edges are whole minutes, compared in
  seconds so no float rounding moves a ride between bins: bin i holds lo*60 <= wait_s < hi*60.
  The last bin is open: [120 min, infinity). Long waits are kept, never capped (the metric
  contract in docs/metric_contract.md); sensitivity tables subtract them explicitly.
  Note: the 10-minute late threshold is "wait_s > 600", so a ride of exactly 600 s sits in bin
  [10, 11) but is NOT late. Late counts therefore come from n_late, never from the histogram.
#}
{% macro pickup_bin_edges() -%}
  {{ return([0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,25,30,35,40,45,50,55,60,90,120]) }}
{%- endmacro %}

{% macro pickup_histogram_columns(valid_expr) -%}
  {%- set edges = pickup_bin_edges() -%}
  {%- for i in range(edges | length - 1) %}
    count(*) filter (where {{ valid_expr }} and wait_s >= {{ edges[i] * 60 }} and wait_s < {{ edges[i+1] * 60 }}) as pbin_{{ '%02d' % i }},
  {%- endfor %}
    count(*) filter (where {{ valid_expr }} and wait_s >= {{ edges[-1] * 60 }}) as pbin_{{ '%02d' % (edges | length - 1) }}
{%- endmacro %}
