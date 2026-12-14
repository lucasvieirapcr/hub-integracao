-- Tabelas de resultado das rotinas analíticas. Todas são reconstruíveis a partir do dw:
-- rodar a rotina de novo para o mesmo dia regrava o mesmo resultado (MERGE).

-- Fechamento diário de vendas por canal, região/UF do cliente e categoria do produto.
create table if not exists daily_sales_close (
    sales_date        date           not null,
    channel           varchar2(10)   not null,
    region            varchar2(20)   not null,
    state             char(2)        not null,
    category          varchar2(40)   not null,
    orders_count      number(10)     not null,
    quantity          number(14)     not null,
    net_amount        number(16, 2)  not null,
    cancelled_orders  number(10)     not null,
    cancelled_amount  number(16, 2)  not null,
    run_id            varchar2(36)   not null,
    refreshed_at      timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_daily_sales_close primary key (sales_date, channel, state, category)
);

comment on table daily_sales_close is 'Fechamento diário: pedidos, quantidade e valor por canal, UF e categoria.';
comment on column daily_sales_close.orders_count is 'Pedidos não cancelados com ao menos um item da categoria.';
comment on column daily_sales_close.net_amount is 'Soma dos itens dos pedidos não cancelados.';

-- Divergências da conciliação pedido x pagamento x faturamento. Uma linha por problema,
-- aberta na primeira vez que aparece e fechada (resolved_at) quando some.
create table if not exists reconciliation_issues (
    issue_key          varchar2(80)   not null,
    issue_type         varchar2(30)   not null,
    severity           varchar2(10)   not null,
    reference_date     date           not null,
    order_id           number(12),
    order_ref          varchar2(40),
    payment_id         varchar2(40),
    invoice_number     number(10),
    expected_amount    number(14, 2),
    observed_amount    number(14, 2),
    description        varchar2(400)  not null,
    first_detected_at  timestamp(6)   not null,
    first_run_id       varchar2(36)   not null,
    last_seen_at       timestamp(6)   not null,
    last_run_id        varchar2(36)   not null,
    resolved_at        timestamp(6),
    constraint pk_reconciliation_issues primary key (issue_key),
    constraint ck_recon_severity check (severity in ('CRITICAL', 'WARNING'))
);

create index if not exists ix_recon_open on reconciliation_issues (resolved_at, issue_type);

comment on table reconciliation_issues is 'Divergências pedido x pagamento x nota; resolved_at nulo = em aberto.';
comment on column reconciliation_issues.issue_key is 'Tipo + identificador do pedido ou pagamento; não se repete.';
comment on column reconciliation_issues.reference_date is 'Data do pedido ou do pagamento que originou a divergência.';

-- Lotes vencidos ou vencendo em até 90 dias, na última foto de estoque até a data.
create table if not exists inventory_expiry (
    snapshot_date    date           not null,
    warehouse_code   varchar2(10)   not null,
    lot_number       varchar2(30)   not null,
    product_code     varchar2(20)   not null,
    description      varchar2(300)  not null,
    category         varchar2(40)   not null,
    expires_on       date           not null,
    days_to_expiry   number(6)      not null,
    expiry_bucket    varchar2(10)   not null,
    qty_on_hand      number(12)     not null,
    stock_value      number(16, 2)  not null,
    run_id           varchar2(36)   not null,
    refreshed_at     timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_inventory_expiry primary key (snapshot_date, warehouse_code, lot_number, product_code),
    constraint ck_inventory_expiry_bucket check (expiry_bucket in ('VENCIDO', '0-30', '31-60', '61-90'))
);

comment on table inventory_expiry is 'Lotes com saldo vencidos ou vencendo em 30, 60 e 90 dias, por depósito.';
comment on column inventory_expiry.stock_value is 'Saldo físico do lote x preço de lista do produto.';
