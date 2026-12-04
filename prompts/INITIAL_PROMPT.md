## Technology
### Tech Stack
- Use Make to setup commands for us to bring up, tear down, and other commands that can help to manage the infra. 
- We have to implement data contracts (https://cli.datacontract.com/) to test our incoming data. 
- Use PySpark
- Follow the Medallion architecture
- We will use Minio for storing files

### Coding standards
- Implement pre-commit for 
    - formatting, and linting for python, yaml files.
    - ensuring valid data contracts
    - ensure that python code is typed 
- Use object oriented programming
- Logging format: {
  "ts": "2026-12-03T15:40:12.345678+00:00",
  "level": "INFO",
  "logger": "",
  "message": "SUCCESS job_id=… files=0 read=0 valid=0 rejected=0",
  "event": "...",
  "job_id": "…",
  "pipeline": "...",
  "trigger": "..."
}

### Infra
- We will have a bronze bucket where will strore all the data we have extracted from the API this will be stored in JSON format. 
- Silver bucket for storing semi-processed data
- We will use the following partitioning scheme: dataset=<name of dataset>/year=YYYY/month=MM/day=DD. Ensure that the single digits are left padded with a zero.

### ELT
- Extract the data from the source in the bronze bucket as is without any changes to the data. 
- In the silver layer, we can store the in delta format
- Gold tables will be in a Postgres db
- 

## Folder structure
- Have an evidence folder where you will log files
- Have a API class in the shared folder which should include an interceptor that we can use to defined shared request headers to all requests going out in one place and still have the ability to have request-specific headers that can be defined for a particular request.

github-compliance-monitoring/
├── src/
│   ├── pipelines/transactions/
│   │   ├── main.py            Entry point for the pipeline
│   │   ├── bronze/ingest.py   Raw file ingestion
│   │   ├── silver/curate.py   Cleaning and validation
│   │   ├── gold/publish.py    Final published tables
│   │   ├── domain/            Business logic: reader, rules, schema, transform
│   │   └── dags/              Airflow DAGs: file ingest, SLA check, sweep
│   └── shared/
│       ├── alerting/          Alert sending
│       ├── audit/             Audit columns
│       ├── data_contract/     Contract loader
│       ├── ingestion/         MinIO reader, schema check
│       ├── monitoring/        Execution logging, reconciliation, SLA
│       ├── storage/           Delta writer, file manifest
│       ├── transformations/   Dedup, hashing, late arrivals, timestamps, validation
│       ├── utils/spark.py     Spark session helpers
│       └── config.py          Shared configuration
├── airflow/
│   ├── dags/pipeline_docker.py   Docker-based pipeline DAG
│   └── plugins/                  Airflow plugins
├── tests/
│   ├── unit/           Tests for alerter, audit, contract, reconciliation, schema, SLA, timestamps, validation
│   ├── integration/    Idempotency, schema evolution, triggers
│   ├── airflow/        DAG import and structure tests
│   ├── fixtures/scenarios/   CSV inputs for six scenarios (late arrival, poison file, etc.)
│   └── conftest.py
├── data/
│   ├── raw/                 Three daily transaction CSVs (Nov 28–30, 2026)
│   ├── warehouse/           Delta tables: clean, gold, quarantine, manifest, execution log, reconciliation
│   ├── warehouse_scenarios/ Saved warehouse output for each test scenario
│   └── expected/            Expected outputs (README only)
├── contracts/transactions.odcs.yaml   Data contract for transactions
├── config/pipeline.yaml               Pipeline settings
├── scripts/
│   ├── e2e.sh, airflow_e2e.sh, run_scenarios.sh   Run full flows and scenarios
│   ├── generate_data.py                           Create sample data
│   ├── inspect_data.py, check_state.py            Inspect outputs and state
│   └── check_docs.py                              Validate docs
├── docs/
│   ├── DESIGN.md, PART2_ARCHITECTURE.md, CRITERIA.md, STUBS.md
│   └── evidence/   PROGRESS.md and about 24 gate run logs
├── .github/workflows/   ci.yml, deploy.yml
└── Root files           Dockerfile, docker-compose.yml, Makefile, pyproject.toml, README.md, .env examples, .gitignore, .dockerignore

## Assumptions
- 

## Other things to note
- We will do the bonus challenges last. Let's focus on getting in a robust data pipeline solution.