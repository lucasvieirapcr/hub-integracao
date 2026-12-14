-- Depois das tabelas e do package de analytics: hub_int roda as rotinas e lê os
-- resultados para o relatório; hub_ops (qualidade) lê as divergências abertas.
begin
    for t in (select table_name from dba_tables where owner = 'HUB_ANALYTICS') loop
        execute immediate 'grant select, delete on hub_analytics.' || t.table_name || ' to hub_int';
        execute immediate 'grant select on hub_analytics.' || t.table_name || ' to hub_ops';
    end loop;
end;
/
grant execute on hub_analytics.pkg_analytics to hub_int;
grant select, insert, update, delete on hub_ops.report_deliveries to hub_int;
