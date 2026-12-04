FROM apache/airflow:3.3.0

ARG AIRFLOW_VERSION=3.3.0
ARG PYTHON_VERSION=3.13
ARG CONSTRAINT_URL="https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

USER airflow

COPY requirements.txt /requirements.txt
RUN pip install --no-cache-dir \
    "apache-airflow==${AIRFLOW_VERSION}" \
    -r /requirements.txt \
    --constraint "${CONSTRAINT_URL}"

# Application code is mounted at /opt/airflow/src and added via PYTHONPATH.
