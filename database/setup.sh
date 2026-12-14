#!/usr/bin/env bash
# Cria/atualiza usuários, tabelas e packages. Roda dentro do container (make db-setup).
set -euo pipefail

: "${ERP_DB_PASSWORD:?defina ERP_DB_PASSWORD no .env}"
: "${HUB_DB_PASSWORD:?defina HUB_DB_PASSWORD no .env}"
DB_DIR="${HUB_DB_DIR:-/opt/hub/database}"
PDB="${ORACLE_PDB:-FREEPDB1}"

cd "$DB_DIR"

sqlplus -s -L / as sysdba <<SQL
whenever sqlerror exit failure rollback
whenever oserror exit failure
set define on verify off feedback off sqlblanklines on serveroutput on
alter session set container = ${PDB};

define erp_password = "${ERP_DB_PASSWORD}"
define hub_password = "${HUB_DB_PASSWORD}"

prompt == Usuários e esquemas
@admin/01_users.sql

prompt == hub_audit: log de erros
alter session set current_schema = hub_audit;
@audit/01_error_log.sql
@audit/02_pkg_error_log.sql

alter session set current_schema = sys;
@admin/02_grants.sql

prompt == erp: tabelas e packages
alter session set current_schema = erp;
@erp/01_tables.sql
@erp/02_pkg_admin.sql
@erp/03_pkg_pricing.sql
@erp/04_pkg_stock.sql
@erp/05_pkg_order.sql

prompt == hub_raw, hub_int e hub_ops: integrações
alter session set current_schema = hub_raw;
@raw/01_tables.sql
alter session set current_schema = hub_int;
@int/01_tables.sql
alter session set current_schema = hub_ops;
@ops/01_pipeline_runs.sql

alter session set current_schema = sys;
@admin/03_grants_hub.sql

prompt == hub_stg, hub_dw, linhagem e qualidade: tabelas
alter session set current_schema = hub_stg;
@stg/01_tables.sql
alter session set current_schema = hub_dw;
@dw/01_tables.sql
alter session set current_schema = hub_audit;
@audit/03_lineage.sql
alter session set current_schema = hub_ops;
@ops/02_data_quality.sql

alter session set current_schema = sys;
@admin/04_grants_elt.sql

prompt == hub_stg, hub_dw e hub_ops: views e packages de carga
alter session set current_schema = hub_stg;
@stg/02_pkg_load_stg.sql
alter session set current_schema = hub_dw;
@dw/02_views.sql
@dw/03_pkg_load_dw.sql
@dw/04_comments.sql
alter session set current_schema = hub_ops;
@ops/03_pkg_data_quality.sql

alter session set current_schema = sys;
@admin/05_grants_elt_packages.sql

prompt == hub_analytics: rotinas analíticas e envio do relatório
@admin/07_analytics.sql
alter session set current_schema = hub_analytics;
@analytics/01_tables.sql
@analytics/02_pkg_analytics.sql
@analytics/03_comments.sql
alter session set current_schema = hub_ops;
@ops/04_report_deliveries.sql
alter session set current_schema = sys;
@admin/08_grants_analytics.sql

prompt == hub_monitor: leitura para o exporter do Prometheus
alter session set current_schema = hub_ops;
@ops/05_integration_calls.sql
alter session set current_schema = sys;
@admin/09_monitor.sql

prompt == hub_ai_ready: camada curada, dicionário, linhagem e busca por vetores
@admin/10_ai_ready.sql
alter session set current_schema = hub_ai_ready;
@ai_ready/01_views.sql
@ai_ready/02_product_search.sql
alter session set current_schema = sys;
@admin/11_grants_ai_ready.sql

prompt == hub_bench: benchmark da Fase 4
@admin/06_bench.sql
alter session set current_schema = hub_bench;
@bench/01_tables.sql
@bench/02_pkg_bench.sql
alter session set current_schema = sys;

prompt == Verificando compilação
exec dbms_utility.compile_schema(schema => 'ERP', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_STG', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_DW', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_OPS', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_ANALYTICS', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_BENCH', compile_all => false);
exec dbms_utility.compile_schema(schema => 'HUB_AI_READY', compile_all => false);
@admin/99_check_compilation.sql
prompt == Setup concluído
exit
SQL
