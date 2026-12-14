-- Visões curadas: nomes estáveis, só o que faz sentido para análise e IA. Dados de
-- contato do cliente (pessoa, e-mail, telefone) ficam de fora. Toda coluna tem comentário:
-- é deles que sai o docs/data_dictionary.md.

create or replace view v_products as
select p.product_code, p.description, p.category, p.active_ingredient, p.manufacturer,
       p.pack_size, p.requires_prescription, p.list_price, p.b2b_unit_price, p.is_active
  from hub_dw.dim_product p;

comment on table v_products is 'Catálogo de produtos (um por código), com preço de lista e preço na loja B2B.';
comment on column v_products.product_code is 'Código do produto no ERP.';
comment on column v_products.description is 'Descrição comercial; é o texto usado na busca por similaridade.';
comment on column v_products.category is 'Categoria terapêutica ou comercial.';
comment on column v_products.active_ingredient is 'Princípio ativo.';
comment on column v_products.manufacturer is 'Fabricante.';
comment on column v_products.pack_size is 'Unidades por embalagem.';
comment on column v_products.requires_prescription is 'Y se exige receita.';
comment on column v_products.list_price is 'Preço de lista no ERP (R$).';
comment on column v_products.b2b_unit_price is 'Preço na loja B2B (R$); nulo se não vende online.';
comment on column v_products.is_active is 'Y se o produto está ativo.';

create or replace view v_customers as
select c.customer_code, c.trade_name, c.customer_type, c.segment, c.city_ibge_code, c.city_name,
       c.state, c.price_table_name, c.warehouse_code, c.is_active, c.is_erp_customer,
       cast(c.valid_from as date) current_since
  from hub_dw.dim_customer c
 where c.is_current = 'Y';

comment on table v_customers is 'Clientes (farmácias e clínicas) na versão atual, sem dados de contato.';
comment on column v_customers.customer_code is 'Código do cliente.';
comment on column v_customers.trade_name is 'Nome fantasia.';
comment on column v_customers.customer_type is 'PHARMACY, CLINIC ou HOSPITAL.';
comment on column v_customers.segment is 'Segmento comercial: A, B ou C (curva ABC).';
comment on column v_customers.city_ibge_code is 'Código IBGE do município.';
comment on column v_customers.city_name is 'Município.';
comment on column v_customers.state is 'UF.';
comment on column v_customers.price_table_name is 'Tabela de preço do cliente no ERP.';
comment on column v_customers.warehouse_code is 'Centro de distribuição que atende o cliente.';
comment on column v_customers.is_active is 'Y se o cliente está ativo no ERP.';
comment on column v_customers.is_erp_customer is 'N se o cliente só existe no CRM.';
comment on column v_customers.current_since is 'Desde quando vale a versão atual do cadastro.';

create or replace view v_orders as
select o.order_id, d.full_date order_date, o.channel, o.status, o.customer_code, c.segment,
       c.state, o.warehouse_code, o.item_count, o.total_quantity, o.total_amount,
       o.invoice_number, cast(o.invoiced_at as date) invoiced_on, o.external_order_ref,
       p.status payment_status
  from hub_dw.fct_orders o
  join hub_dw.dim_date d on d.date_key = o.order_date_key
  left join hub_dw.dim_customer c on c.customer_sk = o.customer_sk
  left join hub_dw.fct_payments p on p.order_id = o.order_id;

comment on table v_orders is 'Pedidos do ERP (um por linha), com o cliente como era na data do pedido.';
comment on column v_orders.order_id is 'Número do pedido no ERP.';
comment on column v_orders.order_date is 'Data do pedido.';
comment on column v_orders.channel is 'PHONE (televendas), SALES_REP (representante) ou B2B (loja online).';
comment on column v_orders.status is 'Situação: OPEN, CONFIRMED, INVOICED ou CANCELLED.';
comment on column v_orders.customer_code is 'Código do cliente.';
comment on column v_orders.segment is 'Segmento do cliente na data do pedido.';
comment on column v_orders.state is 'UF do cliente na data do pedido.';
comment on column v_orders.warehouse_code is 'Centro de distribuição que atende o pedido.';
comment on column v_orders.item_count is 'Quantidade de linhas do pedido.';
comment on column v_orders.total_quantity is 'Unidades no pedido.';
comment on column v_orders.total_amount is 'Valor total (R$).';
comment on column v_orders.invoice_number is 'Número da nota fiscal; nulo se não faturado.';
comment on column v_orders.invoiced_on is 'Data do faturamento.';
comment on column v_orders.external_order_ref is 'Referência do pedido na loja B2B; nulo nos pedidos do ERP.';
comment on column v_orders.payment_status is 'Situação do pagamento na loja B2B; nulo nos demais canais.';

