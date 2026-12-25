<p align="center">
  <img src="assets/flowcost-logo.svg" alt="FlowCost logo: on an AWS-navy tile with an orange smile arrow behind, three coin stacks grow under three people and a rising cost line that ends in a dashed forecast arrow" width="168">
</p>

<h1 align="center">FlowCost</h1>

<p align="center">
  Driver-based AWS cost forecasting for a multi-site people-flow SaaS,<br>
  with unit economics, explained anomalies and a growth-aware PR cost check.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/AWS-CUR%202.0%20%2F%20FOCUS-FF9900?logo=amazonwebservices&logoColor=white" alt="AWS CUR 2.0 and FOCUS">
  <img src="https://img.shields.io/badge/dbt-DuckDB-FF694B?logo=dbt&logoColor=white" alt="dbt on DuckDB">
  <img src="https://img.shields.io/badge/OpenTofu-PR%20cost%20check-FFDA18?logo=opentofu&logoColor=black" alt="OpenTofu PR cost check">
  <a href="https://github.com/ahmad-bensalah/FlowCost/pkgs/container/flowcost"><img src="https://img.shields.io/badge/image-ghcr.io-2496ED?logo=docker&logoColor=white" alt="Docker image on ghcr.io"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#a-pull-request-on-thursday">Scenario</a>
  ·
  <a href="#architecture">Architecture</a>
  ·
  <a href="#forecasting-from-drivers">Forecasting</a>
  ·
  <a href="#evaluation">Evaluation</a>
  ·
  <a href="#the-pr-cost-check">PR cost check</a>
  ·
  <a href="#local-setup">Local setup</a>
</p>

<br>

Take a company that counts people with LiDAR sensors in airports and train
stations. Each customer site streams to AWS, so its cloud bill follows its
footfall:
more passengers, more compute, more storage, more logs. A time-series model
on the bill alone sees a step when a site goes live and a spike on a concert
night, and calls both surprises. FlowCost forecasts each site's cost from
what drives it (footfall, flight schedules, events, holidays, sensors),
prices a new site before it exists, explains cost anomalies, and puts the
12-month cost of an infrastructure change on the pull request.

**The demo data is generated.** A seeded generator writes 18 months of
billing data for 12 sites in the CUR 2.0 Data Export format (FOCUS 1.x is
the other option), in the S3 layout AWS uses. It uses real eu-west-3 public
prices and footfall seasonality fitted on public Eurostat and IDFM data. The
same pipeline reads a real CUR bucket when [`config.toml`](config.toml)
points at one. This repository has not been run against a real AWS account,
and no number below comes from a real bill.

<!-- table:dataset -->
Demo dataset: 2025-01-01 to 2026-06-30, 1,019,888 usage line items, 203 resources, 4 accounts, 12 live sites, $515,478.56 of usage cost, format `cur2`.
<!-- /table:dataset -->

## A pull request on Thursday

<p align="center">
  <img src="assets/scenario.gif" alt="Three panels. 1: Sami, a platform engineer, opens an OpenTofu pull request that adds the airport site apt-07 and raises the cluster from 92 to 99 nodes. It looks like one more airport. 2: FlowCost comments on the pull request: the change adds $2,298.82 a month at today's prices, $27,585.84 over 12 months flat, and $31,258.90 once forecast site growth is applied, above the $25,000 limit, so the check fails. 3: Sami and the FinOps lead agree the budget before apt-07 goes live on 7 September, add the cost-approved label, and the check passes." width="900">
</p>

The change in the story is
[`infra/examples/add-apt-07.tfvars`](infra/examples/add-apt-07.tfvars), and
`make demo` runs the check on it. The comment it writes is
[`reports/pr_cost_example.md`](reports/pr_cost_example.md). The go-live date
and the sensor count come from the `[[plan]]` entries in `config.toml`. Sami
is made up.

## Architecture

<p align="center">
  <img src="assets/architecture.gif" alt="Animated diagram, How FlowCost Forecasts AWS Cost per Site: cloud cost follows the people the sensors count. FlowCost models it that way." width="900">
</p>

