-- Camada curada para IA e análise (Fase 6). hub_ai_ready é dono das visões e da busca por
-- vetores; hub_ai_reader só lê as visões e chama a busca. Ver docs/adr/0025.

create user if not exists hub_ai_ready identified by "&hub_password"
    default tablespace users quota unlimited on users;
alter user hub_ai_ready identified by "&hub_password";
grant db_developer_role to hub_ai_ready;
-- O modelo ONNX de embeddings vira um objeto do esquema (mining model).
grant create mining model to hub_ai_ready;

create user if not exists hub_ai_reader identified by "&hub_password";
alter user hub_ai_reader identified by "&hub_password";
grant create session to hub_ai_reader;

-- "with grant option": o dono da visão só pode liberá-la para outro usuário se puder
-- repassar o acesso às tabelas que ela lê.
begin
    for t in (select owner, table_name from dba_tables
               where owner in ('HUB_DW', 'HUB_ANALYTICS')
                  or (owner = 'HUB_STG' and table_name in ('STG_ORDERS', 'STG_B2B_ORDERS'))
                  or (owner = 'HUB_OPS' and table_name = 'PIPELINE_RUNS')) loop
        execute immediate 'grant select on ' || t.owner || '.' || t.table_name
                          || ' to hub_ai_ready with grant option';
    end loop;
end;
/

-- Pasta do container onde fica o modelo ONNX baixado (make ai-model).
create or replace directory hub_models as '/opt/hub/models';
grant read on directory hub_models to hub_ai_ready;
