-- Benchmark da carga de itens de pedido no dw (Fase 4). Origem e destino simplificados,
-- com o volume do perfil "benchmark" do simulador. Os índices "certos" não estão aqui:
-- pkg_bench.set_indexes cria e remove, porque a ausência deles é parte do teste.

create table if not exists dim_date (
    date_key   number(8) not null,
    full_date  date      not null
);

create table if not exists dim_customer (
    customer_sk    number generated always as identity,
    customer_id    number(10)   not null,
    customer_code  varchar2(20) not null,
    segment        varchar2(30) not null
);

create table if not exists dim_product (
    product_sk    number generated always as identity,
    product_id    number(10)   not null,
    product_code  varchar2(20) not null
);

create table if not exists src_orders (
    order_id      number(12)    not null,
    customer_id   number(10)    not null,
    order_date    date          not null,
    status        varchar2(10)  not null,
    total_amount  number(14, 2) not null,
    updated_at    timestamp(6)  not null
);

create table if not exists src_order_items (
    order_id     number(12)    not null,
    line_number  number(4)     not null,
    product_id   number(10)    not null,
    quantity     number(8)     not null,
    unit_price   number(12, 2) not null
);

create table if not exists fct_order_lines (
    order_id     number(12)    not null,
    line_number  number(4)     not null,
    order_date   date          not null,
    date_key     number(8)     not null,
    customer_sk  number        not null,
    product_sk   number        not null,
    status       varchar2(10)  not null,
    quantity     number(8)     not null,
    unit_price   number(12, 2) not null,
    amount       number(14, 2) not null,
    row_hash     raw(32)       not null
);

-- Estado do dw no fim do dia anterior: cada execução começa daqui.
create table if not exists fct_baseline (
    order_id     number(12)    not null,
    line_number  number(4)     not null,
    order_date   date          not null,
    date_key     number(8)     not null,
    customer_sk  number        not null,
    product_sk   number        not null,
    status       varchar2(10)  not null,
    quantity     number(8)     not null,
    unit_price   number(12, 2) not null,
    amount       number(14, 2) not null,
    row_hash     raw(32)       not null
);

-- Mesma tabela, particionada por mês: uma partição nova é criada sozinha a cada mês.
create table if not exists fct_order_lines_part (
    order_id     number(12)    not null,
    line_number  number(4)     not null,
    order_date   date          not null,
    date_key     number(8)     not null,
    customer_sk  number        not null,
    product_sk   number        not null,
    status       varchar2(10)  not null,
    quantity     number(8)     not null,
    unit_price   number(12, 2) not null,
    amount       number(14, 2) not null,
    row_hash     raw(32)       not null
)
partition by range (order_date) interval (numtoyminterval(1, 'MONTH'))
(partition p_inicio values less than (date '2020-01-01'));

create index if not exists ix_fct_part_order on fct_order_lines_part (order_id, line_number) local;

-- Pedidos alterados desde a marca d'água, por execução.
create global temporary table if not exists bench_changed_orders (
    order_id number(12) primary key
) on commit delete rows;

create table if not exists bench_state (
    name       varchar2(30) primary key,
    num_value  number,
    ts_value   timestamp(6)
);

create table if not exists bench_results (
    run_id        varchar2(36)  not null,
    scenario      varchar2(30)  not null,
    version       varchar2(10)  not null,
    description   varchar2(200) not null,
    repetition    number(2)     not null,
    seconds       number(12, 3) not null,
    rows_read     number,
    rows_written  number,
    estimated     char(1)       default 'N' not null,
    measured_at   timestamp(6)  default systimestamp not null
);

comment on table fct_baseline is 'Cópia do dw no fim do dia anterior; reset_fct volta a ela antes de cada medição.';
comment on table bench_results is 'Uma linha por medição; estimated = S quando a versão foi interrompida e a duração foi projetada.';

create or replace view v_fct_source as
select o.order_id,
       i.line_number,
       o.order_date,
       d.date_key,
       c.customer_sk,
       p.product_sk,
       o.status,
       i.quantity,
       i.unit_price,
       i.quantity * i.unit_price amount,
       standard_hash(o.status || '|' || i.quantity || '|' || i.unit_price || '|' || c.customer_sk
                     || '|' || p.product_sk || '|' || d.date_key, 'SHA256') row_hash
  from src_orders o
  join src_order_items i on i.order_id = o.order_id
  join dim_customer c on c.customer_id = o.customer_id
  join dim_product p on p.product_id = i.product_id
  join dim_date d on d.full_date = o.order_date;
