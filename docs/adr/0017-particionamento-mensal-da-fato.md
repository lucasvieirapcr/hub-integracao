# 0017. Particionamento mensal da fato de itens

- Status: aceito
- Data: 2026-12-11

## Contexto

O reprocessamento de um mês (correção de preço, pedido reaberto, backfill) na fato de itens
sem partição vira `delete` das linhas do mês seguido de `insert`. Com milhões de linhas, o
`delete` gera undo e redo para cada linha e mantém os índices linha a linha. A consulta do
total de um mês também lê a tabela inteira, a não ser que exista um índice por data e o
otimizador o escolha.

## Decisão

- `fct_order_lines_part` particionada por intervalo mensal de `order_date`
  (`interval (numtoyminterval(1, 'MONTH'))`). O Oracle cria a partição do mês na primeira
  linha que chega; não há rotina de manutenção.
- Reprocessar um mês = `alter table ... truncate partition for (date 'AAAA-MM-01') update
  indexes` + `insert /*+ append */` só do mês. A partição inexistente (ORA-02149) é tratada
  como mês vazio.
- Índice local por `order_id`, que acompanha cada partição e não precisa ser reconstruído
  quando uma partição é truncada.
- A comparação com a tabela comum fica no benchmark (`docs/otimizacao.md`), com a mesma
  conferência de resultado das outras versões.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Tabela comum com índice por data | Resolve a leitura do mês, mas o reprocessamento continua sendo `delete` linha a linha. |
| Partição por lista (um valor por mês) | Exige criar cada partição à mão; o intervalo faz isso sozinho. |
| Partição por `hash` de `order_id` | Espalha a carga, mas não ajuda nem a poda por mês nem o truncate de um mês. |
| Subpartição por status | Complica a manutenção sem consulta que precise dela. |

## Consequências

- O mês vira unidade de carga: truncar e inserir com `append` não gera undo das linhas
  apagadas e grava acima da marca de nível alto da partição.
- `truncate partition` é DDL: faz commit implícito e pede um lock exclusivo rápido. Não dá
  para misturar com outra transação aberta, e no volume pequeno o custo fixo do DDL pesa
  mais que o ganho (ver "quando não vale a pena" em `docs/otimizacao.md`).
- Consulta sem filtro de data não ganha nada; com filtro em função da coluna
  (`trunc(order_date)`) a poda pode não acontecer.
- O Oracle Free inclui o particionamento; em edições pagas, é uma opção licenciada à parte.
