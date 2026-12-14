# Hub de Integração · Distribuidora Exemplo

> Projeto educacional e de portfólio. A "Distribuidora Exemplo" e todos os seus dados são
> fictícios; os sistemas de origem são simulados. As únicas fontes externas são APIs
> públicas, usadas dentro de seus limites.

## O problema

Uma distribuidora de medicamentos tem sistemas que não conversam: um ERP em Oracle com regras
em PL/SQL, uma loja B2B com API REST, um CRM e um gateway de pagamento que mandam webhooks e
um fornecedor que manda CSV por SFTP. O fechamento de vendas é montado à mão, a carga do dia
demora horas e ninguém sabe dizer de onde veio um número do relatório. Por ser um setor
regulado (lote e validade), cada dado precisa ser rastreável até a origem.

## Diagnóstico

| O que encontrei | Consequência |
|---|---|
| Carga do dw linha a linha, com commit por linha e recarga completa todo dia | 7,3 horas para carregar um dia de 9,2 milhões de itens |
| Webhooks processados na chegada, sem controle de duplicados | Pagamento contado duas vezes; evento antigo sobrescrevendo o novo |
| Arquivo do fornecedor com uma linha ruim derrubando a carga inteira | Dia sem estoque atualizado |
| Nenhum registro de execução, qualidade ou linhagem | Erro só aparece quando a diretoria reclama do relatório |
| Pedido pago na loja que não chega ao ERP, nota de pedido estornado | Divergências descobertas no fechamento do mês |

## O que foi entregue

```mermaid
flowchart LR
    O[ERP, loja B2B, CRM,<br/>pagamentos, SFTP, BCB e IBGE] --> I[Integrações em Python<br/>retry, HMAC, inbox, quarentena]
    I --> R[(raw)] --> S[(stg)] --> D[(dw estrela)]
    D --> A[(analytics)] --> E[Relatório por e-mail<br/>até as 7h]
    D --> AI[(ai_ready<br/>visões, linhagem, vetores)]
    F{{Airflow}} -.-> I & S & D & A
    D -.métricas.-> G[Prometheus, Grafana<br/>e alertas]
```

- **Integrações resilientes**: carga incremental de 3 APIs com paginação por cursor e
  `Retry-After`; webhooks com HMAC gravados numa inbox no banco, que ignora duplicados e
  eventos fora de ordem; arquivos SFTP com detecção de encoding e quarentena por linha;
  dead letter para o que falha de vez.
- **ELT em PL/SQL**: camadas raw, stg e dw com `MERGE` incremental, processamento em lote,
  modelo estrela com cliente em SCD tipo 2 e 11 regras de qualidade que barram a carga.
- **Rotinas automáticas**: fechamento diário, conciliação pedido × pagamento × nota e
  validade de estoque, com relatório gerencial por e-mail e prazo das 7h monitorado.
- **Operação**: Airflow com novas tentativas, painéis no Grafana, oito alertas testados e um
  runbook para cada um.
- **Base para IA**: visões curadas sem dados de contato, dicionário de dados gerado do banco,
  linhagem consultável e busca por similaridade com vetores dentro do Oracle.

Como cada peça funciona: [docs/arquitetura.md](docs/arquitetura.md). Por que cada escolha:
[26 ADRs](docs/adr/).

## Resultados medidos

| Indicador | Antes | Depois | Onde está |
|---|---|---|---|
| Carga do dia na fato de itens (9,2 mi linhas) | 7,3 h | 3,3 s | [otimizacao.md](docs/otimizacao.md) |
| Reprocessar um mês | 1x | 4x mais rápido (partição mensal) | [ADR 0017](docs/adr/0017-particionamento-mensal-da-fato.md) |
| Fechamento diário de vendas | 90 s | 0,16 s | [ADR 0019](docs/adr/0019-rotinas-analiticas-em-tabelas-com-merge.md) |
| Falhas injetadas percebidas pelo hub (7 dias de caos) | - | 71 de 71, sem falso alarme | [avaliacao_caos.md](docs/avaliacao_caos.md) |
| Webhooks duplicados ignorados na mesma rodada | - | 44 de 44 | idem |
| Linhas inválidas do fornecedor em quarentena | - | 15 de 15, cada uma com o motivo | idem |
| Reexecutar qualquer carga | - | 0 linhas gravadas (idempotente) | testes de integração |
| Busca de produtos por texto livre | 8 de 16 | 12 de 16 perguntas | [avaliacao_busca.md](docs/avaliacao_busca.md) |

As verificações também pegaram erros de verdade: uma regra de qualidade barrou uma marca
d'água que perdia 17 pedidos ([ADR 0015](docs/adr/0015-marca-dagua-por-ora-rowscn.md)) e a
conferência do benchmark barrou uma versão "otimizada" que perdia 41.

## Demonstração

