# 0012. Linhagem e regras de qualidade gravadas no banco

- Status: aceito
- Data: 2026-12-11

## Contexto

Quem olha um número no dw precisa saber de qual lote ele veio, e o pipeline precisa parar
quando o dw deixa de bater com o ERP.

## Decisão

- Toda linha de stg e dw tem `source_system`, `source_batch_id` e `load_run_id`.
- Cada carga grava em `hub_audit.lineage` a tabela de destino, a origem, o lote e quantas
  linhas gravou.
- `hub_ops.pkg_data_quality.run_checks` grava cada regra em `hub_ops.data_quality_results`
  com o valor observado e o limite. Regras CRITICAL (contagem e valor dos pedidos iguais ao
  ERP, itens somando o total, chaves sem órfãos, uma versão atual por cliente, versões sem
  sobreposição) fazem `make dq` sair com erro. Regras WARNING (pedido B2B pago que não chegou
  ao ERP, valor pago diferente do pedido, estoque vencido) só avisam.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Great Expectations / Soda | Mais uma ferramenta e mais um runtime para checar dados que já estão no Oracle. |
| Só contar linhas no fim | Não pega item órfão nem versão de cliente sobreposta. |

## Consequências

- A linhagem cresce a cada execução; a limpeza por idade fica para a Fase 5.
- O aviso de estoque vencido aparece de propósito: o simulador deixa lotes vencerem.
