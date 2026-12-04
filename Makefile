SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

COMPOSE := docker compose
REQUIRED_ENV_VARS := \
	GITHUB_TOKEN \
	AIRFLOW_UID \
	AIRFLOW_UI_PORT \
	FERNET_KEY \
	AIRFLOW__API_AUTH__JWT_SECRET \
	_AIRFLOW_WWW_USER_USERNAME \
	_AIRFLOW_WWW_USER_PASSWORD \
	AIRFLOW_POSTGRES_USER \
	AIRFLOW_POSTGRES_PASSWORD \
	AIRFLOW_POSTGRES_DB \
	GOLD_POSTGRES_USER \
	GOLD_POSTGRES_PASSWORD \
	GOLD_POSTGRES_DB \
	GOLD_POSTGRES_PORT \
	MINIO_ROOT_USER \
	MINIO_ROOT_PASSWORD \
	MINIO_API_PORT \
	MINIO_CONSOLE_PORT

CONTRACTS_DIR := src/github_compliance/contracts
CONTRACTS_JSONSCHEMA_DIR := $(CONTRACTS_DIR)/jsonschema
DATACONTRACT := .venv/bin/datacontract

.PHONY: check-env auth-file up down clean logs test lint contracts contracts-check backfill trigger samples psql wait-healthy

check-env:
	@test -f .env || (echo ".env is missing; copy .env.example and fill required values" >&2; exit 1)
	@missing=0; \
	for key in $(REQUIRED_ENV_VARS); do \
		if ! grep -Eq "^$${key}=.+" .env; then \
			echo "Missing or empty required env var: $${key}" >&2; \
			missing=1; \
		fi; \
	done; \
	if [[ "$${missing}" -ne 0 ]]; then exit 1; fi

auth-file: check-env
	@mkdir -p airflow/auth airflow/config airflow/plugins logs data/minio
	@set -a && source .env && set +a && \
		.venv/bin/python -c 'import json,os; u=os.environ["_AIRFLOW_WWW_USER_USERNAME"]; p=os.environ["_AIRFLOW_WWW_USER_PASSWORD"]; open("airflow/auth/simple_auth_manager_passwords.json","w",encoding="utf-8").write(json.dumps({u:p})+"\n")'
	@chmod 600 airflow/auth/simple_auth_manager_passwords.json

up: check-env auth-file
	$(COMPOSE) build
	$(COMPOSE) up -d
	$(MAKE) wait-healthy
	@set -a && source .env && set +a && echo "Airflow UI: http://localhost:$${AIRFLOW_UI_PORT}"

wait-healthy:
	@echo "Waiting for services to become healthy..."
	@for i in $$(seq 1 90); do \
		apiserver=$$($(COMPOSE) ps --format '{{.Service}} {{.Health}}' | awk '$$1=="airflow-apiserver"{print $$2}'); \
		scheduler=$$($(COMPOSE) ps --format '{{.Service}} {{.Health}}' | awk '$$1=="airflow-scheduler"{print $$2}'); \
		processor=$$($(COMPOSE) ps --format '{{.Service}} {{.Health}}' | awk '$$1=="airflow-dag-processor"{print $$2}'); \
		minio=$$($(COMPOSE) ps --format '{{.Service}} {{.Health}}' | awk '$$1=="minio"{print $$2}'); \
		gold=$$($(COMPOSE) ps --format '{{.Service}} {{.Health}}' | awk '$$1=="gold-postgres"{print $$2}'); \
		if [[ "$$apiserver" == "healthy" && "$$scheduler" == "healthy" && "$$processor" == "healthy" \
			&& "$$minio" == "healthy" && "$$gold" == "healthy" ]]; then \
			echo "All services healthy."; \
			exit 0; \
		fi; \
		sleep 5; \
	done; \
	echo "Timed out waiting for healthy services" >&2; \
	$(COMPOSE) ps; \
	exit 1

down:
	$(COMPOSE) down

clean:
	$(COMPOSE) down -v
	rm -rf logs/* data/minio/*

logs:
	$(COMPOSE) logs -f --tail=200

test:
	.venv/bin/pytest tests/unit -q
	$(COMPOSE) exec -T airflow-scheduler pytest /opt/airflow/tests/airflow -q

contracts:
	@mkdir -p "$(CONTRACTS_JSONSCHEMA_DIR)"
	@shopt -s nullglob; \
	files=("$(CONTRACTS_DIR)"/*.yaml "$(CONTRACTS_DIR)"/*.yml); \
	if (( $${#files[@]} == 0 )); then \
		echo "No ODCS contracts under $(CONTRACTS_DIR)" >&2; \
		exit 1; \
	fi; \
	for yaml in "$${files[@]}"; do \
		name=$$(basename "$$yaml"); \
		name=$${name%.*}; \
		echo "Exporting $$name"; \
		$(DATACONTRACT) lint "$$yaml"; \
		$(DATACONTRACT) export jsonschema "$$yaml" \
			--output "$(CONTRACTS_JSONSCHEMA_DIR)/$${name}.json"; \
	done; \
	.venv/bin/python scripts/patch_contract_jsonschema.py "$(CONTRACTS_JSONSCHEMA_DIR)"

contracts-check:
	@tmpdir=$$(mktemp -d); \
	trap 'rm -rf "$$tmpdir"' EXIT; \
	mkdir -p "$$tmpdir/jsonschema"; \
	shopt -s nullglob; \
	files=("$(CONTRACTS_DIR)"/*.yaml "$(CONTRACTS_DIR)"/*.yml); \
	if (( $${#files[@]} == 0 )); then \
		echo "No ODCS contracts under $(CONTRACTS_DIR)" >&2; \
		exit 1; \
	fi; \
	for yaml in "$${files[@]}"; do \
		name=$$(basename "$$yaml"); \
		name=$${name%.*}; \
		$(DATACONTRACT) export jsonschema "$$yaml" \
			--output "$$tmpdir/jsonschema/$${name}.json"; \
	done; \
	.venv/bin/python scripts/patch_contract_jsonschema.py "$$tmpdir/jsonschema"; \
	diff -ru "$(CONTRACTS_JSONSCHEMA_DIR)" "$$tmpdir/jsonschema"

lint:
	.venv/bin/ruff check src tests scripts
	.venv/bin/mypy --strict src
	$(MAKE) contracts-check
	@if command -v pre-commit >/dev/null 2>&1; then pre-commit run --all-files; fi

backfill: check-env
	@test -n "$(FROM)" || (echo "FROM=YYYY-MM-DD is required" >&2; exit 1)
	@test -n "$(TO)" || (echo "TO=YYYY-MM-DD is required" >&2; exit 1)
	@args="--dag-id github_compliance --from-date $(FROM) --to-date $(TO) --reprocess-behavior $${REPROCESS:-failed} --max-active-runs 1"; \
	if [[ "$${DRY_RUN:-0}" == "1" ]]; then args="$${args} --dry-run"; fi; \
	$(COMPOSE) exec -T airflow-scheduler airflow backfill create $${args}

trigger: check-env
	$(COMPOSE) exec -T airflow-scheduler airflow dags trigger github_compliance

samples: check-env
	@mkdir -p samples
	$(COMPOSE) exec -T airflow-scheduler \
		python -m github_compliance.samples.export --output /opt/airflow/samples

psql: check-env
	@$(COMPOSE) exec gold-postgres psql -U "$${POSTGRES_USER}" -d "$${POSTGRES_DB}"
