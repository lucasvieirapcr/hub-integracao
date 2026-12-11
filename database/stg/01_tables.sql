-- Camada stg: dados limpos, tipados e sem duplicados (uma linha por chave de negócio).
-- Colunas de linhagem em todas as tabelas:
--   source_system   origem (erp, b2b_store_api, crm_webhook...)
--   source_batch_id lote de origem: batch_id da raw ou, para o ERP, a execução que leu
--   load_run_id     execução da stg que gravou a versão atual da linha
--   row_hash        hash das colunas de negócio; só atualiza quando muda de verdade

create table if not exists load_watermarks (
    source_name      varchar2(60)   not null,
    last_raw_id      number,
    last_changed_at  timestamp(6),
    last_run_id      varchar2(36),
    updated_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_load_watermarks primary key (source_name)
);

comment on table load_watermarks is 'Até onde cada carga da stg já leu: raw_id (raw) ou data de alteração (ERP).';

create table if not exists stg_rejects (
    reject_id      number generated always as identity,
    run_id         varchar2(36)   not null,
    source_table   varchar2(60)   not null,
    raw_id         number         not null,
    error_code     number,
    error_message  varchar2(4000),
    rejected_at    timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_stg_rejects primary key (reject_id)
);

create index if not exists ix_stg_rejects_run on stg_rejects (run_id);

comment on table stg_rejects is 'Linhas da raw que não puderam ser convertidas (FORALL ... SAVE EXCEPTIONS).';

create table if not exists stg_municipalities (
    ibge_code        number(7)      not null,
    name             varchar2(100)  not null,
    state            char(2)        not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash         raw(32)        not null,
    constraint pk_stg_municipalities primary key (ibge_code)
);

create table if not exists stg_customers (
    customer_code     varchar2(20)   not null,
    erp_customer_id   number(10),
    legal_name        varchar2(200)  not null,
    trade_name        varchar2(120)  not null,
    cnpj              char(14),
    customer_type     varchar2(10)   not null,
    city_ibge_code    number(7)      not null,
    state             char(2)        not null,
    segment           varchar2(5),
    contact_name      varchar2(120),
    email             varchar2(200),
    phone             varchar2(40),
    price_table_name  varchar2(100),
    warehouse_code    varchar2(10),
    credit_limit      number(14, 2),
    is_active         char(1)        default 'Y' not null,
    is_erp_customer   char(1)        default 'N' not null,
    erp_updated_at    timestamp(6),
    crm_updated_at    timestamp(6),
    source_system     varchar2(30)   not null,
    source_batch_id   varchar2(36)   not null,
    load_run_id       varchar2(36)   not null,
    loaded_at         timestamp(6)   default sys_extract_utc(systimestamp) not null,
    erp_row_hash      raw(32),
    crm_row_hash      raw(32),
    constraint pk_stg_customers primary key (customer_code)
);

create index if not exists ix_stg_customers_loaded on stg_customers (loaded_at);

comment on table stg_customers is 'Cliente unificado: cadastro comercial do CRM + condições comerciais do ERP.';
comment on column stg_customers.erp_row_hash is 'Hash das colunas que vêm do ERP; a do CRM fica em crm_row_hash.';
comment on column stg_customers.is_erp_customer is 'N = existe só no CRM (cliente novo ainda sem cadastro no ERP).';

create table if not exists stg_products (
    product_code           varchar2(20)   not null,
    erp_product_id         number(10)     not null,
    description            varchar2(300)  not null,
    category               varchar2(40)   not null,
    active_ingredient      varchar2(100)  not null,
    manufacturer           varchar2(100)  not null,
    pack_size              number(6)      not null,
    requires_prescription  char(1)        not null,
    list_price             number(12, 2)  not null,
    b2b_unit_price         number(12, 2),
    is_active              char(1)        not null,
    erp_updated_at         timestamp(6)   not null,
    b2b_updated_at         timestamp(6),
    source_system          varchar2(30)   not null,
    source_batch_id        varchar2(36)   not null,
    load_run_id            varchar2(36)   not null,
    loaded_at              timestamp(6)   default sys_extract_utc(systimestamp) not null,
    erp_row_hash           raw(32)        not null,
    b2b_row_hash           raw(32),
    constraint pk_stg_products primary key (product_code)
);

create index if not exists ix_stg_products_loaded on stg_products (loaded_at);

create table if not exists stg_lots (
    lot_id           number(10)     not null,
    product_code     varchar2(20)   not null,
    lot_number       varchar2(30)   not null,
    manufactured_on  date           not null,
    expires_on       date           not null,
    erp_created_at   timestamp(6)   not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash         raw(32)        not null,
    constraint pk_stg_lots primary key (lot_id)
);

