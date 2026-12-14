# 0021. Relatório gerencial por e-mail com SLA registrado no banco

- Status: aceito
- Data: 2026-12-14

## Contexto

A diretoria quer o relatório do dia anterior até as 7h. É preciso enviar, provar que foi
enviado no prazo e não mandar duas vezes quando o Airflow tentar de novo. Localmente,
nenhum e-mail pode sair da máquina.

## Decisão

- O relatório é a última tarefa da DAG diária, depois da qualidade e das rotinas.
- E-mail em HTML com versão em texto puro. O gráfico de barras é feito com células de
  tabela, porque Gmail e Outlook bloqueiam SVG e imagens embutidas por padrão.
- Envio por SMTP. Localmente vai para o Mailpit, uma caixa de entrada de teste no compose
  (`http://localhost:8025`). Slack ou Teams recebem um resumo quando há um webhook
  configurado no `.env`.
- `hub_ops.report_deliveries` guarda uma linha por dia: prazo em UTC (7h de Brasília),
  horário do envio, canais e `sla_met`. O envio é idempotente por dia. Reenviar exige
  `--force` e não muda o horário do primeiro envio, que é o que conta para o SLA.
- A tarefa do Airflow não tem novas tentativas automáticas: o envio pode ter saído antes de
  a falha acontecer. Reenviar é decisão de quem opera (runbook).

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| `EmailOperator` / SLA nativo do Airflow | O SLA por tarefa saiu no Airflow 3, e o registro ficaria só no banco do Airflow; no Oracle, os painéis e o histórico leem do mesmo lugar que o resto. |
| Gráfico em imagem (matplotlib, PNG anexo) | Dependência pesada a mais, e imagem anexada aparece bloqueada em muitos clientes. |
| Servidor SMTP real (Gmail, SES) no ambiente local | Exige credenciais e pode mandar e-mail de verdade a partir de um projeto de testes. |

## Consequências

- O SLA perdido aparece em `report_deliveries` (e, na Fase 5b, vira alerta).
- Se a qualidade reprovar uma regra crítica, o relatório não sai e o SLA é perdido de
  propósito: é melhor avisar do que mandar número errado.
- Em produção basta trocar `SMTP_HOST`, usuário, senha e `SMTP_STARTTLS` no `.env`.
