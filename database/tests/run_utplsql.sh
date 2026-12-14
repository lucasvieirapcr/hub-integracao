#!/usr/bin/env bash
# Compila e roda os testes utPLSQL (ERP e cargas do hub). Sai com erro se algum falhar.
set -euo pipefail

: "${ERP_DB_PASSWORD:?defina ERP_DB_PASSWORD no .env}"
: "${HUB_DB_PASSWORD:?defina HUB_DB_PASSWORD no .env}"
DB_DIR="${HUB_DB_DIR:-/opt/hub/database}"
PDB="${ORACLE_PDB:-FREEPDB1}"
REPORT=/tmp/utplsql_report.txt

cd "$DB_DIR"

sqlplus -s -L / as sysdba <<SQL
whenever sqlerror exit failure
set feedback off
alter session set container = ${PDB};
grant select on hub_audit.error_log to erp;

-- Esquema só dos testes do hub, com o mínimo para montar cenários e conferir resultados.
create user if not exists hub_test identified by "${HUB_DB_PASSWORD}"
    default tablespace users quota unlimited on users;
alter user hub_test identified by "${HUB_DB_PASSWORD}";
grant db_developer_role to hub_test;
grant select, update, delete on erp.customers to hub_test;
grant select, insert, delete on erp.orders to hub_test;
grant select, delete on erp.warehouses to hub_test;
grant select, delete on erp.price_tables to hub_test;
begin
    for t in (select table_name from dba_tables where owner = 'HUB_RAW') loop
        execute immediate 'grant select, insert on hub_raw.' || t.table_name || ' to hub_test';
    end loop;
    for t in (select owner, table_name from dba_tables where owner in ('HUB_STG', 'HUB_DW')) loop
        execute immediate 'grant select on ' || t.owner || '.' || t.table_name || ' to hub_test';
    end loop;
end;
/
grant select on hub_audit.lineage to hub_test;
grant select on hub_ops.data_quality_results to hub_test;
grant execute on hub_stg.pkg_load_stg to hub_test;
grant execute on hub_dw.pkg_load_dw to hub_test;
grant execute on hub_ops.pkg_data_quality to hub_test;
-- analytics: os cenários são montados direto no dw
begin
    for t in (select table_name from dba_tables where owner = 'HUB_DW'
                 and table_name in ('FCT_ORDERS', 'FCT_ORDER_ITEMS', 'FCT_PAYMENTS',
                                    'DIM_PRODUCT', 'DIM_LOT', 'FCT_INVENTORY_DAILY')) loop
        execute immediate 'grant insert, update, delete on hub_dw.' || t.table_name || ' to hub_test';
    end loop;
    for t in (select table_name from dba_tables where owner = 'HUB_ANALYTICS') loop
        execute immediate 'grant select on hub_analytics.' || t.table_name || ' to hub_test';
    end loop;
end;
/
grant execute on hub_analytics.pkg_analytics to hub_test;
exit
SQL

sqlplus -s -L /nolog <<SQL | tee "$REPORT"
whenever sqlerror exit failure
connect erp/"${ERP_DB_PASSWORD}"@//localhost:1521/${PDB}
set define off feedback off sqlblanklines on serveroutput on size unlimited linesize 200
@tests/erp/test_fixtures.sql
@tests/erp/test_pkg_pricing.sql
@tests/erp/test_pkg_stock.sql
@tests/erp/test_pkg_order.sql

exec dbms_utility.compile_schema(schema => 'ERP', compile_all => false);

declare
    l_invalid pls_integer;
begin
    select count(*) into l_invalid from user_objects where status = 'INVALID';
    if l_invalid > 0 then
        raise_application_error(-20999, l_invalid || ' objeto(s) inválido(s) no esquema ERP');
    end if;
end;
/

exec ut.run('erp', ut_documentation_reporter(), a_color_console => false);

-- os testes do hub montam clientes do ERP com os mesmos fixtures
grant execute on test_fixtures to hub_test;

connect hub_test/"${HUB_DB_PASSWORD}"@//localhost:1521/${PDB}
set serveroutput on size unlimited
@tests/hub/test_elt.sql
@tests/hub/test_analytics.sql

declare
    l_invalid pls_integer;
begin
    select count(*) into l_invalid from user_objects where status = 'INVALID';
    if l_invalid > 0 then
        raise_application_error(-20999, l_invalid || ' objeto(s) inválido(s) no esquema HUB_TEST');
    end if;
end;
/

exec ut.run('hub_test', ut_documentation_reporter(), a_color_console => false);
exit
SQL

# Duas execuções (erp e hub_test): as duas precisam aparecer e nenhuma pode ter falha.
summaries=$(grep -Ec '[0-9]+ tests?, [0-9]+ failed, [0-9]+ errored' "$REPORT" || true)
if [[ "$summaries" == "2" ]] && ! grep -Eq '[1-9][0-9]* (failed|errored)' "$REPORT"; then
    echo "utPLSQL: todos os testes passaram."
else
    echo "utPLSQL: há testes falhando (veja o relatório acima)." >&2
    exit 1
fi
