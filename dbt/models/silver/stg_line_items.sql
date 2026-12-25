-- One row per CUR 2.0 (or FOCUS 1.x) line item, with tags pulled out of the map column.
-- Split cost allocation rows (EKS pods) carry their allocated cost in split_cost.
{% if var('format') == 'focus' %}
select
    cast(ChargePeriodStart as date)                            as day,
    BillingPeriodStart::date                                   as billing_period,
    SubAccountId                                               as account_id,
    SubAccountName                                             as account_name,
    ChargeCategory                                             as line_item_type,
    case ServiceName
        when 'Amazon Elastic Compute Cloud' then 'AmazonEC2'
        when 'Amazon Elastic Kubernetes Service' then 'AmazonEKS'
        when 'Amazon Simple Storage Service' then 'AmazonS3'
        when 'Amazon Kinesis' then 'AmazonKinesis'
        when 'AmazonCloudWatch' then 'AmazonCloudWatch'
        when 'AWS Data Transfer' then 'AWSDataTransfer'
        when 'Amazon Virtual Private Cloud' then 'AmazonVPC'
        else ServiceName end                                   as product_code,
    x_UsageType                                                as usage_type,
    x_Operation                                                as operation,
    ResourceId                                                 as resource_id,
    ConsumedQuantity                                           as usage_amount,
    BilledCost                                                 as cost,
    ListCost                                                   as list_cost,
    coalesce(Tags['user:site'], Tags['site'])                  as tag_site,
    coalesce(Tags['user:customer'], Tags['customer'])          as tag_customer,
    coalesce(Tags['user:environment'], Tags['environment'])    as tag_environment,
    coalesce(Tags['user:team'], Tags['team'])                  as tag_team,
    Tags['aws_eks_namespace']                                  as eks_namespace,
    cast(null as varchar)                                      as split_parent,
    cast(null as double)                                       as split_cost
from {{ bronze('focus/*/*.parquet') }}
{% else %}
select
    cast(line_item_usage_start_date as date)                   as day,
    bill_billing_period_start_date::date                       as billing_period,
    line_item_usage_account_id                                 as account_id,
    line_item_usage_account_name                               as account_name,
    line_item_line_item_type                                   as line_item_type,
    line_item_product_code                                     as product_code,
    line_item_usage_type                                       as usage_type,
    line_item_operation                                        as operation,
    line_item_resource_id                                      as resource_id,
    line_item_usage_amount                                     as usage_amount,
    line_item_unblended_cost                                   as cost,
    pricing_public_on_demand_cost                              as list_cost,
    resource_tags['user_site']                                 as tag_site,
    resource_tags['user_customer']                             as tag_customer,
    resource_tags['user_environment']                          as tag_environment,
    resource_tags['user_team']                                 as tag_team,
    resource_tags['aws_eks_namespace']                         as eks_namespace,
    split_line_item_parent_resource_id                         as split_parent,
    split_line_item_split_cost + coalesce(split_line_item_unused_cost, 0) as split_cost
from {{ bronze('cur2/*/*.parquet') }}
{% endif %}
