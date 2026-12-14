-- Esquema das rotinas analíticas (Fase 5): fechamento diário, conciliação e validade.
-- Só lê o dw; o processo Python (hub_int) chama o package e lê as tabelas para o relatório.

create user if not exists hub_analytics identified by "&hub_password"
    default tablespace users quota unlimited on users;
alter user hub_analytics identified by "&hub_password";
grant db_developer_role to hub_analytics;

-- Packages "authid definer" precisam de grants diretos (role não vale dentro do PL/SQL).
begin
    for t in (select table_name from dba_tables where owner = 'HUB_DW') loop
        execute immediate 'grant select on hub_dw.' || t.table_name || ' to hub_analytics';
    end loop;
end;
/
grant execute on hub_audit.pkg_error_log to hub_analytics;
