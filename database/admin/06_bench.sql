-- Esquema do benchmark da Fase 4 (docs/otimizacao.md). Tablespace própria para que os
-- milhões de linhas de teste possam ser apagadas sem mexer no hub (ADR 0016).

declare
    l_dir varchar2(500);
    l_exists pls_integer;
begin
    select count(*) into l_exists from dba_tablespaces where tablespace_name = 'BENCH';
    if l_exists = 0 then
        -- mesma pasta dos arquivos de dados atuais (fica no volume do container)
        select substr(file_name, 1, instr(file_name, '/', -1))
          into l_dir
          from dba_data_files
         where tablespace_name = 'USERS'
         fetch first 1 row only;
        execute immediate 'create bigfile tablespace bench datafile ''' || l_dir
            || 'bench01.dbf'' size 100m autoextend on next 256m maxsize 8g';
    end if;
end;
/

create user if not exists hub_bench identified by "&hub_password"
    default tablespace bench quota unlimited on bench;
alter user hub_bench identified by "&hub_password";
grant db_developer_role to hub_bench;
-- o medidor lê planos (DBMS_XPLAN) e esperas (V$SESSION_EVENT) da própria sessão
grant select_catalog_role to hub_bench;
grant execute on dbms_flashback to hub_bench;
