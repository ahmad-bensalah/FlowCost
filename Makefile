# FlowCost. Everything runs in .venv, or in the "flowcost" Compose project.
PY      ?= .venv/bin/python
FC      := $(PY) -m flowcost
COMPOSE := docker compose -p flowcost
OFFLINE := AWS_ACCESS_KEY_ID=offline-plan AWS_SECRET_ACCESS_KEY=offline-plan

.PHONY: setup seed data run demo pr-cost-demo api dashboard test lint tofu up down clean

setup:            ## create .venv with uv (Python 3.12)
	uv sync --all-extras

seed:             ## refetch the footfall coefficients and AWS prices (network; the pipeline never fetches)
	uv run --with ijson python scripts/snapshot_seed.py

data:             ## generate the CUR 2.0 export and business data (seeded)
	$(FC) generate

run:              ## the whole pipeline: generate, ingest, dbt build, backtest, forecast, estimate, detect, savings, report
	$(FC) run

demo: run pr-cost-demo  ## pipeline + the PR cost check on an example change; results in reports/
	@echo "reports/: backtest.json new_site_estimate.json anomalies.json savings.json unit_cost.json tag_coverage.json pr_cost_example.md"

pr-cost-demo:     ## offline tofu plans of main and of "onboard apt-07", priced and projected over 12 months
	cd infra && tofu init -backend=false -input=false >/dev/null
	cd infra && $(OFFLINE) tofu plan -input=false -lock=false -var-file=examples/offline.tfvars -out=base.out >/dev/null && tofu show -json base.out > plan_base.json
	cd infra && $(OFFLINE) tofu plan -input=false -lock=false -var-file=examples/offline.tfvars -var-file=examples/add-apt-07.tfvars -out=head.out >/dev/null && tofu show -json head.out > plan_head.json
	-$(FC) pr-cost infra/plan_head.json --base infra/plan_base.json --markdown reports/pr_cost_example.md --json reports/pr_cost_example.json
	rm -f infra/base.out infra/head.out

api:              ## FastAPI on http://localhost:8000/docs
	$(FC) serve

dashboard:        ## Streamlit on http://localhost:8501
	.venv/bin/streamlit run dashboard/app.py --server.headless true

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check src tests scripts dashboard assets/src && $(PY) -m ruff format --check src tests scripts dashboard assets/src
	$(PY) scripts/readme_tables.py --check

tofu:             ## fmt, validate and test the OpenTofu code offline (no AWS credentials)
	cd infra && tofu fmt -check -recursive && tofu init -backend=false -input=false >/dev/null && tofu validate && tofu test
	cd infra/modules/site && tofu init -backend=false -input=false >/dev/null && tofu test

up:               ## API + dashboard in Docker, reading data/ and reports/ (run `make demo` first)
	$(COMPOSE) up -d --build
	@echo "API http://localhost:8030/docs  dashboard http://localhost:8530"

down:
	$(COMPOSE) down --remove-orphans

clean: down
	rm -rf data data-ci reports-ci infra/plan_*.json
