{#
    Use the custom schema name VERBATIM instead of dbt's default
    <target_schema>_<custom_schema> concatenation.

    Why: our datasets already exist as `nba_silver` / `nba_gold` (built last term, and
    read by the Streamlit app at nba_gold.events_with_location). dbt's default would
    create `nba_silver_silver` / `nba_silver_gold` and break that continuity.

    Consequence: `dataset:` in profiles.yml is only the fallback for models with no
    +schema set -- every model here sets one via dbt_project.yml.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}

    {%- set default_schema = target.schema -%}
    {%- if custom_schema_name is none -%}
        {{ default_schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}

{%- endmacro %}
