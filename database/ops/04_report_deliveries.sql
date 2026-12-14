-- Uma linha por relatório gerencial do dia: quando saiu, por qual canal e se cumpriu o
-- prazo (SLA). Reenviar o mesmo dia atualiza a linha em vez de criar outra.
create table if not exists report_deliveries (
    report_name    varchar2(60)    not null,
    report_date    date            not null,
    run_id         varchar2(36)    not null,
    status         varchar2(10)    not null,
    channels       varchar2(200),
    recipients     number(4)       default 0 not null,
    deadline_at    timestamp(6)    not null,
    sent_at        timestamp(6),
    sla_met        char(1),
    attempts       number(4)       default 1 not null,
    error          varchar2(4000),
    updated_at     timestamp(6)    default sys_extract_utc(systimestamp) not null,
    constraint pk_report_deliveries primary key (report_name, report_date),
    constraint ck_report_deliveries_status check (status in ('SENT', 'FAILED')),
    constraint ck_report_deliveries_sla check (sla_met in ('Y', 'N'))
);

comment on table report_deliveries is 'Envio do relatório gerencial por dia, com prazo e cumprimento do SLA.';
comment on column report_deliveries.deadline_at is 'Prazo do envio em UTC (7h de Brasília = 10h UTC).';
comment on column report_deliveries.sla_met is 'Y quando sent_at <= deadline_at. Nulo enquanto não saiu.';
