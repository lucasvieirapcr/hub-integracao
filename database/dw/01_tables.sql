-- Camada dw: modelo estrela. Fatos com chaves para as dimensões e colunas de linhagem
-- (source_system, source_batch_id da stg e load_run_id da carga do dw).

create table if not exists load_watermarks (
    source_name      varchar2(60)   not null,
    last_scn         number,
    last_run_id      varchar2(36),
    updated_at       timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_load_watermarks primary key (source_name)
);

comment on table load_watermarks is 'Até onde cada carga do dw já leu da stg (ORA_ROWSCN das tabelas da stg).';

create table if not exists dim_date (
    date_key      number(8)     not null,
    full_date     date          not null,
    year          number(4)     not null,
    quarter       number(1)     not null,
    month         number(2)     not null,
    month_name    varchar2(20)  not null,
    day_of_month  number(2)     not null,
    day_of_week   number(1)     not null,
    day_name      varchar2(20)  not null,
    is_weekend    char(1)       not null,
    constraint pk_dim_date primary key (date_key),
    constraint uq_dim_date_full_date unique (full_date)
);

comment on column dim_date.date_key is 'AAAAMMDD.';
comment on column dim_date.day_of_week is '1 = segunda ... 7 = domingo (ISO).';

-- Cliente com histórico (SCD tipo 2). Mudança em atributo rastreado fecha a versão atual
-- (valid_to) e abre outra. Contato, e-mail e telefone só sobrescrevem (tipo 1).
create table if not exists dim_customer (
    customer_sk       number         generated always as identity,
    customer_code     varchar2(20)   not null,
    legal_name        varchar2(200)  not null,
    trade_name        varchar2(120)  not null,
    customer_type     varchar2(10)   not null,
    segment           varchar2(5),
    city_ibge_code    number(7)      not null,
    city_name         varchar2(100),
    state             char(2)        not null,
    price_table_name  varchar2(100),
    warehouse_code    varchar2(10),
    is_active         char(1)        not null,
    is_erp_customer   char(1)        not null,
    contact_name      varchar2(120),
    email             varchar2(200),
    phone             varchar2(40),
    scd_hash          raw(32)        not null,
    valid_from        timestamp(6)   not null,
    valid_to          timestamp(6)   default timestamp '9999-12-31 00:00:00' not null,
    is_current        char(1)        default 'Y' not null,
    source_system     varchar2(30)   not null,
    source_batch_id   varchar2(36)   not null,
    load_run_id       varchar2(36)   not null,
    updated_run_id    varchar2(36),
    constraint pk_dim_customer primary key (customer_sk),
    constraint ck_dim_customer_current check (is_current in ('Y', 'N')),
    constraint ck_dim_customer_period check (valid_to > valid_from)
);

create unique index if not exists uq_dim_customer_version on dim_customer (customer_code, valid_from);
-- No máximo uma versão atual por cliente: o índice só tem entradas para is_current = 'Y'.
create unique index if not exists uq_dim_customer_current
    on dim_customer (case when is_current = 'Y' then customer_code end);

comment on table dim_customer is 'Clientes, SCD tipo 2 (segmento, cidade, tipo, nomes, tabela de preço, ativo).';
comment on column dim_customer.scd_hash is 'Hash dos atributos rastreados; diferente do atual = nova versão.';
comment on column dim_customer.valid_to is 'Fim da vigência (exclusivo). 9999-12-31 na versão atual.';

create table if not exists dim_product (
    product_sk             number         generated always as identity,
    product_code           varchar2(20)   not null,
    description            varchar2(300)  not null,
    category               varchar2(40)   not null,
    active_ingredient      varchar2(100)  not null,
    manufacturer           varchar2(100)  not null,
    pack_size              number(6)      not null,
    requires_prescription  char(1)        not null,
    list_price             number(12, 2)  not null,
    b2b_unit_price         number(12, 2),
    is_active              char(1)        not null,
    source_system          varchar2(30)   not null,
    source_batch_id        varchar2(36)   not null,
    load_run_id            varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_dim_product primary key (product_sk),
    constraint uq_dim_product_code unique (product_code)
);

create table if not exists dim_lot (
    lot_sk           number         generated always as identity,
    lot_id           number(10)     not null,
    product_sk       number         not null,
    lot_number       varchar2(30)   not null,
    manufactured_on  date           not null,
    expires_on       date           not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_dim_lot primary key (lot_sk),
    constraint uq_dim_lot_lot_id unique (lot_id),
    constraint fk_dim_lot_product foreign key (product_sk) references dim_product (product_sk)
);

