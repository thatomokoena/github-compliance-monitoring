# 03 - Infrastructure

## Purpose

Defines the tech stack, Docker Compose layout, Dockerfile, secrets handling, MinIO, gold Postgres, and Makefile targets for Phase 1.

## Brief requirements covered

- "docker-compose.yml with Airflow 3.3.0." / "All dependencies configured." / "Airflow web UI accessible at http://localhost:8080." ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Docker)
- Tech stack: Docker & docker-compose, Apache Airflow 3.3.0, Python + Pandas, local files / PostgreSQL.

## Decisions

- Pandas + `deltalake` (delta-rs) + `pyarrow`. No PySpark, no JVM. Justify in `APPROACH.md` ([13_DOCUMENTATION.md](13_DOCUMENTATION.md)).
- MinIO for bronze and silver object storage. Local MinIO approximates a production S3 setup: same S3 client, bucket layout and object keys, with endpoint and credentials as the only environment differences. This has not been verified against AWS S3. Dedicated gold Postgres, separate from Airflow metadata Postgres.
- Airflow on `LocalExecutor` (not the official Celery quick-start). Divergence: [01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md).
- Secrets from `.env` with a committed `.env.example`; fail fast if required values are missing (no fallbacks).
- Data contracts via [datacontract CLI](https://cli.datacontract.com/) with ODCS contracts.
- Make as the task runner, so each common task (setup, test, lint, backfill) is one command and nobody needs to remember the underlying Docker, Airflow or pytest invocations.

## Specification

### Tech stack

- **Orchestration:** Apache Airflow 3.3.0 on the official `apache/airflow:3.3.0` image, extended with a custom Dockerfile. Dags use the Task SDK (`from airflow.sdk import dag, task`). Details: [12_ORCHESTRATION.md](12_ORCHESTRATION.md).
- **Processing:** Python + Pandas. Use `deltalake` (delta-rs) for Delta tables and `pyarrow` for Parquet. No PySpark, no JVM.
- **Object storage:** MinIO, with `bronze` and `silver` buckets created on startup.
- **Gold:** a dedicated PostgreSQL container, separate from the Airflow metadata database. Schema: [11_LOAD.md](11_LOAD.md), scripts in `sql/init/`.
- **Data contracts:** datacontract CLI with ODCS contracts. Spec: [08_SCHEMAS.md](08_SCHEMAS.md).
- **Containers:** Docker + docker-compose. Airflow UI at http://localhost:8080.
- **Task runner:** Make.

### Docker setup

Taken from the Airflow 3.3.0 documentation. Re-read before writing compose:

- [Running Airflow in Docker](https://airflow.apache.org/docs/apache-airflow/3.3.0/howto/docker-compose/index.html)
- Official [`docker-compose.yaml`](https://airflow.apache.org/docs/apache-airflow/3.3.0/docker-compose.yaml)

The official 3.3.0 quick-start compose file defines: `postgres` (metadata), `redis`, `airflow-apiserver` (port 8080, health at `/api/v2/monitor/health`), `airflow-scheduler`, `airflow-dag-processor`, `airflow-worker` (Celery), `airflow-triggerer`, `airflow-init` and optional `flower`. Our compose file starts from it with these changes:

- **Executor:** `LocalExecutor`, so no `redis`, Celery worker or flower is needed. Keep `airflow-apiserver`, `airflow-scheduler`, `airflow-dag-processor` and `airflow-init`; the Dag processor is a separate required service in Airflow 3. Drop `airflow-triggerer` unless a deferrable operator is used (none is planned). Verify in the 3.3.0 executor docs that this combination is supported, and record it as a divergence from the official quick-start ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
- **Image:** `build: .` with a `Dockerfile` that starts `FROM apache/airflow:3.3.0` and installs project requirements with `pip install "apache-airflow==${AIRFLOW_VERSION}" -r requirements.txt` (pinning Airflow so pip cannot upgrade or downgrade it). Consider the 3.3.0 constraints file (`constraints-3.3.0` branch in the Airflow repo). Check the Python version in the image and confirm `deltalake`, `pyarrow` and `pandas` have compatible wheels. Do not use `_PIP_ADDITIONAL_REQUIREMENTS` (it installs on every start).
- **Metadata database:** its own `postgres` service, separate from the gold Postgres container.
- **Secrets and defaults:** the official file contains fallbacks such as `${AIRFLOW__API_AUTH__JWT_SECRET:-airflow_jwt_secret}`, a `FERNET_KEY` placeholder and the `airflow`/`airflow` login. Do not copy fallbacks: take the Fernet key, JWT secret and admin credentials from `.env` (with a committed `.env.example`) and fail if they are missing.
- **Examples off:** `AIRFLOW__CORE__LOAD_EXAMPLES: 'false'`.
- **Auth manager:** the official file configures `FabAuthManager`. Check the 3.3.0 docs and the image for which auth manager is the simplest working option that gives a login at http://localhost:8080, and state the choice.
- **Mounts:** `logs`, Airflow `config`/`plugins`, and `src/` (on `PYTHONPATH`). Dag source lives under `src/<pipeline>/dags/`; set `AIRFLOW__CORE__DAGS_FOLDER=/opt/airflow/src` and use `src/.airflowignore` so only `*/dags/` is parsed.
- **Linux:** set `AIRFLOW_UID` in `.env` so mounted files are not owned by root.
- **Startup order:** `airflow-init` runs the database migration and creates the admin user and must complete before the other Airflow services start. MinIO bucket creation and gold Postgres initialisation must also finish before the first run.
- Health checks on every service so `make up` can wait until the stack is ready.

Also add:

- MinIO service with `bronze` and `silver` buckets created on startup (init container or entrypoint script).
- Gold Postgres service with init scripts mounted from `sql/init/`.

### Makefile targets

`up` (build, start, wait until healthy), `down` (stop; a separate `clean` target also removes volumes), `logs`, `test`, `lint`, `backfill FROM=<date> TO=<date>` (wraps `airflow backfill create`; with `DRY_RUN=1` it only prints the dates — see [12_ORCHESTRATION.md](12_ORCHESTRATION.md)), `trigger` (manual run), `samples` (export sample `.json` and `.parquet` into `samples/` — see [13_DOCUMENTATION.md](13_DOCUMENTATION.md)), `psql` (open a shell on the gold database).

## Out of scope

- Celery, Redis, flower, triggerer (unless a deferrable operator is later required).
- Production hardening of the Airflow compose file (the official quick-start is for local development only).
- DuckDB.

## Verification (Phase 1)

- `make up` succeeds; all services report healthy.
- Airflow UI loads at http://localhost:8080.
- A trivial `github_compliance` Dag skeleton with the real timetable and three placeholder tasks appears without import errors and shows the expected schedule ([12_ORCHESTRATION.md](12_ORCHESTRATION.md)).
- MinIO buckets `bronze` and `silver` exist.
- `make psql` connects to gold Postgres.
- Record the run in `docs/evidence/`.

## Open questions

- Confirm `LocalExecutor` is supported with the 3.3.0 apiserver + scheduler + dag-processor layout before locking compose.
- Choose and document the auth manager that gives a working login.
