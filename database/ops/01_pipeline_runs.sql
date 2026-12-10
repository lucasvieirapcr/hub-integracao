-- Uma linha por execução de etapa (sync de API, arquivos, inbox, APIs públicas).
create table if not exists pipeline_runs (
    run_id           varchar2(36)   not null,
    pipeline         varchar2(60)   not null,
    step             varchar2(60)   not null,
    status           varchar2(20)   not null,
    started_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    finished_at      timestamp(6),
    rows_read        number(12)     default 0 not null,
    rows_written     number(12)     default 0 not null,
    rows_rejected    number(12)     default 0 not null,
    error            varchar2(4000),
    constraint pk_pipeline_runs primary key (run_id),
    constraint ck_pipeline_runs_status check (status in ('RUNNING', 'SUCCESS', 'FAILED'))
);

create index if not exists ix_pipeline_runs_started on pipeline_runs (pipeline, started_at);

comment on table pipeline_runs is 'Execuções das etapas do hub, com linhas lidas, gravadas e rejeitadas.';
