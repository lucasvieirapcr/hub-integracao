-- Linhagem por execução: quantas linhas de cada lote de origem cada carga gravou em cada
-- tabela. Junto com as colunas source_batch_id/load_run_id das tabelas, permite ir de um
-- número do dw até a execução da raw (hub_ops.pipeline_runs) que trouxe o dado.
create table if not exists lineage (
    lineage_id       number generated always as identity,
    run_id           varchar2(36)   not null,
    layer            varchar2(10)   not null,
    target_table     varchar2(60)   not null,
    source_system    varchar2(30)   not null,
    source_table     varchar2(60)   not null,
    source_batch_id  varchar2(36)   not null,
    rows_written     number(12)     not null,
    recorded_at      timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_lineage primary key (lineage_id),
    constraint ck_lineage_layer check (layer in ('STG', 'DW'))
);

create index if not exists ix_lineage_run on lineage (run_id);
create index if not exists ix_lineage_batch on lineage (source_batch_id);

comment on table lineage is 'Qual lote de origem gerou quantas linhas em cada tabela, por execução.';
