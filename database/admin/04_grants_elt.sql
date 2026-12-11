-- Permissões das cargas stg -> dw. Os packages são "authid definer": rodam com os
-- privilégios do dono, que precisam ser concedidos diretamente (role não vale em PL/SQL).

-- hub_stg lê o ERP e a raw
begin
    for t in (select owner, table_name from dba_tables
               where (owner = 'ERP' and table_name in ('CUSTOMERS', 'PRICE_TABLES', 'WAREHOUSES',
                      'PRODUCTS', 'LOTS', 'STOCK', 'ORDERS', 'ORDER_ITEMS', 'INVOICES'))
                  or owner = 'HUB_RAW') loop
        execute immediate 'grant select on ' || t.owner || '.' || t.table_name || ' to hub_stg';
    end loop;
end;
/

-- hub_dw lê a stg; hub_ops (qualidade) lê stg, dw e os pedidos do ERP
begin
    for t in (select owner, table_name from dba_tables where owner in ('HUB_STG', 'HUB_DW')) loop
        if t.owner = 'HUB_STG' then
            execute immediate 'grant select on hub_stg.' || t.table_name || ' to hub_dw';
        end if;
        execute immediate 'grant select on ' || t.owner || '.' || t.table_name || ' to hub_ops';
    end loop;
end;
/
grant select on erp.orders to hub_ops;

-- Linhagem e log de erros
grant insert on hub_audit.lineage to hub_stg;
grant insert on hub_audit.lineage to hub_dw;
grant execute on hub_audit.pkg_error_log to hub_stg;
grant execute on hub_audit.pkg_error_log to hub_dw;
grant execute on hub_audit.pkg_error_log to hub_ops;

-- hub_int (o processo Python) chama as cargas e lê os resultados para o status.
-- delete: só para o reset do ambiente local (integrations.cli reset).
begin
    for t in (select owner, table_name from dba_tables
               where owner in ('HUB_STG', 'HUB_DW')
                  or (owner = 'HUB_AUDIT' and table_name = 'LINEAGE')
                  or (owner = 'HUB_OPS' and table_name = 'DATA_QUALITY_RESULTS')) loop
        execute immediate 'grant select, delete on ' || t.owner || '.' || t.table_name || ' to hub_int';
    end loop;
end;
/
