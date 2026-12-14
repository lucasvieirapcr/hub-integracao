# 0019. Rotinas analíticas gravadas em tabelas com MERGE

- Status: aceito
- Data: 2026-12-14

## Contexto

A Fase 5 pede três rotinas diárias: fechamento de vendas por canal, região e categoria,
conciliação pedido x pagamento x nota e posição de estoque por validade. O relatório das 7h
e os painéis leem esses números todos os dias, e a conciliação precisa lembrar desde quando
cada divergência existe.

## Decisão

- Esquema próprio, `hub_analytics`, que só lê o dw. Package `pkg_analytics` com o mesmo
  contrato das cargas (`p_run_id`, `p_from`/`p_to`, `p_commit`, linhas lidas, gravadas e
  rejeitadas), chamado pelo Python e registrado em `hub_ops.pipeline_runs`.
- O resultado fica em tabelas (`daily_sales_close`, `reconciliation_issues`,
  `inventory_expiry`) gravadas com `MERGE`. O `when matched` só atualiza quando algum valor
  mudou, então rodar de novo o mesmo dia não grava nada.
- O fechamento recalcula os últimos 7 dias, porque pedidos e cancelamentos chegam
  atrasados. Combinação que deixou de existir no intervalo é apagada.
- Sem datas, a referência é o último dia com pedidos no dw, e não o relógio: o histórico
  simulado fica no passado e o backfill funciona do mesmo jeito.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Views sobre o dw | Recalculam tudo a cada leitura do relatório e dos painéis, e não guardam desde quando uma divergência existe. |
| Visões materializadas com refresh | O refresh completo apaga e regrava; o rápido exige logs de materialização em todas as tabelas do dw. O `MERGE` dá o mesmo resultado com controle do que mudou. |
| Calcular no Python (pandas) | Traz milhares de linhas para fora do banco só para agregar; contraria o ADR 0010. |

## Consequências

- O fechamento grava uma linha por combinação de dia, canal, UF e categoria. Somar
  `orders_count` entre categorias conta o mesmo pedido mais de uma vez; o total de pedidos do
  relatório vem do `fct_orders`.
- A primeira versão do `delete` das combinações antigas usava `NOT EXISTS` correlacionado e
  levava 90 s. Com `NOT IN` sobre colunas sem nulos, o Oracle faz um anti-join e o
  fechamento cai para 0,16 s.
- Três tabelas a mais para manter. Todas podem ser reconstruídas do dw com
  `make analytics FROM=... TO=...`.
