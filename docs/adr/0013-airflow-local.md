# 0013. Airflow 3 local com LocalExecutor, num perfil separado do compose

- Status: aceito
- Data: 2026-12-11

## Contexto

As rotinas (integrações, ELT e qualidade) já rodam pela CLI e pelo Makefile, mas alguém
precisa agendar, repetir o que falhou, mostrar o histórico e permitir reprocessar um
intervalo sem abrir um terminal. O PC de desenvolvimento tem cerca de 7,5 GB para o Docker, e
o Oracle sozinho usa quase 3 GB.

## Decisão

- Apache Airflow 3.4 com `LocalExecutor`: as tarefas rodam como subprocessos do scheduler,
  sem Celery nem Redis. Metadados num Postgres próprio.
- Serviços: `airflow-postgres`, `airflow-init` (migra o banco e cria os pools),
  `airflow-apiserver` (interface e API), `airflow-scheduler` e `airflow-dag-processor`. Sem
  triggerer, porque nenhuma tarefa é *deferrable*.
- Tudo no perfil `airflow` do compose: `make up` continua subindo só as origens e o Oracle, e
  `make airflow-up` liga o orquestrador.
- A imagem estende a oficial e instala o pacote do hub com a versão do Airflow fixada, para
  as dependências do hub não trocarem as dele.
- As DAGs só ligam tarefas. Cada tarefa chama uma função de `integrations/orchestration.py`,
  que não importa o Airflow e é testada com pytest.
- Pools `oracle` (4) e `apis` (4) limitam quantas tarefas usam cada recurso ao mesmo tempo.
  Cada sync de API é uma tarefa, para uma origem lenta não segurar as outras.
- Usuários pelo *simple auth manager*; a senha do `admin` é gerada na primeira subida
  (`make airflow-password`).

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| `CeleryExecutor` (compose oficial completo) | Redis, workers e flower a mais, sem ganho num único computador. |
| `airflow standalone` | Bom para experimentar, mas junta tudo num processo e não mostra como o Airflow roda de verdade. |
| Lógica dentro das DAGs | Fica presa ao Airflow e só pode ser testada com ele instalado. |

## Consequências

- Subir o Airflow soma perto de 1,5 GB de memória; por isso ele não sobe junto com o resto.
- Sem `FERNET_KEY`: o projeto não guarda conexões no Airflow (as credenciais vêm do `.env`
  como variáveis de ambiente).
- Na nuvem (Fase 6) o mesmo compose roda numa VM; trocar de executor só muda a configuração.
- `max_active_runs=1` impede duas execuções da mesma DAG ao mesmo tempo, mas a diária e o
  reprocessamento podem se cruzar. A marca d'água por SCN (ADR 0015) mantém o resultado
  correto; para não disputar o Oracle, o reprocessamento deve rodar fora do horário da diária.