1. **Cost data.** `flowcost ingest` lists the Data Export prefix
   `<prefix>/<export>/data/BILLING_PERIOD=YYYY-MM/` with boto3. It downloads
   only the periods whose files changed, because AWS rewrites a whole month
   in place (`OVERWRITE_REPORT`). It can also pull Cost Explorer daily
   totals to reconcile against. In the demo the export sits on disk in the
   same layout.
2. **Business drivers.** One row per site and day: people tracked, people
   the schedule implies, flights, event days, public holidays and sensors
   installed. Sensors ramp up over 42 days after a go-live.
3. **Warehouse.** dbt builds DuckDB in three layers. Bronze is the Parquet
   as delivered. Silver types CUR 2.0 or FOCUS into one line item schema.
   Gold allocates every dollar to a site, then sums it per site, service,
   environment, team and month.
4. **New site.** A quantile regression on site-months gives P10, P50 and
   P90 monthly cost for a site from its kind, sensors and footfall.
5. **Forecast.** One linear model over all sites, on drivers only, predicts
   daily cost per site. It is scored against seasonal naive, AutoETS,
   AutoARIMA and two LightGBM models on held-out weeks.
6. **Anomalies.** Actual cost is compared with what the driver model
   expects from the recorded footfall. A flagged run of days
   is explained by the service, usage type, environment, team and resource
   that hold the excess.
7. **PR cost check.** A GitHub Actions job plans the base and the head of
   an OpenTofu pull request, prices the difference, and multiplies it by the
   forecast growth of the next 12 months.

The FastAPI app and the Streamlit dashboard only read the warehouse and
`reports/`.

### Allocation

Most of the cost is one shared EKS cluster. CUR 2.0 with split cost
allocation data gives each pod's share of its node, and the namespace is the
site. Gold allocates each line item by the first method that applies:

<!-- table:allocation -->
| Method | When | Share of 2026-06 |
|---|---|---:|
| `eks_split` | EKS split rows: the namespace is the site | 80.94 % |
| `tag` | the resource has a `site` tag | 12.78 % |
| `resource_name` | no tag, but the name matches `flowcost-<site>-*` | 0.00 % |
| `shared_by_sensors` | everything else: shared by the sensors live that day | 6.28 % |
<!-- /table:allocation -->

A dbt test checks that the allocated cost of each day equals the billed cost
of that day. Another checks that the split rows of a node add up to the
node's own cost, so nothing is counted twice.

## Forecasting from drivers

`linear_drivers` is a linear regression with positive coefficients on seven
features: sensors, people per day, the site's share of all sensors, and the
cumulative people and sensor-days, split by whether the site's bucket has an
S3 lifecycle rule. The cumulative terms carry storage, which grows with
everything stored so far. The model has no site identifier. **A model that
cannot tell sites apart has to explain cost from the drivers**, so it can
also price a site that has no history yet.

The forecast uses the footfall a planner knows in advance: the seasonal
shape of the site's kind, flight schedules for airports, published events
for stations, and holidays. That is the `planned` footfall. The `actual`
footfall is what the sensors later counted. It is scored only as an upper
bound, since nobody has it at forecast time.

The new-site model is a quantile regression on log monthly cost per
site-month, with log sensors, log people, site kind, age and season. Its raw
P10-P90 band was too narrow on unseen sites, so the band is widened by
multipliers taken from leave-one-site-out residuals. The widened band is
checked again with the same procedure, nested one level deeper, so the
multipliers never see the site they are scored on.

## Evaluation

### Daily cost forecast

The backtest uses 6 origins, 28 days apart, from January to June 2026. At
each origin every model trains on everything before it and forecasts the
next 28 days for every site with at least 56 days of history: 69
site-windows in all. Scores are means over site-windows. The best value in
each column is bold.

<!-- table:backtest -->
| Model | MAPE | sMAPE | 28-day total error |
|---|---:|---:|---:|
| `linear_drivers` | **2.71 %** | **2.87 %** | **1.85 %** |
| `lgbm_drivers` | 3.03 % | 3.15 % | 1.92 % |
| `autoets` | 3.38 % | 3.51 % | 2.32 % |
| `seasonal_naive` | 3.88 % | 4.05 % | 1.86 % |
| `autoarima` | 4.56 % | 4.53 % | 3.49 % |
| `lgbm_lags` | 4.61 % | 4.61 % | 3.35 % |

