-- Resultado de cada regra de qualidade em cada execução.
create table if not exists data_quality_results (
    result_id       number generated always as identity,
    run_id          varchar2(36)   not null,
    rule_name       varchar2(60)   not null,
    table_name      varchar2(60)   not null,
    severity        varchar2(10)   not null,
    status          varchar2(10)   not null,
    observed_value  number         not null,
    threshold       number         not null,
    description     varchar2(400)  not null,
    checked_at      timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_data_quality_results primary key (result_id),
    constraint ck_dq_severity check (severity in ('CRITICAL', 'WARNING')),
    constraint ck_dq_status check (status in ('PASS', 'FAIL'))
);

create index if not exists ix_dq_results_run on data_quality_results (run_id);
create index if not exists ix_dq_results_rule on data_quality_results (rule_name, checked_at);

comment on table data_quality_results is 'Regras de qualidade: passa quando observed_value <= threshold.';
