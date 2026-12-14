-- Chamadas HTTP de cada execução, agrupadas por código de resposta (0 = erro de conexão).
-- Alimenta o painel de integrações: volume, latência, 429 e falhas por origem.
create table if not exists integration_calls (
    call_id      number generated always as identity,
    run_id       varchar2(36)   not null,
    source       varchar2(30)   not null,
    status_code  number(3)      not null,
    calls        number(10)     not null,
    total_ms     number(14, 1)  not null,
    max_ms       number(12, 1)  not null,
    recorded_at  timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_integration_calls primary key (call_id)
);

create index if not exists ix_integration_calls_time on integration_calls (recorded_at, source);

comment on table integration_calls is 'Chamadas HTTP por execução e código de resposta, com latência somada e máxima.';
comment on column integration_calls.status_code is 'Código HTTP; 0 quando a conexão falhou antes da resposta.';
