{% test expression_is_true(model, expression, column_name=None, where=None) %}
select * from {{ model }}
where not ({{ expression }}){% if where %} and ({{ where }}){% endif %}
{% endtest %}