Upper bound, with the recorded footfall (not known at forecast time):

| Model, actual footfall | MAPE | sMAPE | 28-day total error |
|---|---:|---:|---:|
| `linear_drivers` | 1.65 % | 1.82 % | 1.82 % |
| `lgbm_drivers` | 2.10 % | 2.22 % | 1.79 % |
<!-- /table:backtest -->

By site kind, with planned footfall:

<!-- table:by_kind -->
| Model, planned footfall | Airports sMAPE | Stations sMAPE |
|---|---:|---:|
| `autoarima` | 4.42 % | 4.65 % |
| `autoets` | 2.91 % | 4.17 % |
| `lgbm_drivers` | 3.12 % | 3.17 % |
| `lgbm_lags` | 4.10 % | 5.17 % |
| `linear_drivers` | 2.68 % | **3.09 %** |
| `seasonal_naive` | **2.63 %** | 5.60 % |
<!-- /table:by_kind -->

On airports, seasonal naive is slightly better than the driver model:
airport traffic follows a steady weekly pattern, and last week is a good
guess. The driver model wins on stations, where event days and holidays
break that pattern. Over the 28-day total, seasonal naive is close to the
driver model, because its daily errors cancel out.

### New site

<!-- table:estimate -->
| Check | Value |
|---|---:|
| Site-months scored (leave one site out) | 184 over 12 sites |
| Share inside the calibrated P10-P90 band (target 80 %) | 76.63 % |
| Same, raw quantile regression before calibration | 61.41 % |
| Below P10 / above P90 | 10.33 % / 13.04 % |
| Coverage per site, lowest / highest | 38.89 % (`apt-04`) / 100.00 % (`stn-06`) |
| P50 error (MAPE) | **3.53 %** |
| Baseline: fleet cost per sensor x sensors (MAPE) | 12.00 % |
<!-- /table:estimate -->

The band covers less than its 80 % target, and the misses lean high: more
months fall above P90 than below P10. Pooled over 184 months the coverage
looks close to target, but a new site is one site, not 184 independent
months, and per site it runs from the lowest to the highest value in the
table.
Treat the band as a guide for a typical site. The three sites in the plan:

<!-- table:planned_sites -->
| Planned site | Kind | Sensors | Go-live | First 12 full months, P10 / P50 / P90 |
|---|---|---:|---|---:|
| `apt-07` | airport | 150 | 2026-09-07 | $23,393.22 / **$24,710.27** / $26,185.37 |
| `stn-07` | station | 90 | 2026-11-02 | $16,303.87 / **$17,221.78** / $18,249.85 |
| `apt-08` | airport | 210 | 2027-03-01 | $33,437.68 / **$35,320.26** / $37,428.70 |
<!-- /table:planned_sites -->

### Anomalies

The generator injects four incidents and writes them to
`data/truth/anomalies.json`, which only the scorer reads. Two detectors run
over the last 168 days. The driver detector compares cost with the driver
model's expectation, using the recorded footfall, and flags
days above the 99th percentile of each site's own residuals. The baseline
compares cost with a seasonal-naive forecast: the same weekday a week
earlier.

<!-- table:anomalies -->
| Detector | Incidents raised | Injected found | False alarms | of which footfall moves | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|
| `driver` | 4 | 4 / 4 | 0 | 0 | **1.00** | 1.00 |
| `seasonal_naive` | 23 | 4 / 4 | 19 | 19 | 0.17 | 1.00 |
<!-- /table:anomalies -->

Every false alarm of the baseline is a change in footfall: an event, a
holiday, a busy week. The driver model already expects those. What FlowCost
says about each injected incident:

