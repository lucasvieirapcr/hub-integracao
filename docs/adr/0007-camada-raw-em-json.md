# 0007. Camada raw em JSON, uma linha por versão recebida

- Status: aceito
- Data: 2026-12-10

## Contexto

As origens mudam formato sem aviso (coluna renomeada no CSV, campo novo na API). A raw precisa
guardar o dado como chegou, permitir reprocessar e não duplicar quando a mesma carga roda
duas vezes. Ao mesmo tempo, uma versão nova do mesmo pedido ou cliente precisa entrar.

## Decisão

Cada tabela `hub_raw.*` tem as mesmas colunas de controle (`source_system`, `source_id`,
`source_updated_at`, `batch_id`, `ingested_at`) e o conteúdo em `payload JSON` (tipo nativo
do Oracle 23ai). O `payload_hash` é o SHA-256 do JSON com as chaves ordenadas. Um índice
único em `(source_id, payload_hash)` faz o `MERGE ... WHEN NOT MATCHED` ignorar o que já
existe. A validação com Pydantic acontece antes de gravar e aceita campos novos
(`extra="allow"`), mas recusa registro sem os campos obrigatórios.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Colunas tipadas já na raw | Qualquer campo novo na origem quebraria a carga. Tipar é papel do `stg` (Fase 3). |
| Uma tabela raw genérica para tudo | Mistura volumes e dificulta índice e particionamento por origem na Fase 4. |
| Substituir a linha a cada versão (upsert por `source_id`) | Perde o histórico do que chegou, que é o que permite auditar e reprocessar. |

## Consequências

- Rodar a mesma carga duas vezes não muda contagens nem somas (teste de integração).
- A raw cresce com cada versão. Na Fase 4 isso entra no estudo de particionamento.
- A conversão de centavos (APIs) para reais (ERP) fica para o `stg`, onde os tipos são
  definidos.
