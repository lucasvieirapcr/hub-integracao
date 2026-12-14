-- Comentários das colunas das tabelas analíticas (fonte do docs/data_dictionary.md).

comment on column daily_sales_close.sales_date is 'Dia das vendas.';
comment on column daily_sales_close.channel is 'PHONE, SALES_REP ou B2B.';
comment on column daily_sales_close.region is 'Região do país.';
comment on column daily_sales_close.state is 'UF do cliente.';
comment on column daily_sales_close.category is 'Categoria do produto.';
comment on column daily_sales_close.quantity is 'Unidades vendidas, sem cancelados.';
comment on column daily_sales_close.cancelled_orders is 'Pedidos cancelados.';
comment on column daily_sales_close.cancelled_amount is 'Valor cancelado (R$).';
comment on column daily_sales_close.run_id is 'Execução que gravou a linha.';
comment on column daily_sales_close.refreshed_at is 'Quando a linha foi gravada.';

comment on column inventory_expiry.snapshot_date is 'Data da foto do estoque.';
comment on column inventory_expiry.warehouse_code is 'Centro de distribuição.';
comment on column inventory_expiry.lot_number is 'Lote.';
comment on column inventory_expiry.product_code is 'Código do produto.';
comment on column inventory_expiry.description is 'Descrição do produto.';
comment on column inventory_expiry.category is 'Categoria do produto.';
comment on column inventory_expiry.expires_on is 'Validade do lote.';
comment on column inventory_expiry.days_to_expiry is 'Dias até vencer (negativo = vencido).';
comment on column inventory_expiry.expiry_bucket is 'VENCIDO, 0-30, 31-60 ou 61-90.';
comment on column inventory_expiry.qty_on_hand is 'Unidades em estoque.';
comment on column inventory_expiry.run_id is 'Execução que gravou a linha.';
comment on column inventory_expiry.refreshed_at is 'Quando a linha foi gravada.';

comment on column reconciliation_issues.issue_type is 'Tipo de divergência (ver ADR 0020).';
comment on column reconciliation_issues.severity is 'CRITICAL ou WARNING.';
comment on column reconciliation_issues.order_id is 'Pedido no ERP, quando existe.';
comment on column reconciliation_issues.order_ref is 'Referência na loja B2B, quando existe.';
comment on column reconciliation_issues.payment_id is 'Pagamento no gateway, quando existe.';
comment on column reconciliation_issues.invoice_number is 'Nota fiscal, quando existe.';
comment on column reconciliation_issues.expected_amount is 'Valor esperado (R$).';
comment on column reconciliation_issues.observed_amount is 'Valor encontrado (R$).';
comment on column reconciliation_issues.description is 'Explicação do problema.';
comment on column reconciliation_issues.first_detected_at is 'Primeira vez que a divergência apareceu.';
comment on column reconciliation_issues.first_run_id is 'Execução que detectou primeiro.';
comment on column reconciliation_issues.last_seen_at is 'Última vez que a divergência apareceu.';
comment on column reconciliation_issues.last_run_id is 'Última execução que a viu.';
comment on column reconciliation_issues.resolved_at is 'Quando deixou de aparecer; nulo enquanto aberta.';
