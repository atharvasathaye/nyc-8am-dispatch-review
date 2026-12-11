select license_num, company_name, is_active_in_period from {{ ref('company_licenses') }}
