# 0023. Alertas no Prometheus e painéis versionados no repositório

- Status: aceito
- Data: 2026-12-14

## Contexto

Os alertas precisam chegar a alguém, ser testáveis e não depender de cliques numa interface.
Localmente, nenhuma notificação pode sair da máquina.

## Decisão

- Regras em `observability/prometheus/alerts.yml`, com testes do `promtool`
  (`alerts_test.yml`, `make test-alerts`). Cada alerta aponta para a seção dele no
  [runbook](../runbook.md).
- Alertmanager envia e-mail para o Mailpit, o mesmo do relatório (ADR 0021). Alertas
  críticos repetem a cada hora; avisos, a cada 4 horas. Um alerta crítico de uma etapa cala
  o aviso da mesma etapa.
- O Grafana sobe com a fonte de dados e os quatro painéis provisionados a partir de arquivos.
  Os JSON são gerados por `observability/build_dashboards.py` (`make dashboards`), em vez de
  exportados da interface. Leitura anônima; editar exige o admin do `.env`.
- Tudo fica no perfil `observability` do compose: quem só quer as integrações não sobe nada
  disso.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Alertas do Grafana | Funcionam, mas ficam no banco do Grafana e não têm teste de unidade como o `promtool`. |
| Painéis exportados da interface | JSON de milhares de linhas, difícil de revisar num PR; qualquer ajuste vira diff ilegível. |
| Notificação no Slack ou Teams | Exige webhook real. Fica pronto no Alertmanager trocando o receiver, sem mudar regra. |

## Consequências

- Mudar um limite é um PR com teste.
- Os painéis só mudam pelo gerador; ajuste feito na interface do Grafana não é salvo
  (`allowUiUpdates: false`), de propósito.
- Grafana na porta 3000 por padrão (`GRAFANA_PORT` no `.env` se estiver ocupada).
