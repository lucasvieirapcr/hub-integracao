# Avaliação da detecção de falhas (caos)

Execução de 14/12/2026 15:10 a 15:11 UTC: 7 dia(s) simulados com
`simulator/chaos.eval.yaml` (todas as falhas ligadas). Gerado por `make chaos-eval`;
o gabarito é `data/chaos/*.jsonl` e os sinais vêm do banco.

**Resultado: 71 de 71 falhas avaliáveis percebidas (100%), 0 falso(s) alarme(s).**

| Falha injetada | Injetadas | Percebidas | Taxa | Tempo até perceber (mediana) | Como o hub percebe |
|---|---:|---:|---:|---:|---|
| Linha inválida no CSV | 15 | 15 | 100% | 24 s | linha em hub_int.file_quarantine |
| Encoding diferente no CSV | 1 | 1 | 100% | - | file_log com o encoding detectado |
| Webhook duplicado | 44 | 44 | 100% | - | duplicate_count > 0 na inbox (ignorado) |
| Webhooks fora de ordem | 8 (7 sem efeito) | 1 | 100% | - | evento antigo marcado STALE na inbox |
| API fora do ar (503) | 3 | 3 | 100% | - | resposta 503 em hub_ops.integration_calls |
| Pedido B2B pago que não chegou ao ERP | 8 (1 ainda no prazo de 1 dia) | 7 | 100% | 36 s | divergência B2B_NOT_IN_ERP na conciliação |

Como ler:

- **Tempo até perceber** só é medido onde o banco guarda o momento da detecção
  (quarentena e conciliação). Duplicados e 503 são tratados na hora, na própria chamada.
- **Sem efeito**: lote fora de ordem em que nenhum evento antigo chegou depois de um
  mais novo da mesma entidade; não há o que detectar.
- **No prazo**: pedido pago no último dia simulado; a conciliação só acusa depois de 1 dia.
- **Arquivo atrasado**: a ausência fica registrada na hora; o alerta
  `ArquivoDoFornecedorAtrasado` dispara depois de 26 h sem arquivo, fora desta janela.
- **Latência** (1 chamadas atrasadas de propósito) não é falha:
  as chamadas terminam com sucesso. Maior latência registrada por origem: b2b_store 1.456 ms, crm 24 ms, payments 44 ms.

## Falsos alarmes

Nenhum.

Também apareceram 1 divergência(s) B2B_NOT_IN_ERP de falhas injetadas
numa rodada anterior, que só venceram o prazo de 1 dia agora: detecção certa, fora da contagem.

## Falhas reais fora do caos

Erros que o caos não injetou, mas aconteceram de verdade e o hub registrou (não são falsos
alarmes). As chamadas foram refeitas pelas novas tentativas do cliente HTTP.

Nenhuma.
