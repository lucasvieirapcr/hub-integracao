# Dicionário de dados

Gerado por `make dictionary` a partir dos comentários das tabelas e colunas no Oracle
(`COMMENT ON`). Não editar à mão: mude o comentário no SQL e gere de novo.

## hub_ai_ready

Camada curada para análise e IA: visões estáveis, sem dados de contato.

- [category_glossary](#category_glossary)
- [product_embeddings](#product_embeddings)
- [v_customers](#v_customers) (visão)
- [v_daily_sales](#v_daily_sales) (visão)
- [v_inventory_expiry](#v_inventory_expiry) (visão)
- [v_orders](#v_orders) (visão)
- [v_order_items](#v_order_items) (visão)
- [v_order_lineage](#v_order_lineage) (visão)
- [v_products](#v_products) (visão)
- [v_reconciliation_open](#v_reconciliation_open) (visão)

### category_glossary

*tabela* · Categorias de produto explicadas em linguagem simples (usadas na busca).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| category | VARCHAR2(40) | não | Código da categoria no ERP. |
| label | VARCHAR2(60) | não | Nome da categoria para exibir. |
| plain_description | VARCHAR2(300) | não | Para que servem os produtos da categoria, em palavras do dia a dia. |

### product_embeddings

*tabela* · Embedding da descrição de cada produto, para busca por similaridade.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| product_code | VARCHAR2(20) | não | Código do produto. |
| model_name | VARCHAR2(128) | não | Modelo que gerou o vetor. |
| source_text | VARCHAR2(1000) | não | Texto que virou vetor (descrição, princípio ativo, categoria e para que serve). |
| source_hash | RAW(32) | não | Hash do texto; só recalcula o vetor quando o texto muda. |
| embedding | VECTOR | não | Vetor de 384 dimensões. |
| embedded_at | TIMESTAMP(6) | não | Quando o vetor foi calculado. |

### v_customers

*visão* · Clientes (farmácias e clínicas) na versão atual, sem dados de contato.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| customer_code | VARCHAR2(20) | não | Código do cliente. |
| trade_name | VARCHAR2(120) | não | Nome fantasia. |
| customer_type | VARCHAR2(10) | não | PHARMACY, CLINIC ou HOSPITAL. |
| segment | VARCHAR2(5) | sim | Segmento comercial: A, B ou C (curva ABC). |
| city_ibge_code | NUMBER(7) | não | Código IBGE do município. |
| city_name | VARCHAR2(100) | sim | Município. |
| state | CHAR(2) | não | UF. |
| price_table_name | VARCHAR2(100) | sim | Tabela de preço do cliente no ERP. |
| warehouse_code | VARCHAR2(10) | sim | Centro de distribuição que atende o cliente. |
| is_active | CHAR(1) | não | Y se o cliente está ativo no ERP. |
| is_erp_customer | CHAR(1) | não | N se o cliente só existe no CRM. |
| current_since | DATE | sim | Desde quando vale a versão atual do cadastro. |

### v_daily_sales

*visão* · Fechamento diário por canal, UF e categoria (mesma base do relatório gerencial).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| sales_date | DATE | não | Dia das vendas. |
| channel | VARCHAR2(10) | não | PHONE, SALES_REP ou B2B. |
| region | VARCHAR2(20) | não | Região do país. |
| state | CHAR(2) | não | UF do cliente. |
| category | VARCHAR2(40) | não | Categoria do produto. |
| orders_count | NUMBER(10) | não | Pedidos não cancelados. |
| quantity | NUMBER(14) | não | Unidades vendidas, sem cancelados. |
| net_amount | NUMBER(16, 2) | não | Valor vendido, sem cancelados (R$). |
| cancelled_orders | NUMBER(10) | não | Pedidos cancelados. |
| cancelled_amount | NUMBER(16, 2) | não | Valor cancelado (R$). |

### v_inventory_expiry

*visão* · Lotes vencidos ou a vencer em até 90 dias, na foto de estoque mais recente.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| snapshot_date | DATE | não | Data da foto do estoque. |
| warehouse_code | VARCHAR2(10) | não | Centro de distribuição. |
| lot_number | VARCHAR2(30) | não | Lote. |
| product_code | VARCHAR2(20) | não | Código do produto. |
| description | VARCHAR2(300) | não | Descrição do produto. |
| category | VARCHAR2(40) | não | Categoria do produto. |
| expires_on | DATE | não | Validade do lote. |
| days_to_expiry | NUMBER(6) | não | Dias até vencer (negativo = vencido). |
| expiry_bucket | VARCHAR2(10) | não | VENCIDO, 0-30, 31-60 ou 61-90. |
| qty_on_hand | NUMBER(12) | não | Unidades em estoque. |
| stock_value | NUMBER(16, 2) | não | Valor em estoque a preço de lista (R$). |

### v_orders

*visão* · Pedidos do ERP (um por linha), com o cliente como era na data do pedido.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| order_id | NUMBER(12) | não | Número do pedido no ERP. |
| order_date | DATE | não | Data do pedido. |
| channel | VARCHAR2(10) | não | PHONE (televendas), SALES_REP (representante) ou B2B (loja online). |
| status | VARCHAR2(10) | não | Situação: OPEN, CONFIRMED, INVOICED ou CANCELLED. |
| customer_code | VARCHAR2(20) | não | Código do cliente. |
| segment | VARCHAR2(5) | sim | Segmento do cliente na data do pedido. |
| state | CHAR(2) | sim | UF do cliente na data do pedido. |
| warehouse_code | VARCHAR2(10) | não | Centro de distribuição que atende o pedido. |
| item_count | NUMBER(4) | não | Quantidade de linhas do pedido. |
| total_quantity | NUMBER(12) | não | Unidades no pedido. |
| total_amount | NUMBER(14, 2) | não | Valor total (R$). |
| invoice_number | NUMBER(10) | sim | Número da nota fiscal; nulo se não faturado. |
| invoiced_on | DATE | sim | Data do faturamento. |
| external_order_ref | VARCHAR2(40) | sim | Referência do pedido na loja B2B; nulo nos pedidos do ERP. |
| payment_status | VARCHAR2(10) | sim | Situação do pagamento na loja B2B; nulo nos demais canais. |

### v_order_items

*visão* · Itens dos pedidos, com o produto já identificado.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| order_id | NUMBER(12) | não | Número do pedido no ERP. |
| line_number | NUMBER(4) | não | Linha do item no pedido. |
| order_date | DATE | não | Data do pedido. |
| product_code | VARCHAR2(20) | sim | Código do produto. |
| description | VARCHAR2(300) | sim | Descrição do produto. |
| category | VARCHAR2(40) | sim | Categoria do produto. |
| quantity | NUMBER(10) | não | Unidades. |
| unit_price | NUMBER(12, 2) | não | Preço unitário cobrado (R$). |
| line_amount | NUMBER(14, 2) | não | Valor da linha (R$). |

### v_order_lineage

*visão* · De onde veio cada pedido do dw: cargas do dw e da stg e lote de origem.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| order_id | NUMBER(12) | não | Número do pedido no ERP. |
| order_date | DATE | não | Data do pedido. |
| channel | VARCHAR2(10) | não | PHONE, SALES_REP ou B2B. |
| status | VARCHAR2(10) | não | Situação do pedido. |
| total_amount | NUMBER(14, 2) | não | Valor total (R$). |
| dw_run_id | VARCHAR2(36) | não | Execução que gravou o pedido no dw (hub_ops.pipeline_runs). |
| dw_loaded_at | TIMESTAMP(6) | sim | Fim da carga do dw. |
| stg_run_id | VARCHAR2(36) | sim | Execução que gravou o pedido na stg. |
| stg_loaded_at | TIMESTAMP(6) | sim | Fim da carga da stg. |
| source_system | VARCHAR2(30) | não | Sistema de origem do pedido. |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou a raw. |
| source_step | VARCHAR2(60) | sim | Etapa que produziu o lote de origem. |
| source_loaded_at | TIMESTAMP(6) | sim | Fim da etapa de origem. |
| b2b_batch_id | VARCHAR2(36) | sim | Pedidos B2B: lote da raw que trouxe o pedido da loja. |
| b2b_step | VARCHAR2(60) | sim | Pedidos B2B: etapa de integração da loja. |
| b2b_loaded_at | TIMESTAMP(6) | sim | Pedidos B2B: fim da integração da loja. |

### v_products

*visão* · Catálogo de produtos (um por código), com preço de lista e preço na loja B2B.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| product_code | VARCHAR2(20) | não | Código do produto no ERP. |
| description | VARCHAR2(300) | não | Descrição comercial; é o texto usado na busca por similaridade. |
| category | VARCHAR2(40) | não | Categoria terapêutica ou comercial. |
| active_ingredient | VARCHAR2(100) | não | Princípio ativo. |
| manufacturer | VARCHAR2(100) | não | Fabricante. |
| pack_size | NUMBER(6) | não | Unidades por embalagem. |
| requires_prescription | CHAR(1) | não | Y se exige receita. |
| list_price | NUMBER(12, 2) | não | Preço de lista no ERP (R$). |
| b2b_unit_price | NUMBER(12, 2) | sim | Preço na loja B2B (R$); nulo se não vende online. |
| is_active | CHAR(1) | não | Y se o produto está ativo. |

### v_reconciliation_open

*visão* · Divergências em aberto entre pedido, pagamento e nota.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| issue_type | VARCHAR2(30) | não | Tipo de divergência (ver ADR 0020). |
| severity | VARCHAR2(10) | não | CRITICAL ou WARNING. |
| reference_date | DATE | não | Data de referência do problema. |
| order_id | NUMBER(12) | sim | Pedido no ERP, quando existe. |
| order_ref | VARCHAR2(40) | sim | Referência na loja B2B, quando existe. |
| payment_id | VARCHAR2(40) | sim | Pagamento no gateway, quando existe. |
| invoice_number | NUMBER(10) | sim | Nota fiscal, quando existe. |
| expected_amount | NUMBER(14, 2) | sim | Valor esperado (R$). |
| observed_amount | NUMBER(14, 2) | sim | Valor encontrado (R$). |
| description | VARCHAR2(400) | não | Explicação do problema. |
| detected_on | DATE | sim | Quando o problema foi visto pela primeira vez. |

## hub_dw

Modelo dimensional (dimensões e fatos) carregado a partir da stg.

- [dim_customer](#dim_customer)
- [dim_date](#dim_date)
- [dim_lot](#dim_lot)
- [dim_product](#dim_product)
- [fct_inventory_daily](#fct_inventory_daily)
- [fct_orders](#fct_orders)
- [fct_order_items](#fct_order_items)
- [fct_payments](#fct_payments)
- [load_watermarks](#load_watermarks)

### dim_customer

*tabela* · Clientes, SCD tipo 2 (segmento, cidade, tipo, nomes, tabela de preço, ativo).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| customer_sk | NUMBER | não | Chave substituta: uma por versão do cliente. |
| customer_code | VARCHAR2(20) | não | Código do cliente (chave natural). |
| legal_name | VARCHAR2(200) | não | Razão social. |
| trade_name | VARCHAR2(120) | não | Nome fantasia. |
| customer_type | VARCHAR2(10) | não | PHARMACY, CLINIC ou HOSPITAL. |
| segment | VARCHAR2(5) | sim | Segmento comercial: A, B ou C. |
| city_ibge_code | NUMBER(7) | não | Código IBGE do município. |
| city_name | VARCHAR2(100) | sim | Município. |
| state | CHAR(2) | não | UF. |
| price_table_name | VARCHAR2(100) | sim | Tabela de preço no ERP. |
| warehouse_code | VARCHAR2(10) | sim | Centro de distribuição que atende o cliente. |
| is_active | CHAR(1) | não | Y se ativo no ERP. |
| is_erp_customer | CHAR(1) | não | N se o cliente só existe no CRM. |
| contact_name | VARCHAR2(120) | sim | Pessoa de contato (dado pessoal; fora da camada ai_ready). |
| email | VARCHAR2(200) | sim | E-mail de contato (dado pessoal; fora da camada ai_ready). |
| phone | VARCHAR2(40) | sim | Telefone de contato (dado pessoal; fora da camada ai_ready). |
| scd_hash | RAW(32) | não | Hash dos atributos rastreados; diferente do atual = nova versão. |
| valid_from | TIMESTAMP(6) | não | Início da vigência da versão. |
| valid_to | TIMESTAMP(6) | não | Fim da vigência (exclusivo). 9999-12-31 na versão atual. |
| is_current | CHAR(1) | não | Y na versão atual. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| updated_run_id | VARCHAR2(36) | sim | Última execução que sobrescreveu atributos tipo 1 (contato). |

### dim_date

*tabela* · Calendário: um dia por linha.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| date_key | NUMBER(8) | não | AAAAMMDD. |
| full_date | DATE | não | Data. |
| year | NUMBER(4) | não | Ano. |
| quarter | NUMBER(1) | não | Trimestre (1 a 4). |
| month | NUMBER(2) | não | Mês (1 a 12). |
| month_name | VARCHAR2(20) | não | Nome do mês. |
| day_of_month | NUMBER(2) | não | Dia do mês. |
| day_of_week | NUMBER(1) | não | 1 = segunda ... 7 = domingo (ISO). |
| day_name | VARCHAR2(20) | não | Nome do dia da semana. |
| is_weekend | CHAR(1) | não | Y no sábado e no domingo. |

### dim_lot

*tabela* · Lotes de produto, com fabricação e validade.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| lot_sk | NUMBER | não | Chave substituta. |
| lot_id | NUMBER(10) | não | Identificador do lote no ERP. |
| product_sk | NUMBER | não | Produto do lote. |
| lot_number | VARCHAR2(30) | não | Número do lote. |
| manufactured_on | DATE | não | Data de fabricação. |
| expires_on | DATE | não | Data de validade. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### dim_product

*tabela* · Produtos (um por código).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| product_sk | NUMBER | não | Chave substituta. |
| product_code | VARCHAR2(20) | não | Código do produto no ERP. |
| description | VARCHAR2(300) | não | Descrição comercial. |
| category | VARCHAR2(40) | não | Categoria. |
| active_ingredient | VARCHAR2(100) | não | Princípio ativo. |
| manufacturer | VARCHAR2(100) | não | Fabricante. |
| pack_size | NUMBER(6) | não | Unidades por embalagem. |
| requires_prescription | CHAR(1) | não | Y se exige receita. |
| list_price | NUMBER(12, 2) | não | Preço de lista (R$). |
| b2b_unit_price | NUMBER(12, 2) | sim | Preço na loja B2B (R$). |
| is_active | CHAR(1) | não | Y se ativo. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### fct_inventory_daily

*tabela* · Foto diária do estoque por lote e centro de distribuição.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| snapshot_date_key | NUMBER(8) | não | Data da foto (dim_date). |
| warehouse_code | VARCHAR2(10) | não | Centro de distribuição. |
| lot_sk | NUMBER | não | Lote. |
| product_sk | NUMBER | não | Produto. |
| qty_on_hand | NUMBER(12) | não | Unidades em estoque. |
| qty_reserved | NUMBER(12) | não | Unidades reservadas para pedidos. |
| qty_available | NUMBER(12) | não | Unidades livres (estoque menos reservas). |
| days_to_expiry | NUMBER(6) | não | Dias até vencer (negativo = vencido). |
| expiry_bucket | VARCHAR2(10) | não | VENCIDO, 0-30, 31-60, 61-90 ou 90+ dias para vencer. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### fct_orders

*tabela* · Pedidos do ERP, um por linha.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| order_id | NUMBER(12) | não | Número do pedido no ERP. |
| order_date_key | NUMBER(8) | não | Data do pedido (dim_date). |
| customer_sk | NUMBER | sim | Versão do cliente vigente quando o pedido foi criado. |
| customer_code | VARCHAR2(20) | não | Código do cliente. |
| warehouse_code | VARCHAR2(10) | não | Centro de distribuição. |
| channel | VARCHAR2(10) | não | PHONE, SALES_REP ou B2B. |
| external_order_ref | VARCHAR2(40) | sim | Referência do pedido na loja B2B. |
| status | VARCHAR2(10) | não | OPEN, CONFIRMED, INVOICED ou CANCELLED. |
| total_amount | NUMBER(14, 2) | não | Valor total (R$). |
| item_count | NUMBER(4) | não | Linhas do pedido. |
| total_quantity | NUMBER(12) | não | Unidades no pedido. |
| invoice_number | NUMBER(10) | sim | Nota fiscal; nulo se não faturado. |
| invoiced_at | TIMESTAMP(6) | sim | Quando foi faturado. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### fct_order_items

*tabela* · Itens dos pedidos do ERP.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| order_id | NUMBER(12) | não | Número do pedido no ERP. |
| line_number | NUMBER(4) | não | Linha do item. |
| order_date_key | NUMBER(8) | não | Data do pedido (dim_date). |
| customer_sk | NUMBER | sim | Versão do cliente na data do pedido. |
| product_sk | NUMBER | sim | Produto. |
| quantity | NUMBER(10) | não | Unidades. |
| unit_price | NUMBER(12, 2) | não | Preço unitário cobrado (R$). |
| line_amount | NUMBER(14, 2) | não | Valor da linha (R$). |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### fct_payments

*tabela* · Pagamentos da loja B2B (gateway).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| payment_id | VARCHAR2(40) | não | Identificador no gateway. |
| order_ref | VARCHAR2(40) | não | Pedido na loja B2B. |
| order_id | NUMBER(12) | sim | Pedido no ERP. Nulo enquanto o pedido B2B não foi replicado. |
| created_date_key | NUMBER(8) | não | Data de criação (dim_date). |
| customer_sk | NUMBER | sim | Cliente atual na data do pagamento. |
| method | VARCHAR2(10) | não | Meio de pagamento. |
| status | VARCHAR2(10) | não | Situação no gateway. |
| amount | NUMBER(14, 2) | não | Valor (R$). |
| approved_at | TIMESTAMP(6) | sim | Quando foi aprovado. |
| declined_at | TIMESTAMP(6) | sim | Quando foi recusado. |
| refunded_at | TIMESTAMP(6) | sim | Quando foi estornado. |
| source_system | VARCHAR2(30) | não | Sistema de origem (erp, b2b_store, crm, payments, supplier). |
| source_batch_id | VARCHAR2(36) | não | Lote de origem: execução que leu o ERP ou lote da raw (hub_ops.pipeline_runs). |
| load_run_id | VARCHAR2(36) | não | Execução que gravou a versão atual da linha no dw. |
| source_row_hash | RAW(32) | não | Hash da linha de origem; o MERGE só atualiza quando muda. |

### load_watermarks

*tabela* · Até onde cada carga do dw já leu da stg (ORA_ROWSCN das tabelas da stg).

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| source_name | VARCHAR2(60) | não | Tabela da stg lida pela carga. |
| last_scn | NUMBER | sim | Último ORA_ROWSCN carregado (marca d'água, ADR 0015). |
| last_run_id | VARCHAR2(36) | sim | Execução que avançou a marca. |
| updated_at | TIMESTAMP(6) | não | Quando a marca avançou. |

## hub_analytics

Resultados das rotinas analíticas diárias.

- [daily_sales_close](#daily_sales_close)
- [inventory_expiry](#inventory_expiry)
- [reconciliation_issues](#reconciliation_issues)

### daily_sales_close

*tabela* · Fechamento diário: pedidos, quantidade e valor por canal, UF e categoria.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| sales_date | DATE | não | Dia das vendas. |
| channel | VARCHAR2(10) | não | PHONE, SALES_REP ou B2B. |
| region | VARCHAR2(20) | não | Região do país. |
| state | CHAR(2) | não | UF do cliente. |
| category | VARCHAR2(40) | não | Categoria do produto. |
| orders_count | NUMBER(10) | não | Pedidos não cancelados com ao menos um item da categoria. |
| quantity | NUMBER(14) | não | Unidades vendidas, sem cancelados. |
| net_amount | NUMBER(16, 2) | não | Soma dos itens dos pedidos não cancelados. |
| cancelled_orders | NUMBER(10) | não | Pedidos cancelados. |
| cancelled_amount | NUMBER(16, 2) | não | Valor cancelado (R$). |
| run_id | VARCHAR2(36) | não | Execução que gravou a linha. |
| refreshed_at | TIMESTAMP(6) | não | Quando a linha foi gravada. |

### inventory_expiry

*tabela* · Lotes com saldo vencidos ou vencendo em 30, 60 e 90 dias, por depósito.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| snapshot_date | DATE | não | Data da foto do estoque. |
| warehouse_code | VARCHAR2(10) | não | Centro de distribuição. |
| lot_number | VARCHAR2(30) | não | Lote. |
| product_code | VARCHAR2(20) | não | Código do produto. |
| description | VARCHAR2(300) | não | Descrição do produto. |
| category | VARCHAR2(40) | não | Categoria do produto. |
| expires_on | DATE | não | Validade do lote. |
| days_to_expiry | NUMBER(6) | não | Dias até vencer (negativo = vencido). |
| expiry_bucket | VARCHAR2(10) | não | VENCIDO, 0-30, 31-60 ou 61-90. |
| qty_on_hand | NUMBER(12) | não | Unidades em estoque. |
| stock_value | NUMBER(16, 2) | não | Saldo físico do lote x preço de lista do produto. |
| run_id | VARCHAR2(36) | não | Execução que gravou a linha. |
| refreshed_at | TIMESTAMP(6) | não | Quando a linha foi gravada. |

### reconciliation_issues

*tabela* · Divergências pedido x pagamento x nota; resolved_at nulo = em aberto.

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| issue_key | VARCHAR2(80) | não | Tipo + identificador do pedido ou pagamento; não se repete. |
| issue_type | VARCHAR2(30) | não | Tipo de divergência (ver ADR 0020). |
| severity | VARCHAR2(10) | não | CRITICAL ou WARNING. |
| reference_date | DATE | não | Data do pedido ou do pagamento que originou a divergência. |
| order_id | NUMBER(12) | sim | Pedido no ERP, quando existe. |
| order_ref | VARCHAR2(40) | sim | Referência na loja B2B, quando existe. |
| payment_id | VARCHAR2(40) | sim | Pagamento no gateway, quando existe. |
| invoice_number | NUMBER(10) | sim | Nota fiscal, quando existe. |
| expected_amount | NUMBER(14, 2) | sim | Valor esperado (R$). |
| observed_amount | NUMBER(14, 2) | sim | Valor encontrado (R$). |
| description | VARCHAR2(400) | não | Explicação do problema. |
| first_detected_at | TIMESTAMP(6) | não | Primeira vez que a divergência apareceu. |
| first_run_id | VARCHAR2(36) | não | Execução que detectou primeiro. |
| last_seen_at | TIMESTAMP(6) | não | Última vez que a divergência apareceu. |
| last_run_id | VARCHAR2(36) | não | Última execução que a viu. |
| resolved_at | TIMESTAMP(6) | sim | Quando deixou de aparecer; nulo enquanto aberta. |