<!-- table:incidents -->
| Injected | Site | Start | Days | Excess | Explanation FlowCost gives |
|---|---|---|---:|---:|---|
| `gpu-left-running` | `apt-03` | 2026-02-13 | 14 | $835.01 | service: AmazonEC2 EUW3-BoxUsage:g4dn.xlarge (env=dev, team=perception) |
| `debug-logging` | `stn-02` | 2026-03-10 | 10 | $231.92 | service: AmazonCloudWatch EUW3-DataProcessing-Bytes (env=prod, team=platform) |
| `pod-retry-loop` | `apt-05` | 2026-04-21 | 7 | $1,579.43 | service: AmazonEC2 EUW3-EKS-EC2-vCPU-Hours (env=prod, team=perception) |
| `api-polling` | `apt-01` | 2026-06-02 | 5 | $404.96 | service: AWSDataTransfer EUW3-DataTransfer-Out-Bytes (env=prod, team=perception) |
<!-- /table:incidents -->

When more than half of the excess is what the driver model expects from
extra footfall, the incident is reported as a driver effect, not a fault.

### Unit economics

<!-- table:unit_cost -->
| Site | Kind | Cost | People tracked | Per 1,000 people | Per sensor |
|---|---|---:|---:|---:|---:|
| `stn-01` | station | $4,804.96 | 4.76 M | $1.01 | $18.48 |
| `stn-04` | station | $3,106.27 | 2.80 M | $1.11 | $17.26 |
| `stn-02` | station | $2,392.61 | 2.11 M | $1.14 | $17.09 |
| `stn-06` | station | $1,706.06 | 1.26 M | $1.35 | $15.51 |
| `stn-03` | station | $1,085.09 | 0.71 M | $1.52 | $15.50 |
| `apt-05` | airport | $4,232.58 | 2.57 M | $1.65 | $14.11 |
| `stn-05` | station | $854.37 | 0.51 M | $1.69 | $14.24 |
| `apt-03` | airport | $3,480.97 | 1.99 M | $1.75 | $14.50 |
| `apt-01` | airport | $6,332.36 | 3.57 M | $1.77 | $15.08 |
| `apt-02` | airport | $2,069.29 | 0.90 M | $2.31 | $12.93 |
| `apt-06` | airport | $1,550.54 | 0.65 M | $2.39 | $12.92 |
| `apt-04` | airport | $1,124.57 | 0.40 M | $2.82 | $12.50 |
<!-- /table:unit_cost -->

A site with many sensors and few people, like `apt-04`, pays the most per
person: its sensors cost the same whether anyone walks past or not.

### Savings and tags

<!-- table:savings -->
| Kind | Items | Saving per month |
|---|---:|---:|
| savings plan | 1 | $5,005.98 |
| right-size | 5 | $443.26 |
| idle | 6 | $217.56 |
| s3 lifecycle | 3 | $170.14 |
| **Total** | 15 | **$5,836.94** |

Last 30 days of cost: $33,176.22.
<!-- /table:savings -->

The Savings Plan commits to 80 % of the lowest daily EC2 usage, at the
published 1-year No Upfront Compute Savings Plans rates. Idle and
right-sizing read p95 CPU over 14 days. The S3 lifecycle rows are buckets
without a rule, priced at the Standard-IA and Glacier Instant Retrieval
rates.

<!-- table:tags -->
| Tag | 2025-01 | 2026-06 |
|---|---:|---:|
| `customer` | 91.01 % | 93.72 % |
| `environment` | 99.95 % | 99.97 % |
| `site` | 91.01 % | 93.72 % |
| `team` | 99.02 % | 99.34 % |
<!-- /table:tags -->

Coverage is the share of cost whose resource carries the tag, or whose EKS
namespace names the site and customer. `rpt_untagged_resources` lists what
is missing, by cost.

All of the above is written by `make demo` to [`reports/`](reports/). The
tables in this file are generated from those files by
`uv run python scripts/readme_tables.py`.

## The PR cost check

[`.github/workflows/pr-cost.yml`](.github/workflows/pr-cost.yml) runs on
every pull request that touches `infra/`:

1. Check out the head and the base of the pull request.
2. Run an offline `tofu plan` on both, with dummy credentials and no
   backend, then `tofu show -json`. Without state every resource shows as
   "create", so FlowCost diffs the two plans by address.
3. Price every created, changed or deleted resource. Hourly resources
   (instances, node groups, Kinesis shards, public IPv4) use the AWS price
   list snapshot. S3 buckets and log groups have no size in a plan, so they
   get the warehouse's median monthly cost of that service per site.