create or replace view v_order_items as
select i.order_id, i.line_number, d.full_date order_date, p.product_code, p.description,
       p.category, i.quantity, i.unit_price, i.line_amount
  from hub_dw.fct_order_items i
  join hub_dw.dim_date d on d.date_key = i.order_date_key
  left join hub_dw.dim_product p on p.product_sk = i.product_sk;

comment on table v_order_items is 'Itens dos pedidos, com o produto já identificado.';
comment on column v_order_items.order_id is 'Número do pedido no ERP.';
comment on column v_order_items.line_number is 'Linha do item no pedido.';
comment on column v_order_items.order_date is 'Data do pedido.';
comment on column v_order_items.product_code is 'Código do produto.';
comment on column v_order_items.description is 'Descrição do produto.';
comment on column v_order_items.category is 'Categoria do produto.';
comment on column v_order_items.quantity is 'Unidades.';
comment on column v_order_items.unit_price is 'Preço unitário cobrado (R$).';
comment on column v_order_items.line_amount is 'Valor da linha (R$).';

create or replace view v_daily_sales as
select sales_date, channel, region, state, category, orders_count, quantity, net_amount,
       cancelled_orders, cancelled_amount
  from hub_analytics.daily_sales_close;

comment on table v_daily_sales is 'Fechamento diário por canal, UF e categoria (mesma base do relatório gerencial).';
comment on column v_daily_sales.sales_date is 'Dia das vendas.';
comment on column v_daily_sales.channel is 'PHONE, SALES_REP ou B2B.';
comment on column v_daily_sales.region is 'Região do país.';
comment on column v_daily_sales.state is 'UF do cliente.';
comment on column v_daily_sales.category is 'Categoria do produto.';
comment on column v_daily_sales.orders_count is 'Pedidos não cancelados.';
comment on column v_daily_sales.quantity is 'Unidades vendidas, sem cancelados.';
comment on column v_daily_sales.net_amount is 'Valor vendido, sem cancelados (R$).';
comment on column v_daily_sales.cancelled_orders is 'Pedidos cancelados.';
comment on column v_daily_sales.cancelled_amount is 'Valor cancelado (R$).';

create or replace view v_inventory_expiry as
select snapshot_date, warehouse_code, lot_number, product_code, description, category,
       expires_on, days_to_expiry, expiry_bucket, qty_on_hand, stock_value
  from hub_analytics.inventory_expiry
 where snapshot_date = (select max(snapshot_date) from hub_analytics.inventory_expiry);

comment on table v_inventory_expiry is 'Lotes vencidos ou a vencer em até 90 dias, na foto de estoque mais recente.';
comment on column v_inventory_expiry.snapshot_date is 'Data da foto do estoque.';
comment on column v_inventory_expiry.warehouse_code is 'Centro de distribuição.';
comment on column v_inventory_expiry.lot_number is 'Lote.';
comment on column v_inventory_expiry.product_code is 'Código do produto.';
comment on column v_inventory_expiry.description is 'Descrição do produto.';
comment on column v_inventory_expiry.category is 'Categoria do produto.';
comment on column v_inventory_expiry.expires_on is 'Validade do lote.';
comment on column v_inventory_expiry.days_to_expiry is 'Dias até vencer (negativo = vencido).';
comment on column v_inventory_expiry.expiry_bucket is 'VENCIDO, 0-30, 31-60 ou 61-90.';
comment on column v_inventory_expiry.qty_on_hand is 'Unidades em estoque.';
comment on column v_inventory_expiry.stock_value is 'Valor em estoque a preço de lista (R$).';