Roteiro de 2 minutos, com os comandos e o que mostrar em cada tela:
[docs/roteiro_demo.md](docs/roteiro_demo.md).

## Como rodar

### Requisitos

- Docker Desktop com WSL2 (Windows) e 8 GB de memória para o Docker. O Oracle usa de 2,5 a 3 GB.
- Uns 10 GB de disco livre (mais uns 3 GB para a imagem do Airflow). O Airflow soma perto de 1,5 GB de memória e só sobe com `make airflow-up`. A observabilidade soma uns 500 MB e só sobe com `make observability-up`.
- Python 3.12 e GNU Make (`winget install ezwinports.make` no Windows).

O Oracle Free limita o banco a 2 threads, 2 GB de RAM e 12 GB de dados
([ADR 0001](docs/adr/0001-imagem-oracle.md)).

### Primeira vez

```bash
make install      # .venv e dependências
make env          # .env com senhas e tokens aleatórios (só uso local)
make up           # Oracle, SFTP, APIs simuladas e receptor de webhooks
make seed         # cria os esquemas, zera e recarrega ERP, APIs e SFTP (~1 ano)
make reset-hub    # zera o hub (raw, inbox, marcas d'água); pede 'sim'
make integrate    # APIs, arquivos do SFTP, inbox de webhooks e APIs públicas
make elt          # raw/ERP -> stg -> dw e regras de qualidade
make analytics    # fechamento diário, conciliação e validade
make report       # relatório gerencial no Mailpit (http://localhost:8025)
make hub-status   # resumo do que entrou no hub
```

Depois, no dia a dia:

```bash
make simulate     # próximo dia de operação (DAYS=7 para uma semana)
make integrate    # só entra o que mudou
make elt          # idem para stg e dw
make airflow-up   # opcional: Airflow em http://localhost:8080 rodando tudo isso
make help         # todos os comandos
```

Perfis de volume em [`simulator/config.yaml`](simulator/config.yaml): `test` (31 dias),
`dev` (1 ano, ~40 mil pedidos no ERP, o padrão) e `benchmark` (2 anos, ~2,3 milhões de
pedidos). A mesma seed gera sempre os mesmos dados.

Sempre que rodar `make seed` (ou trocar de perfil com `PROFILE=test`), rode também
`make reset-hub`. O seed zera as origens, mas o hub guarda as marcas d'água da carga
anterior e, sem o reset, a carga incremental pula o histórico novo. `make reset-hub YES=1`
pula a pergunta. Os testes de integração deixam o banco no perfil `test`.

### Testando as integrações com caos, passo a passo

Com o ambiente da seção anterior no ar e o hub carregado:

1. Rodar de novo sem mudar nada. Nenhuma linha deve ser gravada (idempotência):

   ```bash
   make integrate
   ```

   Todas as linhas saem com `gravadas=0`.

2. Ligar o caos nas APIs e no simulador e simular uma semana:

   ```bash
   make up CHAOS=demo
   make simulate CHAOS=demo DAYS=7
   make integrate
   ```

   O `CHAOS=demo` usa [`simulator/chaos.demo.yaml`](simulator/chaos.demo.yaml): webhooks
   duplicados e fora de ordem, entregas que falham, 429 e 503 nas APIs, linhas inválidas,
   arquivo em cp1252, coluna renomeada e arquivo atrasado. O simulador avisa qual arquivo
   ficou retido.

3. Mandar o arquivo atrasado (troque pela data que o simulador mostrou) e integrar:

   ```bash
   make supplier-file DATE=2026-11-05
   make integrate
   ```

4. Conferir o resultado:

   ```bash
   make hub-status
   ```

   No fim do resumo aparece o gabarito do caos (o que foi injetado, em `data/chaos/`). Os
   números devem bater com o resto do resumo: duplicados do gabarito = duplicados da inbox,
   `invalid_row` = linhas em quarentena, `renamed_column` aparece no arquivo do dia,
   `out_of_order_batch` gera eventos `STALE` (o evento mais antigo não sobrescreve o mais
   novo), e a dead letter fica vazia.

5. Voltar ao normal (APIs sem caos):

   ```bash
   make up
   ```

Para ver cada passo isolado: `make sync`, `make ingest-files`, `make process-inbox`,
`make public-apis`. Se algum webhook cair na dead letter,
`python -m integrations.cli reprocess-dead-letter` tenta de novo depois da correção.

## Operação

| Situação | O que fazer |
|---|---|
| Alerta chegou por e-mail | Seção do alerta no [runbook](docs/runbook.md) |
| Reprocessar um intervalo | `make elt FROM=2026-11-01 TO=2026-11-03` ou a DAG `hub_reprocessamento_elt` |
| Webhook na dead letter | Corrigir a causa e rodar `python -m integrations.cli reprocess-dead-letter` |
| Conferir de onde veio um número | `make lineage DATE=2026-10-30 CHANNEL=B2B` |
| Ver o que entrou no hub | `make hub-status` |

