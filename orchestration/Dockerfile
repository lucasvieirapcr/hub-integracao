# Airflow com o pacote do hub instalado. As DAGs vêm do volume ./dags.
ARG AIRFLOW_VERSION=3.4.0
FROM apache/airflow:${AIRFLOW_VERSION}-python3.12

ARG AIRFLOW_VERSION
# volumes nomeados herdam o dono destas pastas (usuário airflow)
RUN mkdir -p /opt/airflow/auth /opt/airflow/cache
COPY --chown=airflow:root pyproject.toml README.md /opt/hub/
COPY --chown=airflow:root simulator /opt/hub/simulator
COPY --chown=airflow:root source_systems /opt/hub/source_systems
COPY --chown=airflow:root integrations /opt/hub/integrations
COPY --chown=airflow:root analytics /opt/hub/analytics
COPY --chown=airflow:root observability /opt/hub/observability

# Fixar a versão do Airflow evita que as dependências do hub troquem a dele.
# O pytest é só para o teste das DAGs (make test-dags).
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" /opt/hub "pytest>=8.3,<10"