create or replace view v_reconciliation_open as
select issue_type, severity, reference_date, order_id, order_ref, payment_id, invoice_number,
       expected_amount, observed_amount, description, cast(first_detected_at as date) detected_on
  from hub_analytics.reconciliation_issues
 where resolved_at is null;

comment on table v_reconciliation_open is 'Divergências em aberto entre pedido, pagamento e nota.';
comment on column v_reconciliation_open.issue_type is 'Tipo de divergência (ver ADR 0020).';
comment on column v_reconciliation_open.severity is 'CRITICAL ou WARNING.';
comment on column v_reconciliation_open.reference_date is 'Data de referência do problema.';
comment on column v_reconciliation_open.order_id is 'Pedido no ERP, quando existe.';
comment on column v_reconciliation_open.order_ref is 'Referência na loja B2B, quando existe.';
comment on column v_reconciliation_open.payment_id is 'Pagamento no gateway, quando existe.';
comment on column v_reconciliation_open.invoice_number is 'Nota fiscal, quando existe.';
comment on column v_reconciliation_open.expected_amount is 'Valor esperado (R$).';
comment on column v_reconciliation_open.observed_amount is 'Valor encontrado (R$).';
comment on column v_reconciliation_open.description is 'Explicação do problema.';
comment on column v_reconciliation_open.detected_on is 'Quando o problema foi visto pela primeira vez.';

-- Linhagem de cada pedido: qual carga do dw, qual carga da stg e qual lote de origem
-- (execução da integração ou leitura do ERP) trouxeram o dado.
create or replace view v_order_lineage as
select o.order_id, d.full_date order_date, o.channel, o.status, o.total_amount,
       o.load_run_id dw_run_id, rdw.finished_at dw_loaded_at,
       s.load_run_id stg_run_id, rstg.finished_at stg_loaded_at,
       o.source_system, o.source_batch_id, rsrc.step source_step, rsrc.finished_at source_loaded_at,
       b.source_batch_id b2b_batch_id, rb2b.step b2b_step, rb2b.finished_at b2b_loaded_at
  from hub_dw.fct_orders o
  join hub_dw.dim_date d on d.date_key = o.order_date_key
  left join hub_stg.stg_orders s on s.order_id = o.order_id
  left join hub_stg.stg_b2b_orders b on b.order_ref = o.external_order_ref
  left join hub_ops.pipeline_runs rdw on rdw.run_id = o.load_run_id
  left join hub_ops.pipeline_runs rstg on rstg.run_id = s.load_run_id
  left join hub_ops.pipeline_runs rsrc on rsrc.run_id = o.source_batch_id
  left join hub_ops.pipeline_runs rb2b on rb2b.run_id = b.source_batch_id;

comment on table v_order_lineage is 'De onde veio cada pedido do dw: cargas do dw e da stg e lote de origem.';
comment on column v_order_lineage.order_id is 'Número do pedido no ERP.';
comment on column v_order_lineage.order_date is 'Data do pedido.';
comment on column v_order_lineage.channel is 'PHONE, SALES_REP ou B2B.';
comment on column v_order_lineage.status is 'Situação do pedido.';
comment on column v_order_lineage.total_amount is 'Valor total (R$).';
comment on column v_order_lineage.dw_run_id is 'Execução que gravou o pedido no dw (hub_ops.pipeline_runs).';
comment on column v_order_lineage.dw_loaded_at is 'Fim da carga do dw.';
comment on column v_order_lineage.stg_run_id is 'Execução que gravou o pedido na stg.';
comment on column v_order_lineage.stg_loaded_at is 'Fim da carga da stg.';
comment on column v_order_lineage.source_system is 'Sistema de origem do pedido.';
comment on column v_order_lineage.source_batch_id is 'Lote de origem: execução que leu o ERP ou a raw.';
comment on column v_order_lineage.source_step is 'Etapa que produziu o lote de origem.';
comment on column v_order_lineage.source_loaded_at is 'Fim da etapa de origem.';
comment on column v_order_lineage.b2b_batch_id is 'Pedidos B2B: lote da raw que trouxe o pedido da loja.';
comment on column v_order_lineage.b2b_step is 'Pedidos B2B: etapa de integração da loja.';
comment on column v_order_lineage.b2b_loaded_at is 'Pedidos B2B: fim da integração da loja.';
