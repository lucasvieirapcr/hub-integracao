-- O processo de integração conecta como hub_int e grava nas camadas raw e ops.
begin
    for t in (select table_name from dba_tables where owner = 'HUB_RAW') loop
        execute immediate 'grant select, insert on hub_raw.' || t.table_name || ' to hub_int';
    end loop;
end;
/
grant select, insert, update on hub_ops.pipeline_runs to hub_int;
