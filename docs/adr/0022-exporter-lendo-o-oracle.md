# 0022. Métricas por um exporter que lê o Oracle

- Status: aceito
- Data: 2026-12-14

## Contexto

Tudo que importa para operar o hub já está no Oracle: execuções (`hub_ops.pipeline_runs`),
qualidade, inbox, dead letter, arquivos, conciliação e envio do relatório. Faltava ver isso
ao longo do tempo e ser avisado quando algo dá errado. As etapas rodam em processos curtos
(CLI e tarefas do Airflow), que terminam antes de qualquer coleta.

## Decisão

- Um exporter próprio (`observability/exporter.py`, `prometheus-client`) roda consultas
  curtas a cada coleta e devolve gauges com prefixo `hub_`. O Prometheus coleta a cada 30 s.
- O exporter conecta como `hub_monitor`, um usuário só com `SELECT` nas tabelas de operação.
- A única tabela nova é `hub_ops.integration_calls`: o cliente HTTP conta chamadas, código e
  latência, e a etapa grava uma linha por código ao terminar, mesmo quando falha.
- Métricas do próprio Airflow (tarefas, duração das DAGs, scheduler) vêm do statsd do
  Airflow, traduzido pelo `statsd-exporter`.
- Uma falha de leitura não derruba o exporter: ele devolve `hub_exporter_db_up 0`, que tem
  alerta próprio, e reconecta na coleta seguinte.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Pushgateway (cada etapa empurra as métricas ao terminar) | Duplicaria o que já está no banco, e um push perdido some sem aviso. O Pushgateway também guarda o último valor para sempre, o que esconde etapa que parou de rodar. |
| Métricas dentro de cada processo, com `/metrics` | Os processos duram segundos; o Prometheus não chega a coletar. |
| Grafana lendo o Oracle direto | O plugin do Oracle no Grafana é pago (Enterprise), e alertas e histórico ficariam presos no painel. |
| OpenTelemetry com coletor | Mais peças para o mesmo resultado num projeto local; fica como evolução se os traces passarem a importar. |

## Consequências

- O Oracle continua a fonte da verdade; o Prometheus só guarda a série no tempo.
- Cada coleta custa umas 12 consultas pequenas (cerca de 1 s com o banco local). Com mais
  volume, as consultas de 24 horas precisariam de índice por data ou de uma tabela de resumo.
- Métrica nova = consulta nova no exporter, coberta por teste com banco falso.