4. Multiply each of the next 12 months by the forecast growth of what the
   resource scales with, read from its `cost_scaling` tag: `per_site` by
   live sites, `per_sensor` by sensors, `footfall` by people, `fixed` flat.
5. Check the required tags (`site`, `customer`, `environment`, `team`) on
   everything the plan creates.
6. Comment on the pull request (one comment, edited on each push) and fail
   above the 12-month limit unless the pull request has the `cost-approved`
   label.

For the example change:

<!-- table:pr_cost -->
|  | Value |
|---|---:|
| Monthly cost the change adds today | $2,298.82 |
| Next 12 months, flat | $27,585.84 |
| Next 12 months, with forecast site growth | **$31,258.90** |
| Limit over 12 months | $25,000.00 |
| Result without the `cost-approved` label | fail |
<!-- /table:pr_cost -->

Run it on any pair of plans:

```bash
uv run flowcost pr-cost head.json --base base.json --markdown comment.md
```

## Infrastructure

[`infra/`](infra/) is the OpenTofu code for the billing side, plus the site
resources the PR check prices:

| Module | Creates |
|---|---|
| `billing` | The CUR 2.0 Data Export (daily, with resource IDs and split cost allocation), its S3 bucket with lifecycle, encryption and a bucket policy for the export service, and an AWS Budget alerting at 80 % actual and 100 % forecast |
| `tagging` | An AWS Organizations tag policy for `site`, `customer`, `environment` and `team` |
| `site` | Per customer site: a tracks bucket with an optional lifecycle rule, a Kinesis stream with one shard per 12 sensors, and a log group |

`tofu test` runs 9 checks offline, with the AWS provider replaced by test
doubles, so neither the tests nor CI need AWS credentials.

## API

`make api` serves FastAPI on http://localhost:8000 (docs at `/docs`).

| Route | Answers |
|---|---|
| `GET /sites` | Sites with kind, customer, sensors and go-live |
| `GET /forecast/{site}` | Daily history and the 90-day forecast with its band; `?by=env_team` splits it |
| `GET /forecast/{site}/monthly` | The 12-month forecast, by month |
| `POST /sites/estimate` | P10, P50 and P90 monthly cost for a site you describe |
| `GET /unit-cost` | Cost per 1,000 people and per sensor, per site and month |
| `GET /anomalies` | Incidents with their explanation, and both detectors' scores |
| `GET /savings` | Savings items and totals |
| `GET /tag-coverage` | Coverage per tag and month, and untagged resources |
| `GET /growth` | The growth factors the PR check uses |

```bash
curl -s localhost:8000/sites/estimate -H 'content-type: application/json' \
  -d '{"kind": "airport", "sensors": 150, "yearly_people": 11000000, "go_live": "2026-09-07"}'
```

## Screenshots

The dashboard has a sidebar with one page per question, in two groups:
Forecast (site forecast, new site, unit cost) and Cost control (anomalies,
PR cost check, savings, tags).

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Overview</b><br>
      Monthly cost by site kind, the 12-month forecast, sites and tag coverage.<br><br>
      <img src="assets/screenshots/overview.png" alt="Overview page: KPI cards, monthly cost bars with a dashed 12-month forecast, the site table and tag coverage bars">
    </td>
    <td width="50%" valign="top">
      <b>Site forecast</b><br>
      Allocated daily cost, the 90-day forecast with its band, anomaly days.<br><br>
      <img src="assets/screenshots/forecast.png" alt="Daily cost of apt-01 with a 90-day forecast and the api-polling incident in red">
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>New site</b><br>
      P10 to P90 monthly cost for a site that does not exist yet.<br><br>
      <img src="assets/screenshots/new-site.png" alt="Estimate form for an airport with 150 sensors and its monthly cost band">
    </td>
    <td valign="top">
      <b>PR cost check</b><br>
      The example apt-07 change, month by month with growth, against the limit.<br><br>
      <img src="assets/screenshots/pr-cost.png" alt="PR cost page: $2,298.82 a month, $31,258.90 over 12 months with growth, above the $25,000 limit">
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Anomalies</b><br>
      Both detectors' scores and each incident with its cause.<br><br>
      <img src="assets/screenshots/anomalies.png" alt="Driver detector 4 of 4 true, seasonal naive 4 of 23, and the four incidents">
    </td>
    <td valign="top">
      <b>Savings</b><br>
      Savings Plan, right-sizing, idle resources and S3 lifecycle.<br><br>
      <img src="assets/screenshots/savings.png" alt="Savings by kind and the table of items with the monthly saving of each">
    </td>
  </tr>
