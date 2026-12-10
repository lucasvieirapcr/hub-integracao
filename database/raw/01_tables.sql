-- Dados como chegaram. Uma linha por versão recebida: o mesmo source_id com o mesmo
-- payload_hash não entra duas vezes (índice único), uma versão nova entra.

create table if not exists b2b_products (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_b2b_products primary key (raw_id)
);

create unique index if not exists uq_b2b_products_version on b2b_products (source_id, payload_hash);
create index if not exists ix_b2b_products_batch on b2b_products (batch_id);

comment on table b2b_products is 'Catálogo da loja B2B (GET /v1/products).';

create table if not exists b2b_orders (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_b2b_orders primary key (raw_id)
);

create unique index if not exists uq_b2b_orders_version on b2b_orders (source_id, payload_hash);
create index if not exists ix_b2b_orders_batch on b2b_orders (batch_id);

comment on table b2b_orders is 'Pedidos da loja B2B com itens (GET /v1/orders).';

create table if not exists crm_customers (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_crm_customers primary key (raw_id)
);

create unique index if not exists uq_crm_customers_version on crm_customers (source_id, payload_hash);
create index if not exists ix_crm_customers_batch on crm_customers (batch_id);

comment on table crm_customers is 'Clientes do CRM, pela API e pelos webhooks customer.*.';

create table if not exists payments (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_payments primary key (raw_id)
);

create unique index if not exists uq_payments_version on payments (source_id, payload_hash);
create index if not exists ix_payments_batch on payments (batch_id);

comment on table payments is 'Pagamentos do gateway, pela API e pelos webhooks payment.*.';

create table if not exists supplier_prices (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_supplier_prices primary key (raw_id)
);

create unique index if not exists uq_supplier_prices_version on supplier_prices (source_id, payload_hash);
create index if not exists ix_supplier_prices_batch on supplier_prices (batch_id);

comment on table supplier_prices is 'Linhas válidas do CSV diário do fornecedor (SFTP).';

create table if not exists bcb_series (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_bcb_series primary key (raw_id)
);

create unique index if not exists uq_bcb_series_version on bcb_series (source_id, payload_hash);
create index if not exists ix_bcb_series_batch on bcb_series (batch_id);

comment on table bcb_series is 'Valores de séries do Banco Central (SGS).';

create table if not exists ibge_municipalities (
    raw_id             number generated always as identity,
    source_system      varchar2(30)   not null,
    source_id          varchar2(200)  not null,
    source_updated_at  timestamp(6),
    payload            json           not null,
    payload_hash       varchar2(64)   not null,
    batch_id           varchar2(36)   not null,
    ingested_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_ibge_municipalities primary key (raw_id)
);

create unique index if not exists uq_ibge_municipalities_version on ibge_municipalities (source_id, payload_hash);
create index if not exists ix_ibge_municipalities_batch on ibge_municipalities (batch_id);

comment on table ibge_municipalities is 'Municípios do IBGE (API de localidades).';

comment on column b2b_orders.source_updated_at is 'updated_at informado pela origem (UTC).';
comment on column b2b_orders.payload_hash is 'SHA-256 do JSON canônico (chaves ordenadas).';
comment on column b2b_orders.batch_id is 'Execução que gravou a linha (hub_ops.pipeline_runs.run_id).';
