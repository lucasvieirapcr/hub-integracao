-- Controle das integrações: inbox de webhooks, estado das entidades, marcas d'água,
-- arquivos lidos, quarentena e dead letter.

create table if not exists webhook_inbox (
    inbox_id         number generated always as identity,
    source           varchar2(30)   not null,
    event_id         varchar2(100)  not null,
    event_type       varchar2(60)   not null,
    payload          json           not null,
    signature_ts     number(12)     not null,
    received_at      timestamp(6)   default sys_extract_utc(systimestamp) not null,
    duplicate_count  number(6)      default 0 not null,
    status           varchar2(20)   default 'PENDING' not null,
    attempts         number(3)      default 0 not null,
    processed_at     timestamp(6),
    last_error       varchar2(4000),
    constraint pk_webhook_inbox primary key (inbox_id),
    constraint uq_webhook_inbox_event unique (source, event_id),
    constraint ck_webhook_inbox_status
        check (status in ('PENDING', 'PROCESSED', 'STALE', 'DEAD'))
);

create index if not exists ix_webhook_inbox_pending on webhook_inbox (status, received_at);

comment on table webhook_inbox is 'Eventos recebidos pelo receptor de webhooks. Gravados antes de responder 200; processados depois.';
comment on column webhook_inbox.duplicate_count is 'Quantas vezes o mesmo event_id chegou de novo (ignorado).';
comment on column webhook_inbox.status is 'PENDING aguardando; PROCESSED aplicado; STALE mais antigo que o estado atual; DEAD foi para a dead letter.';

create table if not exists entity_state (
    source           varchar2(30)   not null,
    entity_id        varchar2(100)  not null,
    last_event_id    varchar2(100)  not null,
    last_occurred_at timestamp(6)   not null,
    snapshot         json           not null,
    updated_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_entity_state primary key (source, entity_id)
);

comment on table entity_state is 'Último estado conhecido de cada cliente/pagamento vindo de webhook. Evento mais antigo não sobrescreve.';

create table if not exists sync_state (
    source           varchar2(30)   not null,
    entity           varchar2(30)   not null,
    watermark        timestamp(6),
    last_run_id      varchar2(36),
    updated_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_sync_state primary key (source, entity)
);

comment on table sync_state is 'Marca d''água das cargas incrementais por API (maior updated_at já lido).';

create table if not exists file_log (
    file_id          number generated always as identity,
    file_name        varchar2(200)  not null,
    file_sha256      varchar2(64)   not null,
    encoding         varchar2(20),
    status           varchar2(20)   not null,
    rows_read        number(10)     default 0 not null,
    rows_loaded      number(10)     default 0 not null,
    rows_quarantined number(10)     default 0 not null,
    batch_id         varchar2(36)   not null,
    detail           varchar2(4000),
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_file_log primary key (file_id),
    constraint uq_file_log_content unique (file_name, file_sha256),
    constraint ck_file_log_status check (status in ('LOADED', 'REJECTED'))
);

comment on table file_log is 'Arquivos do fornecedor já lidos. O mesmo nome com o mesmo conteúdo não é lido de novo.';

create table if not exists file_quarantine (
    quarantine_id    number generated always as identity,
    file_name        varchar2(200)  not null,
    file_sha256      varchar2(64)   not null,
    line_number      number(10)     not null,
    raw_line         varchar2(4000),
    reason           varchar2(200)  not null,
    batch_id         varchar2(36)   not null,
    created_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_file_quarantine primary key (quarantine_id),
    constraint uq_file_quarantine_line unique (file_sha256, line_number)
);

comment on table file_quarantine is 'Linhas recusadas dos arquivos do fornecedor, com o motivo. A carga do resto do arquivo continua.';

create table if not exists dead_letter (
    dead_letter_id   number generated always as identity,
    source           varchar2(30)   not null,
    kind             varchar2(30)   not null,
    reference        varchar2(200)  not null,
    payload          clob,
    error            varchar2(4000) not null,
    attempts         number(3)      default 1 not null,
    created_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    reprocessed_at   timestamp(6),
    constraint pk_dead_letter primary key (dead_letter_id),
    constraint ck_dead_letter_kind check (kind in ('webhook', 'api', 'file'))
);

create index if not exists ix_dead_letter_open on dead_letter (reprocessed_at, created_at);

comment on table dead_letter is 'Itens que falharam depois de todas as tentativas. Reprocessamento manual (reprocessed_at).';
