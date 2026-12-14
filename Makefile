# Receitas compatíveis com o cmd do Windows (sem grep/read).

ifeq ($(OS),Windows_NT)
  BOOTSTRAP_PY ?= py -3.12
  PYTHON := .venv/Scripts/python.exe
else
  BOOTSTRAP_PY ?= python3.12
  PYTHON := .venv/bin/python
endif

COMPOSE := docker compose
DAYS ?= 1
PROFILE ?=
PROFILE_ARG := $(if $(PROFILE),--profile $(PROFILE),)

# CHAOS=demo usa o simulator/chaos.demo.yaml (todas as falhas ligadas) nas APIs e no simulador.
CHAOS ?=
CHAOS_FILE := $(if $(filter demo,$(CHAOS)),simulator/chaos.demo.yaml,simulator/chaos.yaml)
export CHAOS_FILE
export CHAOS_CONFIG_PATH := $(CHAOS_FILE)

.DEFAULT_GOAL := help
.PHONY: help install env up down ps logs db-setup utplsql test-plsql seed simulate \
        lint format typecheck test test-integration clean-volumes \
        sync ingest-files process-inbox public-apis integrate supplier-file hub-status reset-hub \
        elt dq analytics report observability-up observability-down test-alerts dashboards chaos-eval dictionary lineage ai-model-download ai-model ai-embed ai-search ai-eval airflow-up airflow-down airflow-password test-dags benchmark-data benchmark

help: ## Lista os comandos disponíveis
	@$(BOOTSTRAP_PY) scripts/make_tools.py help

install: ## Cria o .venv (Python 3.12) e instala dependências de desenvolvimento
	$(BOOTSTRAP_PY) -m venv .venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e ".[dev]"

env: ## Cria/atualiza o .env com segredos aleatórios locais (não sobrescreve valores)
	$(PYTHON) scripts/init_env.py

up: ## Sobe Oracle, SFTP e APIs e espera todos ficarem saudáveis
	$(COMPOSE) up -d --build --wait --wait-timeout 900

down: ## Para os containers (os dados ficam nos volumes)
	$(COMPOSE) down

ps: ## Estado dos containers
	$(COMPOSE) ps

logs: ## Acompanha os logs (Ctrl+C para sair)
	$(COMPOSE) logs -f --tail 100

db-setup: ## Cria/atualiza usuários, tabelas e packages no Oracle (idempotente)
	$(COMPOSE) exec -T oracle bash /opt/hub/database/setup.sh

utplsql: ## Baixa (com verificação SHA-256) e instala o utPLSQL no Oracle
	$(PYTHON) scripts/fetch_utplsql.py
	$(COMPOSE) cp .cache/utPLSQL oracle:/tmp/
	$(COMPOSE) exec -T oracle bash /opt/hub/database/tests/install_utplsql.sh

test-plsql: utplsql ## Roda os testes utPLSQL (ERP e cargas do hub)
	$(COMPOSE) exec -T oracle bash /opt/hub/database/tests/run_utplsql.sh

airflow-up: ## Sobe o Airflow (perfil airflow) em http://localhost:8080
	$(COMPOSE) --profile airflow up -d --build --wait --wait-timeout 600

airflow-down: ## Para só os containers do Airflow
	$(COMPOSE) --profile airflow stop airflow-apiserver airflow-scheduler airflow-dag-processor airflow-postgres

test-dags: ## Carrega as DAGs na imagem do Airflow e confere a estrutura
	$(COMPOSE) --profile airflow build airflow-scheduler
	$(COMPOSE) --profile airflow run --rm --no-deps -v ./tests:/opt/hub/tests:ro -v ./dags:/opt/hub/dags:ro -e AIRFLOW__DATABASE__SQL_ALCHEMY_CONN=sqlite:////tmp/airflow.db airflow-scheduler python -m pytest -p no:cacheprovider /opt/hub/tests/dags -q

airflow-password: ## Senha do usuário admin do Airflow (gerada na primeira subida)
	$(COMPOSE) --profile airflow exec -T airflow-apiserver cat /opt/airflow/auth/passwords.json

seed: db-setup ## Carga histórica do ERP, das APIs e do SFTP (PROFILE=dev|test|benchmark)
	$(PYTHON) -m simulator.cli $(PROFILE_ARG) seed

simulate: ## Simula os próximos dias de operação (DAYS=1)
	$(PYTHON) -m simulator.cli $(PROFILE_ARG) simulate --days $(DAYS)

sync: ## Carga incremental das APIs para a raw (SINCE=2026-01-01 para backfill)
	$(PYTHON) -m integrations.cli sync $(if $(SINCE),--since $(SINCE),)

ingest-files: ## Lê os arquivos novos do fornecedor no SFTP
	$(PYTHON) -m integrations.cli ingest-files

process-inbox: ## Processa os webhooks pendentes da inbox
	$(PYTHON) -m integrations.cli process-inbox

public-apis: ## Séries do Banco Central e municípios do IBGE (com cache)
	$(PYTHON) -m integrations.cli public-apis

integrate: ## Roda todas as integrações em sequência
	$(PYTHON) -m integrations.cli run-all

elt: ## Carrega stg e dw e roda a qualidade (backfill: FROM=2026-11-01 TO=2026-11-07)
	$(PYTHON) -m integrations.cli elt $(if $(FROM),--from $(FROM) --to $(TO),)

dq: ## Só as regras de qualidade de dados
	$(PYTHON) -m integrations.cli dq

supplier-file: ## Envia o arquivo do fornecedor de um dia, mesmo atrasado (DATE=2026-11-05)
	$(PYTHON) -m simulator.cli $(PROFILE_ARG) supplier-file --date $(DATE) --force

