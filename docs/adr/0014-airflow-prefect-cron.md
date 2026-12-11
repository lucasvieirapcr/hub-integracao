# 0014. Airflow em vez de Prefect ou cron

- Status: aceito
- Data: 2026-12-11

## Contexto

O hub tem cerca de 25 etapas com dependências entre si (as integrações antes da stg, as
dimensões antes dos fatos, a qualidade no fim), precisa repetir o que falha e reprocessar
datas antigas sob demanda. A vaga cita orquestradores.

## Decisão

Apache Airflow, com duas DAGs:

- `hub_integracao_diaria` (todo dia às 6h): ingestão em paralelo, stg em paralelo, dw
  respeitando as dependências entre dimensões e fatos, e as regras de qualidade no fim.
  Regra crítica reprovada falha a tarefa, sem novas tentativas.
- `hub_reprocessamento_elt` (manual): recebe `date_from` e `date_to` e refaz stg e dw do
  intervalo sem mexer nas marcas d'água.

## Alternativas consideradas

| Opção | Pontos a favor | Por que não aqui |
|---|---|---|
| Prefect | Fluxos em Python puro, menos peças para subir, bom para tarefas dinâmicas | Menos comum nas vagas de dados no Brasil; a interface e o servidor seriam outra coisa a manter. |
| cron (no servidor ou em nuvem) + Makefile | Simples, sem servidor | Sem dependência entre etapas, sem novas tentativas por etapa, sem histórico nem reprocessamento pela interface. |
| Dagster | Bom com ativos de dados e linhagem | Exigiria remodelar o projeto em ativos; a linhagem já está no banco. |

## Consequências

- Mais um sistema para operar (banco de metadados, atualizações do Airflow).
- A CLI continua funcionando sem o Airflow; o orquestrador só agenda e acompanha.
- Se o Airflow sair um dia, as funções de `integrations/orchestration.py` servem para
  qualquer outro orquestrador.
