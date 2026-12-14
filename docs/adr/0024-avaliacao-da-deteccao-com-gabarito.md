# 0024. Avaliação da detecção pelo gabarito do caos

- Status: aceito
- Data: 2026-12-14

## Contexto

Desde a Fase 1 o simulador injeta falhas e grava cada uma num gabarito
(`data/chaos/*.jsonl`). Faltava medir se o hub percebe essas falhas, quanto demora e se
acusa problema onde não há.

## Decisão

- `make chaos-eval` sobe as APIs com `simulator/chaos.eval.yaml` (todas as falhas ligadas,
  com probabilidades maiores para ter amostra), simula N dias, roda integrações, ELT e
  rotinas, e volta as APIs para o caos normal no fim.
- `observability/chaos_eval.py` cruza cada injeção feita depois do início com o sinal que o
  hub deixa no banco: linha em quarentena, encoding no `file_log`, duplicado ignorado,
  evento antigo marcado `STALE`, 503 registrado, divergência `B2B_NOT_IN_ERP`.
- Também conta o contrário: sinais sem injeção correspondente. Quarentena, arquivo recusado,
  divergência crítica ou regra crítica sem falha injetada é **falso alarme**. Erro HTTP que o
  caos não injetou (API pública fora, conexão recusada) é **falha real** e fica numa lista à
  parte: o hub registrou certo.
- Lote fora de ordem que não chegou a inverter eventos da mesma entidade conta como "sem
  efeito", e divergência ainda no prazo de 1 dia como "no prazo": nos dois casos não havia
  o que detectar.
- O resultado vai para `docs/avaliacao_caos.md`.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Medir pelos alertas disparados | Vários alertas têm janela de horas (arquivo atrasado: 26 h); a avaliação levaria dias. O banco é o mesmo sinal que os alertas leem. |
| Testes de integração com uma falha por vez | Já existem para cada mecanismo; aqui a ideia é ver todas juntas, como na operação. |

## Consequências

- A taxa de detecção é medida, não declarada. Uma regressão (por exemplo, a quarentena parar
  de registrar a linha) aparece como queda na taxa.
- Latência injetada não é falha: entra só como informação (maior latência por origem).
- O caos usa sorteio com seed fixa, mas a ordem das chamadas varia; os números mudam um pouco
  a cada rodada.