create table if not exists fct_orders (
    order_id            number(12)     not null,
    order_date_key      number(8)      not null,
    customer_sk         number,
    customer_code       varchar2(20)   not null,
    warehouse_code      varchar2(10)   not null,
    channel             varchar2(10)   not null,
    external_order_ref  varchar2(40),
    status              varchar2(10)   not null,
    total_amount        number(14, 2)  not null,
    item_count          number(4)      not null,
    total_quantity      number(12)     not null,
    invoice_number      number(10),
    invoiced_at         timestamp(6),
    source_system       varchar2(30)   not null,
    source_batch_id     varchar2(36)   not null,
    load_run_id         varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_fct_orders primary key (order_id),
    constraint fk_fct_orders_date foreign key (order_date_key) references dim_date (date_key),
    constraint fk_fct_orders_customer foreign key (customer_sk) references dim_customer (customer_sk)
);

create index if not exists ix_fct_orders_date on fct_orders (order_date_key);
create index if not exists ix_fct_orders_customer on fct_orders (customer_sk);
create index if not exists ix_fct_orders_external_ref on fct_orders (external_order_ref);

comment on column fct_orders.source_row_hash is 'Hash da linha de origem; o MERGE só atualiza quando muda.';
comment on column fct_orders.customer_sk is 'Versão do cliente vigente quando o pedido foi criado.';

create table if not exists fct_order_items (
    order_id         number(12)     not null,
    line_number      number(4)      not null,
    order_date_key   number(8)      not null,
    customer_sk      number,
    product_sk       number,
    quantity         number(10)     not null,
    unit_price       number(12, 2)  not null,
    line_amount      number(14, 2)  not null,
    source_system    varchar2(30)   not null,
    source_batch_id  varchar2(36)   not null,
    load_run_id      varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_fct_order_items primary key (order_id, line_number),
    constraint fk_fct_order_items_date foreign key (order_date_key) references dim_date (date_key),
    constraint fk_fct_order_items_product foreign key (product_sk) references dim_product (product_sk)
);

create index if not exists ix_fct_order_items_product on fct_order_items (product_sk);

create table if not exists fct_payments (
    payment_id         varchar2(40)   not null,
    order_ref          varchar2(40)   not null,
    order_id           number(12),
    created_date_key   number(8)      not null,
    customer_sk        number,
    method             varchar2(10)   not null,
    status             varchar2(10)   not null,
    amount             number(14, 2)  not null,
    approved_at        timestamp(6),
    declined_at        timestamp(6),
    refunded_at        timestamp(6),
    source_system      varchar2(30)   not null,
    source_batch_id    varchar2(36)   not null,
    load_run_id        varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_fct_payments primary key (payment_id),
    constraint fk_fct_payments_date foreign key (created_date_key) references dim_date (date_key)
);

create index if not exists ix_fct_payments_order_ref on fct_payments (order_ref);

comment on column fct_payments.order_id is 'Pedido no ERP. Nulo enquanto o pedido B2B não foi replicado.';

-- Foto diária do estoque. Reprocessar o mesmo dia sobrescreve a foto daquele dia.
create table if not exists fct_inventory_daily (
    snapshot_date_key  number(8)      not null,
    warehouse_code     varchar2(10)   not null,
    lot_sk             number         not null,
    product_sk         number         not null,
    qty_on_hand        number(12)     not null,
    qty_reserved       number(12)     not null,
    qty_available      number(12)     not null,
    days_to_expiry     number(6)      not null,
    expiry_bucket      varchar2(10)   not null,
    source_system      varchar2(30)   not null,
    source_batch_id    varchar2(36)   not null,
    load_run_id        varchar2(36)   not null,
    source_row_hash    raw(32)        not null,
    constraint pk_fct_inventory_daily primary key (snapshot_date_key, warehouse_code, lot_sk),
    constraint fk_fct_inventory_date foreign key (snapshot_date_key) references dim_date (date_key),
    constraint fk_fct_inventory_lot foreign key (lot_sk) references dim_lot (lot_sk)
);

comment on column fct_inventory_daily.expiry_bucket is 'VENCIDO, 0-30, 31-60, 61-90 ou 90+ dias para vencer.';
