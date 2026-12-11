# 0015. Marca d'água do ERP e do dw pelo ORA_ROWSCN

- Status: aceito (substitui a marca por data do ADR 0010)
- Data: 2026-12-11

## Contexto

A primeira execução do Airflow depois de um dia simulado reprovou a regra crítica
`orders_count_matches_erp`: 17 pedidos do ERP não tinham chegado ao dw.

A carga lia o que tinha `updated_at` maior que a marca d'água (menos 5 minutos de folga). Os
pedidos do dia 10 foram faturados no dia 11 até as 15:59, e a marca foi para lá. Os pedidos
criados no dia 11 tinham `updated_at` anterior, e a carga seguinte pulou 17 deles.

Marca por data só funciona se as datas sempre crescerem na ordem em que as linhas são
confirmadas. Isso falha quando a data vem da aplicação (como no simulador) e também com
transações longas: a linha recebe a hora do `update`, mas só fica visível no `commit`,
talvez depois de a carga ter passado. A folga de 5 minutos só diminui a chance.

## Decisão

- As cargas do ERP para a stg e da stg para o dw usam o `ORA_ROWSCN`: o número de mudança do
  sistema (SCN) da transação que confirmou a linha. Ele só cresce.
- A marca guarda o maior SCN lido (`last_scn`). Uma transação que confirmar depois da leitura
  recebe um SCN maior e entra na próxima carga.
- A raw continua por `raw_id` (sequência gravada pelo próprio hub).
- Um teste utPLSQL grava, numa transação autônoma, um pedido com `updated_at` no ano 2000
  depois da primeira carga, e confere que a segunda carga o encontra.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Folga maior (1 dia) | Diminui o risco, não acaba com ele, e relê muito mais. |
| Trigger no ERP gravando uma sequência | Mexe no sistema de origem, o que nem sempre é permitido. |
| CDC (GoldenGate, LogMiner, Debezium) | O correto em produção grande, mas pesado para este volume. |
| Recarga completa todo dia | Simples, mas não escala (Fase 4 trabalha 2 milhões de pedidos). |

## Consequências

- As tabelas do ERP não foram criadas com `ROWDEPENDENCIES`, então o SCN é do bloco, não da
  linha: quando uma linha muda, as outras do mesmo bloco também são relidas. O `MERGE` por hash
  ignora essas, e a conta fica em releitura, nunca em perda.
- Dentro de uma transação não confirmada o SCN não muda. Por isso os testes de SCD carregam a
  dimensão em modo backfill, e o teste do pedido atrasado usa transação autônoma.
- O SCN é do banco: se o ERP fosse outro banco, a solução seria CDC ou uma coluna de versão.
