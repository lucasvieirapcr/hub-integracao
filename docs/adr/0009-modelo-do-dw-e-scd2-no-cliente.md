# 0009. Camadas stg e dw, modelo estrela e SCD tipo 2 no cliente

- Status: aceito
- Data: 2026-12-11

## Contexto

A raw guarda cada versão recebida em JSON (ADR 0007), e o ERP guarda o estado atual em
tabelas relacionais. Para análise é preciso juntar as duas coisas: um cliente aparece no ERP
(condições comerciais) e no CRM (cadastro, segmento, contato), um pedido B2B só vira pedido
do ERP depois de pago, e o segmento do cliente muda com o tempo.

## Decisão

- `hub_stg`: uma linha por entidade, já tipada e com o valor mais recente de cada origem.
  Cada tabela tem `source_system`, `source_batch_id`, `load_run_id`, `loaded_at` e o hash da
  linha.
- Cliente com dono por campo: o ERP manda em tabela de preço, CD, limite de crédito, ativo e
  CNPJ; o CRM manda em nomes, tipo, cidade, segmento e contato. Cliente que só existe no CRM
  entra com `is_erp_customer = 'N'`.
- `hub_dw`: modelo estrela com `dim_date`, `dim_customer`, `dim_product`, `dim_lot` e os fatos
  `fct_orders`, `fct_order_items`, `fct_payments` e `fct_inventory_daily` (foto diária).
- `dim_customer` é SCD tipo 2 para segmento, tipo, cidade, estado e tabela de preço: a versão
  atual é fechada (`valid_to`) e uma nova é aberta. Contato, e-mail, telefone e nome são tipo
  1 (atualizam a versão atual). Um índice único parcial garante uma só versão atual.
- O fato de pedido aponta para a versão do cliente vigente na data de criação do pedido.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Dimensão só com o estado atual | Venda por segmento de um mês passado mudaria a cada alteração no CRM. |
| SCD 2 em todas as colunas | Troca de telefone criaria versão nova sem valor para análise. |
| Tabela única larga para o BI | Mais simples no começo, mas repete dados e não guarda histórico. |

## Consequências

- Consultas ao cliente precisam filtrar `is_current = 'Y'` ou usar o intervalo de vigência.
- A primeira versão de cada cliente vale desde 1900-01-01, para pedidos antigos acharem uma
  versão.
- Mudar quais colunas são tipo 2 exige recalcular o histórico da dimensão.