## Próximos passos

- **Nuvem** (em andamento): Autonomous Database, Object Storage para os arquivos brutos e uma
  VM com o Airflow na camada gratuita da Oracle Cloud.
- **Modelo de embeddings multilíngue**: o atual foi treinado em inglês e erra frases como
  "pressão alta"; a troca é só de configuração ([ADR 0026](docs/adr/0026-busca-por-vetores-no-oracle.md)).
- **Perguntas em linguagem natural** sobre as visões da `ai_ready`, usando o dicionário de
  dados como contexto.
- **CDC no ERP** no lugar da marca d'água por `ORA_ROWSCN`, se o volume diário crescer.

## Mapa vaga × projeto

| Requisito (Analista de Automação de Dados) | Onde aparece | Fase |
|---|---|---|
| Automação, pipelines e integração entre sistemas e APIs | `integrations/`, `source_systems/`, `dags/` | 1 a 3 |
| ETL/ELT eficiente | carga incremental e idempotente na raw, na `stg` e no `dw` | 2, 3 |
| Consultas e rotinas em bancos relacionais | `database/` (packages do ERP, `MERGE`, inbox com `SKIP LOCKED`) | 1, 2 |
| Gargalos e soluções escaláveis | `docs/otimizacao.md`, `make benchmark` | 4 |
| Rotinas analíticas automatizadas e relatórios | `hub_analytics` (fechamento, conciliação, validade), relatório por e-mail com SLA | 5 |
| Monitoramento e sustentação | Prometheus, Grafana, alertas testados, runbook, `make chaos-eval` | 5 |
| Modernização e suporte a IA | camada `hub_ai_ready`, dicionário gerado do banco, linhagem consultável, busca com `VECTOR` | 6 |
| Python para dados, automações e APIs | `simulator/`, `integrations/`, FastAPI | 1, 2 |
| SQL e PL/SQL | packages, `MERGE`, `BULK COLLECT`/`FORALL`, SCD 2, transação autônoma, utPLSQL | 1, 3 |
| Cloud | Oracle Cloud Free Tier (em andamento) | 6 |
| Orquestradores | Airflow 3 (`dags/`), com ADR comparando Prefect e cron | 3 |
| Git e código limpo | GitHub Actions (ruff, mypy, pytest, build), ADRs, PRs | 1 em diante |

## Testes

| Comando | O que roda |
|---|---|
| `make lint` | ruff e mypy estrito |
| `make test` | 129 testes pytest sem rede, incluindo a ordem das etapas do ELT, retry/429, HMAC, duplicados, fora de ordem, quarentena conferida com o gabarito do caos, cache, prazo do SLA, montagem do relatório, métricas do exporter, pontuação do caos, dicionário, linhagem e avaliação da busca |
| `make test-alerts` | regras de alerta com `promtool` e configuração do Alertmanager |
| `make test-dags` | carrega as DAGs na imagem do Airflow e confere dependências, pools e novas tentativas |
| `make test-plsql` | utPLSQL dos packages do ERP, das cargas da stg e do dw (SCD 2, fora de ordem, rejeição, idempotência, backfill, pedido com data atrasada, linhagem, qualidade) e das rotinas analíticas (cancelados, idempotência, prazos e resolução das divergências, faixas de validade) |
| `make test-integration` | contra os containers: comentários em todas as colunas, linhagem que confere com o relatório, leitor da `ai_ready` sem acesso ao dw, vetores idempotentes (pula sem o modelo); idempotência do ERP e das integrações, webhook duplicado e fora de ordem, dead letter (zera o ERP para o perfil `test`); benchmark no perfil `test` conferindo que todas as versões chegam ao mesmo resultado (pula se a origem grande estiver carregada) |

## Estrutura

```
simulator/         dados sintéticos, carga do ERP, simulação diária, caos
source_systems/    APIs simuladas (b2b_store, crm, payments)
integrations/      clientes de API, receptor de webhooks, inbox, SFTP, APIs públicas, ELT, CLI
benchmark/         geração da origem grande e medição das versões da carga (Fase 4)
analytics/         rotinas analíticas, relatório gerencial e envio com SLA (Fase 5)
observability/     exporter, Prometheus, alertas, Alertmanager, painéis do Grafana, avaliação do caos
ai_ready/          dicionário de dados, linhagem e busca por similaridade (Fase 6)
dags/              DAGs do Airflow
orchestration/     imagem do Airflow com o pacote do hub
database/          usuários, ERP, raw/int/stg/dw/ops/analytics/ai_ready, log de erros, linhagem, testes utPLSQL
scripts/           .env local, utPLSQL, apoio ao Makefile
tests/             unit/ e integration/
docs/adr/          decisões de arquitetura
docs/arquitetura.md como funciona, camada por camada
docs/runbook.md    o que fazer em cada alerta
docs/roteiro_demo.md demonstração em 2 minutos
```