</table>

Rebuild them with the dashboard running:
`uv run --with playwright python assets/src/screenshots.py`.

## Local setup

Python 3.12 with [uv](https://docs.astral.sh/uv/), and
[OpenTofu](https://opentofu.org/) for the infrastructure checks and the PR
check demo. Docker is optional.

```bash
make setup      # .venv with uv
make demo       # generate, ingest, dbt build, models, reports, PR check
make dashboard  # Streamlit on http://localhost:8501
```

`make demo` took about 4 minutes on a laptop; most of it is AutoARIMA in the
backtest. To run the API and the dashboard in Docker on the data it wrote:

```bash
make up
```

| Service | URL |
|---|---|
| API (Docker) | http://127.0.0.1:8030/docs |
| Dashboard (Docker) | http://127.0.0.1:8530 |

`make down` stops them.

The same image is published to GitHub Container Registry on every push to
`main` ([`docker.yml`](.github/workflows/docker.yml)). It holds the code
only, so mount the `data/` and `reports/` that `make demo` wrote:

```bash
docker pull ghcr.io/ahmad-bensalah/flowcost:latest
docker run --rm -p 127.0.0.1:8030:8000 -v "$PWD/data:/app/data:ro" -v "$PWD/reports:/app/reports:ro" ghcr.io/ahmad-bensalah/flowcost:latest flowcost serve --port 8000
docker run --rm -p 127.0.0.1:8530:8501 -v "$PWD/data:/app/data:ro" -v "$PWD/reports:/app/reports:ro" ghcr.io/ahmad-bensalah/flowcost:latest streamlit run dashboard/app.py --server.headless true --server.port 8501
```

<details>
<summary>Point it at a real CUR 2.0 export</summary>

Create the export with the `billing` module, or use an existing CUR 2.0 or
FOCUS 1.x Data Export in Parquet. Then set the source in `config.toml`:

```toml
[source]
kind = "s3"
format = "cur2"              # or "focus"
bucket = ""                  # or FLOWCOST_CUR_BUCKET
prefix = "cur"
export_name = "flowcost-cur2"
cost_explorer = true
```

Credentials come from the usual AWS chain (`AWS_PROFILE`, SSO, an instance
role). The role needs `s3:ListBucket` and `s3:GetObject` on the export,
and `ce:GetCostAndUsage` for Cost Explorer. The business side comes from
the product's own stores, as Parquet under `data/business/`, with the
columns of the demo files:

| File | One row per | Columns |
|---|---|---|
| `drivers.parquet` | site and day | `day`, `site`, `kind`, `customer`, `holiday`, `event`, `flights`, `sensors`, `scheduled_people`, `people_tracked` |
| `sites.parquet` | site | `site`, `kind`, `customer`, `sensors`, `yearly_people`, `go_live`, `lifecycle`, `planned` |
| `cloudwatch_cpu.parquet` | instance and day | `day`, `resource_id`, `role`, `cpu_p95` |

`flowcost.ingest.cloudwatch_cpu()` reads the CPU file's numbers from
CloudWatch (`cloudwatch:GetMetricStatistics`), but `flowcost ingest` does
not call it yet. The sites and the plan in `config.toml` must match
`sites.parquet`: the forecast builds future drivers from them.

```bash
uv run flowcost ingest
uv run flowcost build
uv run flowcost backtest
uv run flowcost forecast
```

This path is tested with moto (S3, Cost Explorer) and a botocore stub
(CloudWatch), not against a real account.

</details>

## Configuration

Everything is in [`config.toml`](config.toml): the source, the generator,
the sites and the plan, and the thresholds of every step.
[`config.ci.toml`](config.ci.toml) is a smaller run for CI.

| Variable | Purpose |
|---|---|
| `FLOWCOST_CONFIG` | Config file to use. Default `config.toml`. |
| `FLOWCOST_CUR_BUCKET` | The export bucket, when `bucket` is empty in the config |
| `AWS_PROFILE` | AWS credentials for `kind = "s3"` |
| `FLOWCOST_COST_APPROVED` | `1` lets the PR check pass above the limit (CI sets it from the label) |

**Never commit `.env`.**

## Verification

```bash
make test   # pytest
make lint   # ruff check and format
make tofu   # tofu fmt, validate and test, offline
```

No test needs AWS credentials or the network. The pipeline tests run the
whole chain on a small config (5 sites, 10 months). The AWS tests use moto.
CI runs lint, tests, a full run on `config.ci.toml`, the OpenTofu checks and
the Docker build on every push to `main` and every pull request.

## Layout

| Path | Contents |
|---|---|
| [`src/flowcost/`](src/flowcost/) | Generator, ingest, models, backtest, forecast, estimate, anomalies, savings, PR check, API |
| [`src/flowcost/seed/`](src/flowcost/seed/) | Fitted footfall coefficients and the AWS price snapshot |
| [`dbt/`](dbt/) | Silver and gold models, allocation and reconciliation tests |
| [`dashboard/`](dashboard/) | Streamlit app |
| [`infra/`](infra/) | OpenTofu: billing export, budget, tag policy, site module, tests |
| [`scripts/`](scripts/) | Seed refresh, README tables |
| [`tests/`](tests/) | Unit, pipeline, AWS (moto) and infra tests |
| [`reports/`](reports/) | Results of the last `make demo` |
| [`.github/workflows/`](.github/workflows/) | CI and the PR cost check |
| [`assets/`](assets/) | Logo, scenario, architecture GIF, screenshots and their sources |

## Data sources

The generator uses fitted numbers only and never fetches anything.
`make seed` refreshes them (see [`NOTICE`](NOTICE)):

- Eurostat `avia_paoc`: monthly passengers at French airports, for the
  airport seasonality and yearly growth.
- Île-de-France Mobilités daily rail validations, for the station weekday,
  month and holiday profile and its noise (ODbL).
- AWS public price lists for eu-west-3, fetched on 2026-12-25: EC2, EKS, S3,
  CloudWatch, Kinesis, data transfer, public IPv4 and Compute Savings Plans.

## Built with

Python 3.12, boto3 1.45, dbt Core 1.12 with dbt-duckdb, DuckDB 2.0, pandas
3.1, StatsForecast 2.0, statsmodels 0.15, LightGBM 4.7, scikit-learn 1.10,
FastAPI 0.168, Streamlit 1.69, OpenTofu 1.13 with the AWS provider 6, moto
5.2, pytest 9.2, ruff, Docker Compose and GitHub Actions.

## Limits

- The demo data is generated. Its cost is close to linear in the drivers by
  construction, which favours `linear_drivers`. Real bills have more noise,
  and the gap between models would likely be smaller.
- The anomaly thresholds (99th percentile, $15 minimum daily excess) were
  chosen on this same dataset. They have not been tested on data they were
  not tuned on.
- The airport weekday profile is a config value, not fitted. Flights are
  derived from passengers and a fixed load factor.
- The new-site band covers fewer months than its 80 % target, and much
  fewer on some sites (see the per-site range under Evaluation).
- The PR check's growth is fleet-wide and already includes the planned
  sites. In the example, `apt-07` going live is part of the growth applied
  to `apt-07`'s own cost, and the cost starts in July although go-live is in
  September. The example fails on the flat 12-month cost alone.
- The PR check prices only what a plan shows. S3 and CloudWatch for a new
  site use a median, not the site's real volume. Kinesis PUT units are not
  counted.
- Savings Plan and right-sizing savings overlap: right-sizing an instance
  the plan covers saves less than both numbers added. S3 transition request
  fees are not counted.
- The FOCUS path has no split cost rows, so EKS cost is shared by sensors
  instead of by pod.
- The real-account path is tested with moto and stubs, not against AWS.

## License

[MIT](LICENSE).