hub-status: ## Resumo do hub: raw, inbox, arquivos, quarentena, dead letter e execuções
	$(PYTHON) -m integrations.cli status

reset-hub: ## APAGA os dados do hub (raw, inbox, marcas d'água, stg, dw). YES=1 pula a confirmação.
	@$(BOOTSTRAP_PY) scripts/make_tools.py confirm "Isto apaga todos os dados do hub (hub_raw, hub_int, hub_stg, hub_dw, hub_ops)."
	$(PYTHON) -m integrations.cli reset --yes

analytics: ## Fechamento diário, conciliação e validade (FROM/TO opcionais)
	$(PYTHON) -m analytics run $(if $(FROM),--from $(FROM)) $(if $(TO),--to $(TO))

report: ## Envia o relatório gerencial do dia ao Mailpit (http://localhost:8025). FORCE=1 reenvia
	$(PYTHON) -m analytics report $(if $(DATE),--date $(DATE)) $(if $(FORCE),--force)

observability-up: ## Sobe exporter, Prometheus, Alertmanager e Grafana (http://localhost:3000)
	$(COMPOSE) --profile observability up -d --build --wait --wait-timeout 300

observability-down: ## Para só os containers de observabilidade
	$(COMPOSE) --profile observability stop hub-exporter prometheus alertmanager grafana

dashboards: ## Regera os painéis do Grafana (observability/dashboards/*.json)
	$(PYTHON) -m observability.build_dashboards

test-alerts: ## Testa as regras de alerta (promtool) e a configuração do Alertmanager
	docker run --rm --entrypoint promtool -v "$(CURDIR)/observability/prometheus:/rules:ro" -w /rules prom/prometheus:v3.5.0 test rules alerts_test.yml
	docker run --rm --entrypoint amtool -v "$(CURDIR)/observability/alertmanager:/am:ro" prom/alertmanager:v0.28.1 check-config /am/alertmanager.yml

chaos-eval: ## Liga todas as falhas, simula DAYS dias (padrão 3), roda o hub e mede a detecção (docs/avaliacao_caos.md)
	CHAOS_FILE=simulator/chaos.eval.yaml $(COMPOSE) up -d --wait b2b-store crm payments
	CHAOS_CONFIG_PATH=simulator/chaos.eval.yaml $(PYTHON) -m observability.chaos_eval --days $(or $(DAYS),3); \
	status=$$?; $(COMPOSE) up -d --wait b2b-store crm payments; exit $$status

# Modelo de embeddings pré-pronto da Oracle (all-MiniLM-L12-v2 em ONNX, Apache 2.0, ~117 MB).
AI_MODEL_URL := https://adwc4pm.objectstorage.us-ashburn-1.oci.customer-oci.com/p/TtH6hL2y25EypZ0-rrczRZ1aXp7v1ONbRBfCiT-BDBN8WLKQ3lgyW6RxCfIFLdA6/n/adwc4pm/b/OML-ai-models/o/all_MiniLM_L12_v2_augmented.zip

dictionary: ## Gera docs/data_dictionary.md a partir dos comentários do banco
	$(PYTHON) -m ai_ready dictionary

lineage: ## De onde veio o valor vendido (DATE=2026-11-12 CHANNEL=B2B)
	$(PYTHON) -m ai_ready lineage --date $(DATE) --channel $(or $(CHANNEL),B2B)

ai-model-download: ## Baixa o modelo ONNX de embeddings (~117 MB) para data/models
	mkdir -p data/models
	curl -sSf -o data/models/all_MiniLM_L12_v2_augmented.zip "$(AI_MODEL_URL)"
	cd data/models && unzip -o -q all_MiniLM_L12_v2_augmented.zip

ai-model: ## Carrega o modelo ONNX no Oracle (FORCE=1 recarrega)
	$(PYTHON) -m ai_ready load-model $(if $(FORCE),--force,)

ai-embed: ## Calcula os vetores das descrições de produtos
	$(PYTHON) -m ai_ready embed

ai-search: ## Busca produtos parecidos: make ai-search Q="remédio para dor de cabeça"
	$(PYTHON) -m ai_ready search "$(Q)"

ai-eval: ## Mede o acerto da busca em perguntas conhecidas (docs/avaliacao_busca.md)
	$(PYTHON) -m ai_ready eval

lint: ## ruff (lint + formatação) e mypy
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
	$(PYTHON) -m mypy simulator source_systems integrations benchmark analytics observability ai_ready scripts

format: ## Formata o código com ruff
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m ruff format .

typecheck: ## Só o mypy
	$(PYTHON) -m mypy simulator source_systems integrations benchmark analytics observability ai_ready scripts

test: ## Testes unitários (pytest)
	$(PYTHON) -m pytest

test-integration: ## Testes contra os containers (ZERA o ERP e o hub_bench pequeno para o perfil test)
	$(PYTHON) -m pytest -m integration --integration

benchmark-data: ## Gera a origem do benchmark no esquema hub_bench (PROFILE=benchmark, ~2,3 mi de pedidos)
	$(PYTHON) -m benchmark generate --profile $(or $(PROFILE),benchmark)

benchmark: ## Mede as versões da carga do dw (docs/otimizacao.md); rode benchmark-data antes
	$(PYTHON) -m benchmark run
	$(PYTHON) -m benchmark api
	$(PYTHON) -m benchmark chart

clean-volumes: ## APAGA todos os dados locais (banco, SFTP, APIs). Pede confirmação.
	@$(BOOTSTRAP_PY) scripts/make_tools.py confirm "Isto apaga TODOS os volumes do projeto." && $(COMPOSE) down -v
