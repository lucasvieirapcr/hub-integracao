# Registros de decisão de arquitetura (ADRs)

Cada decisão técnica relevante tem um registro curto: o contexto, o que foi decidido, as
alternativas consideradas e as consequências (inclusive as ruins).

| ADR | Decisão | Fase |
|---|---|---|
| [0001](0001-imagem-oracle.md) | Imagem `gvenzl/oracle-free` (26ai, variante full) para o Oracle local | 1 |
| [0002](0002-nomes-dos-esquemas.md) | Esquemas com prefixo `hub_` | 1 |
| [0003](0003-armazenamento-dos-sistemas-simulados.md) | Cada API simulada guarda seus dados num SQLite próprio | 1 |
| [0004](0004-ferramentas-python-e-qualidade.md) | venv + pip, ruff, mypy estrito, pytest; sqlfluff só na Fase 3 | 1 |
| [0005](0005-carga-historica-e-simulacao-diaria.md) | Histórico em massa (array DML) e dia a dia pelos packages | 1 |
| [0006](0006-webhooks-com-inbox.md) | Webhooks gravados numa inbox no Oracle e processados depois | 2 |
| [0007](0007-camada-raw-em-json.md) | Camada raw em JSON, uma linha por versão recebida | 2 |
| [0008](0008-limites-e-cache-das-chamadas-externas.md) | Limite do nosso lado, retry com Retry-After e cache das APIs públicas | 2 |
| [0009](0009-modelo-do-dw-e-scd2-no-cliente.md) | Camadas stg e dw, modelo estrela e SCD tipo 2 no cliente | 3 |
| [0010](0010-transformacoes-em-plsql.md) | Transformações em PL/SQL dentro do banco; Python só orquestra | 3 |
| [0011](0011-rejeicao-por-linha-com-save-exceptions.md) | Rejeição por linha com `FORALL ... SAVE EXCEPTIONS` | 3 |
| [0012](0012-linhagem-e-qualidade-no-banco.md) | Linhagem e regras de qualidade gravadas no banco | 3 |
| [0013](0013-airflow-local.md) | Airflow 3 local com `LocalExecutor`, num perfil separado do compose | 3 |
| [0014](0014-airflow-prefect-cron.md) | Airflow em vez de Prefect ou cron | 3 |
| [0015](0015-marca-dagua-por-ora-rowscn.md) | Marca d'água do ERP e do dw pelo `ORA_ROWSCN` | 3 |
| [0016](0016-benchmark-em-esquema-separado.md) | Benchmark num esquema separado, com origem simplificada | 4 |
| [0017](0017-particionamento-mensal-da-fato.md) | Particionamento mensal da fato de itens | 4 |
| [0018](0018-busca-assincrona-com-limite.md) | Busca assíncrona com limite de concorrência e de requisições | 4 |
| [0019](0019-rotinas-analiticas-em-tabelas-com-merge.md) | Rotinas analíticas gravadas em tabelas com `MERGE` | 5 |
| [0020](0020-conciliacao-com-ciclo-de-vida.md) | Conciliação como divergências abertas e resolvidas | 5 |
| [0021](0021-relatorio-por-email-com-sla.md) | Relatório por e-mail (Mailpit local) com SLA registrado no banco | 5 |

## Modelo

```markdown
# NNNN. Título

- Status: proposto | aceito | substituído por NNNN
- Data: AAAA-MM-DD

## Contexto
## Decisão
## Alternativas consideradas
## Consequências
```
