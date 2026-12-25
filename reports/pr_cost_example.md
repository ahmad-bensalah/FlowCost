### FlowCost: cost of this change

**Monthly cost today: $2,298.82** &nbsp;·&nbsp; **next 12 months with forecast growth: $31,258.90** (flat: $27,585.84)

| Resource | Action | Monthly today | Scales with | Basis |
|---|---|---:|---|---|
| `aws_eks_node_group.perception` | update | $2,064.44 | per_sensor | change: $27,132.64 -> $29,197.08 per month |
| `module.site["apt-07"].aws_cloudwatch_log_group.tracking` | create | $30.21 | footfall | median AmazonCloudWatch per site (36 site-months) |
| `module.site["apt-07"].aws_kinesis_stream.points` | create | $169.87 | fixed | 13 shards x 730 h (PUT units not counted) |
| `module.site["apt-07"].aws_s3_bucket.tracks` | create | $34.30 | footfall | median AmazonS3 per site (36 site-months) |
| `module.site["apt-07"].aws_s3_bucket_lifecycle_configuration.tracks[0]` | create | $0.00 | fixed | no direct charge |

<details><summary>Month by month</summary>

| Month | Cost |
|---|---:|
| 2026-07 | $2,294.81 |
| 2026-08 | $2,289.25 |
| 2026-09 | $2,353.38 |
| 2026-10 | $2,483.26 |
| 2026-11 | $2,591.55 |
| 2026-12 | $2,640.28 |
| 2027-01 | $2,639.63 |
| 2027-02 | $2,643.00 |
| 2027-03 | $2,757.79 |
| 2027-04 | $2,849.75 |
| 2027-05 | $2,855.81 |
| 2027-06 | $2,860.39 |

Growth from `reports/growth.json` (linear_drivers, history to 2026-06-30).
</details>

**Above the 12-month limit of $25,000**: add the `cost-approved` label to merge.

Result: **fail**
