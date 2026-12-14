-- Usuário do exporter do Prometheus: só lê as tabelas de operação, sem acesso aos dados
-- de clientes e pedidos (dw e stg ficam de fora).
create user if not exists hub_monitor identified by "&hub_password";
alter user hub_monitor identified by "&hub_password";
grant create session to hub_monitor;

begin
    for t in (select owner, table_name from dba_tables
               where (owner = 'HUB_OPS' and table_name in ('PIPELINE_RUNS', 'DATA_QUALITY_RESULTS',
                      'REPORT_DELIVERIES', 'INTEGRATION_CALLS'))
                  or (owner = 'HUB_INT' and table_name in ('WEBHOOK_INBOX', 'DEAD_LETTER',
                      'FILE_LOG', 'FILE_QUARANTINE'))
                  or (owner = 'HUB_ANALYTICS' and table_name in ('RECONCILIATION_ISSUES',
                      'INVENTORY_EXPIRY'))
                  or (owner = 'HUB_AUDIT' and table_name = 'ERROR_LOG')) loop
        execute immediate 'grant select on ' || t.owner || '.' || t.table_name || ' to hub_monitor';
    end loop;
end;
/

grant select, insert, delete on hub_ops.integration_calls to hub_int;