create index if not exists ix_stg_lots_loaded on stg_lots (loaded_at);

create table if not exists stg_stock (
    warehouse_code   varchar2(10)   not null,
    lot_id           number(10)     not null,
    qty_on_hand      number(12)     not null,
    qty_reserved     number(12)     not null,
    erp_updated_at   timestamp(6)   not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash         raw(32)        not null,
    constraint pk_stg_stock primary key (warehouse_code, lot_id)
);

comment on table stg_stock is 'Posição atual de estoque por depósito e lote (foto do ERP).';

create table if not exists stg_orders (
    order_id            number(12)     not null,
    customer_code       varchar2(20)   not null,
    warehouse_code      varchar2(10)   not null,
    channel             varchar2(10)   not null,
    external_order_ref  varchar2(40),
    order_date          date           not null,
    status              varchar2(10)   not null,
    total_amount        number(14, 2)  not null,
    invoice_number      number(10),
    invoiced_at         timestamp(6),
    erp_created_at      timestamp(6)   not null,
    erp_updated_at      timestamp(6)   not null,
    source_system       varchar2(30)   not null,
    source_batch_id     varchar2(36)   not null,
    load_run_id         varchar2(36)   not null,
    loaded_at           timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash            raw(32)        not null,
    constraint pk_stg_orders primary key (order_id)
);

create index if not exists ix_stg_orders_loaded on stg_orders (loaded_at);
create index if not exists ix_stg_orders_external_ref on stg_orders (external_order_ref);
create index if not exists ix_stg_orders_order_date on stg_orders (order_date);

create table if not exists stg_order_items (
    order_id         number(12)     not null,
    line_number      number(4)      not null,
    product_code     varchar2(20)   not null,
    quantity         number(10)     not null,
    unit_price       number(12, 2)  not null,
    line_amount      number(14, 2)  not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash         raw(32)        not null,
    constraint pk_stg_order_items primary key (order_id, line_number)
);

create index if not exists ix_stg_order_items_loaded on stg_order_items (loaded_at);

create table if not exists stg_b2b_orders (
    order_ref          varchar2(40)   not null,
    customer_code      varchar2(20)   not null,
    status             varchar2(10)   not null,
    payment_method     varchar2(10)   not null,
    total_amount       number(14, 2)  not null,
    item_count         number(4)      not null,
    created_at         timestamp(6)   not null,
    source_updated_at  timestamp(6)   not null,
    source_raw_id      number         not null,
    source_system      varchar2(30)   not null,
    source_batch_id    varchar2(36)   not null,
    load_run_id        varchar2(36)   not null,
    loaded_at          timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash           raw(32)        not null,
    constraint pk_stg_b2b_orders primary key (order_ref)
);

comment on table stg_b2b_orders is 'Pedidos da loja B2B (última versão). Os pagos devem existir no ERP (orders.external_order_ref).';

create table if not exists stg_payments (
    payment_id         varchar2(40)   not null,
    order_ref          varchar2(40)   not null,
    amount             number(14, 2)  not null,
    method             varchar2(10)   not null,
    status             varchar2(10)   not null,
    created_at         timestamp(6)   not null,
    approved_at        timestamp(6),
    declined_at        timestamp(6),
    refunded_at        timestamp(6),
    source_updated_at  timestamp(6)   not null,
    source_raw_id      number         not null,
    source_system      varchar2(30)   not null,
    source_batch_id    varchar2(36)   not null,
    load_run_id        varchar2(36)   not null,
    loaded_at          timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash           raw(32)        not null,
    constraint pk_stg_payments primary key (payment_id)
);

create index if not exists ix_stg_payments_loaded on stg_payments (loaded_at);
create index if not exists ix_stg_payments_order_ref on stg_payments (order_ref);

create table if not exists stg_supplier_prices (
    product_code     varchar2(20)   not null,
    lot_number       varchar2(30)   not null,
    reference_date   date           not null,
    supplier_code    varchar2(20)   not null,
    unit_price       number(12, 2)  not null,
    qty_available    number(12)     not null,
    expires_on       date           not null,
    file_name        varchar2(200)  not null,
    file_line        number(8)      not null,
    source_raw_id    number         not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    loaded_at        timestamp(6)   default sys_extract_utc(systimestamp) not null,
    row_hash         raw(32)        not null,
    constraint pk_stg_supplier_prices primary key (product_code, lot_number, reference_date)
);

comment on table stg_supplier_prices is 'Preço e disponibilidade do fornecedor por produto, lote e dia de referência.';
