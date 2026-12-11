{# Fails when numerator/denominator summed over the model exceeds max_share. #}
{% test max_share(model, numerator, denominator, max_share) %}
select sum({{ numerator }}) * 1.0 / nullif(sum({{ denominator }}), 0) as share
from {{ model }}
having sum({{ numerator }}) * 1.0 / nullif(sum({{ denominator }}), 0) > {{ max_share }}
{% endtest %}
