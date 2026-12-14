# Hub de Integração · Distribuidora Exemplo

> Projeto educacional e de portfólio. A "Distribuidora Exemplo" e todos os seus dados são
> fictícios; os sistemas de origem são simulados. As únicas fontes externas são APIs
> públicas, usadas dentro de seus limites.

Uma distribuidora de medicamentos com sistemas que não conversam: ERP em Oracle com regras em
PL/SQL, loja B2B com API REST, CRM e gateway de pagamento que mandam webhooks e um fornecedor
que manda CSV por SFTP. Este projeto é a camada que integra tudo isso, automatiza as rotinas e
deixa os dados prontos para análise.

## Andamento

| Fase | Conteúdo | Status |
|---|---|---|
| 1 | Fundação e sistemas de origem simulados | concluída |
| 2 | Integrações: APIs, webhooks, SFTP, APIs públicas | concluída |
| 3 | ELT, PL/SQL e orquestração (Airflow) | concluída |
| 4 | Gargalos e otimização com benchmark | concluída |
| 5 | Rotinas analíticas e observabilidade | concluída |
| 6 | Nuvem, base para IA e acabamento | base para IA pronta; nuvem e acabamento a fazer |

## Arquitetura

```
Loja B2B (REST)   CRM (webhooks)   Pagamentos (webhooks)   Fornecedor (SFTP/CSV)   BCB e IBGE
      │                 │                  │                       │                    │
      ▼                 └──────┬───────────┘                       ▼                    ▼
 api_sync.py          webhook_receiver.py ─► inbox.py        supplier_files.py    public_apis.py
 cursor, 429, retry    HMAC, inbox, dedup, fora de ordem     quarentena           cache
      └─────────────────────────┴───────────────┬───────────────────┴────────────────────┘
                                                ▼
                     Oracle: hub_raw (JSON, uma linha por versão) ──► hub_stg ──► hub_dw
                     hub_int: inbox, estado, marcas d'água, quarentena, dead letter
                     hub_ops: pipeline_runs, report_deliveries (SLA)
                                                ▼
                     hub_analytics: fechamento diário, conciliação, validade
                                                ▼
                     relatório gerencial (e-mail HTML até as 7h; Mailpit local)
```

As origens mandam tudo para a `hub_raw`, os packages PL/SQL levam os dados para a `hub_stg`
e o `hub_dw`, as rotinas de `hub_analytics` fecham o dia e o relatório sai por e-mail. O
Airflow agenda e acompanha tudo.

## Fase 2: integrações

Tudo em `integrations/`, rodando por `python -m integrations.cli` ou pelo Makefile.

| Origem | Como chega | O que o hub faz |
|---|---|---|
| Loja B2B, CRM, pagamentos (API) | `make sync` | Carga incremental por marca d'água (`updated_since`), paginação por cursor, limite de requisições do nosso lado, retry com backoff e `Retry-After`. Backfill com `SINCE=2026-01-01`. |
| CRM e pagamentos (webhooks) | receptor na porta 8004 | Valida HMAC e janela de 5 min, grava na inbox e responde 200. Duplicado é ignorado pelo `event_id`; evento antigo que chega depois não sobrescreve o mais novo. |
| Fornecedor (SFTP) | `make ingest-files` | Não relê arquivo já carregado, detecta UTF-8 ou cp1252, aceita coluna renomeada, manda linha inválida para a quarentena com o motivo e carrega o resto. |
| Banco Central e IBGE | `make public-apis` | Séries do SGS (dólar, Selic, IPCA) e municípios, com cache em disco e chamadas espaçadas. |

Falha depois de todas as tentativas vai para `hub_int.dead_letter`. Cada execução fica em
`hub_ops.pipeline_runs` com linhas lidas, gravadas e rejeitadas.

Testei ligando o caos do simulador (duplicados, fora de ordem, quedas, arquivo atrasado,
coluna renomeada, encoding errado, linhas inválidas). O hub ignorou os 6 webhooks
duplicados que o simulador mandou e pôs na quarentena exatamente as 9 linhas inválidas
registradas no gabarito, cada uma com o motivo certo. Rodar tudo de novo não mudou nenhuma
contagem.

As decisões estão nos ADRs [0006](docs/adr/0006-webhooks-com-inbox.md),
[0007](docs/adr/0007-camada-raw-em-json.md) e
[0008](docs/adr/0008-limites-e-cache-das-chamadas-externas.md).

## Fase 3: ELT em PL/SQL

`make elt` roda as cargas raw/ERP → `hub_stg` → `hub_dw` e depois as regras de qualidade.
As transformações estão nos packages do banco; `integrations/elt.py` só chama na ordem e
registra cada etapa.

| Peça | Onde | O que faz |
|---|---|---|
| `pkg_load_stg` | `database/stg/` | JSON da raw e tabelas do ERP para tabelas tipadas. `MERGE` incremental por marca d'água, `BULK COLLECT` + `FORALL ... SAVE EXCEPTIONS` nas fontes grandes, linha inválida em `stg_rejects`. |
| `pkg_load_dw` | `database/dw/` | Modelo estrela. `dim_customer` em SCD tipo 2; o pedido aponta para a versão do cliente da data em que foi criado. Foto diária do estoque por faixa de validade. |
| `pkg_data_quality` | `database/ops/` | 11 regras gravadas em `hub_ops.data_quality_results`. Regra crítica reprovada faz `make dq` sair com erro. |
| Linhagem | `hub_audit.lineage` | Cada carga grava destino, origem, lote e linhas gravadas. |

Na carga cheia (perfil `dev`) entram 41 mil pedidos com 164 mil itens, 12,9 mil pedidos B2B
e 1.153 clientes, em cerca de 16 segundos. Rodar de novo grava zero linhas em todas as
etapas. Backfill de um intervalo: `make elt FROM=2026-11-01 TO=2026-11-03` (não mexe na
marca d'água).

A primeira execução pelo Airflow achou um bug: a marca d'água por `updated_at` perdeu 17
pedidos cujo horário era anterior ao de faturamentos já lidos. A regra crítica de qualidade
barrou a execução, e a carga passou a usar o `ORA_ROWSCN` (o SCN do commit), que só cresce
([ADR 0015](docs/adr/0015-marca-dagua-por-ora-rowscn.md)), com um teste que reproduz o caso.

Decisões nos ADRs [0009](docs/adr/0009-modelo-do-dw-e-scd2-no-cliente.md) a
[0012](docs/adr/0012-linhagem-e-qualidade-no-banco.md) e 0015. Os conceitos de PL/SQL usados estão em
[`docs/conceitos-oracle.md`](docs/conceitos-oracle.md).

### Orquestração com Airflow

`make airflow-up` sobe o Airflow 3 (perfil `airflow` do compose) em http://localhost:8080.
Usuário `admin`; a senha sai em `make airflow-password`.

| DAG | Quando | O que faz |
|---|---|---|
| `hub_integracao_diaria` | todo dia às 6h UTC (3h de Brasília) | Ingestão em paralelo (uma tarefa por API, SFTP, inbox, BCB, IBGE) → stg em paralelo → dw respeitando dimensões antes dos fatos → regras de qualidade → rotinas analíticas → relatório gerencial. |
| `hub_reprocessamento_elt` | manual, com `date_from` e `date_to` | Refaz stg e dw do intervalo sem mexer nas marcas d'água. |

As tarefas só chamam `integrations/orchestration.py`; a mesma lógica roda pela CLI sem o
Airflow. Novas tentativas com espera crescente, pools para limitar o uso do Oracle e das
APIs, e regra crítica de qualidade reprovada falha a execução. Decisões nos ADRs
[0013](docs/adr/0013-airflow-local.md) e [0014](docs/adr/0014-airflow-prefect-cron.md).

## Fase 4: gargalos e otimização

Benchmark da carga da fato de itens com 2,3 milhões de pedidos e 9,2 milhões de itens, num
esquema separado (`hub_bench`), da versão linha a linha até a incremental com índices, e o
reprocessamento de um mês em tabela comum contra particionada. Fora do banco, a busca de
pedidos na API em série contra assíncrona com limite de concorrência. Cada versão confere o
resultado com as outras; números, planos de execução e esperas em
[`docs/otimizacao.md`](docs/otimizacao.md).

A carga do dia caiu de 7,3 horas (linha a linha, projetada) para 3,3 segundos (incremental),
o reprocessamento de um mês ficou 4x mais rápido com partição e a consulta do mês, 10x. A
conferência também barrou uma versão "otimizada" que perdia 41 pedidos.

```bash
make benchmark-data   # gera a origem (uma vez; dezenas de minutos, alguns GB)
make benchmark        # roda as versões do banco (hub_bench.bench_results) e a da API
```

Decisões nos ADRs [0016](docs/adr/0016-benchmark-em-esquema-separado.md),
[0017](docs/adr/0017-particionamento-mensal-da-fato.md) e
[0018](docs/adr/0018-busca-assincrona-com-limite.md).

## Fase 5: rotinas analíticas e relatório gerencial

Três rotinas em PL/SQL (`database/analytics/`) leem o dw e gravam tabelas em
`hub_analytics` com `MERGE`. Rodar de novo o mesmo dia não grava nada.

| Rotina | O que entrega |
|---|---|
| Fechamento diário | Pedidos, unidades e valor por dia, canal, região/UF e categoria, separando cancelados. Recalcula os últimos 7 dias, porque cancelamentos chegam atrasados. |
| Conciliação | Divergências pedido x pagamento x nota, cada uma com data da primeira detecção e da resolução: pago na loja e ausente no ERP, pedido sem pagamento, valor diferente, faturado com pagamento recusado, estorno com nota ativa, pedido sem nota no prazo. |
| Validade | Lotes com saldo vencidos ou vencendo em 30, 60 e 90 dias, com o valor em estoque. |

O relatório gerencial é a última tarefa da DAG diária. Sai em HTML (tabelas e gráfico de
barras que funciona em qualquer cliente de e-mail) e em texto puro. Também vai para o Slack
ou o Teams, se houver webhook no `.env`. Localmente o e-mail cai no **Mailpit**
(http://localhost:8025), sem sair da máquina. Cada envio fica em `hub_ops.report_deliveries`
com o prazo das 7h de Brasília e se foi cumprido. O envio é um por dia: reenviar exige
`FORCE=1` e não muda o horário que conta para o SLA.

```bash
make analytics            # fechamento, conciliação e validade (FROM/TO para um intervalo)
make report               # relatório do dia no Mailpit; FORCE=1 reenvia
```

Medindo a primeira versão, o fechamento levava 90 s por causa de um `NOT EXISTS`
correlacionado. Reescrito como anti-join, caiu para 0,16 s (detalhes no ADR 0019). Decisões
nos ADRs [0019](docs/adr/0019-rotinas-analiticas-em-tabelas-com-merge.md),
[0020](docs/adr/0020-conciliacao-com-ciclo-de-vida.md) e
[0021](docs/adr/0021-relatorio-por-email-com-sla.md).

### Observabilidade: painéis, alertas e caos medido

```bash
make observability-up     # exporter, Prometheus, Alertmanager e Grafana (perfil "observability")
make test-alerts          # testa as regras de alerta com promtool
make chaos-eval DAYS=7    # liga todas as falhas, roda o hub e mede o que foi percebido
```

Um exporter (`observability/exporter.py`) lê as tabelas de operação no Oracle a cada 30 s
com um usuário só de leitura e expõe métricas para o Prometheus. O Airflow manda as dele por
statsd. No **Grafana** (http://localhost:3000) há quatro painéis: pipelines e SLA do
relatório, integrações (chamadas por código HTTP, latência, 429, inbox, dead letter),
arquivos do fornecedor e qualidade/conciliação/validade.

Oito alertas, com teste do `promtool`, chegam por e-mail no Mailpit: etapa com falha, SLA
das 7h perdido, regra crítica de qualidade reprovada, arquivo do fornecedor há mais de 26 h,
dead letter acima do limite, divergência crítica na conciliação, excesso de 429 e exporter
sem acesso ao banco. Cada um tem uma seção no [runbook](docs/runbook.md) com o que fazer.

O `make chaos-eval` cruza o gabarito do caos com o que o hub registrou. Na última rodada
(7 dias), **71 de 71 falhas avaliáveis foram percebidas, sem falso alarme**
([resultado](docs/avaliacao_caos.md)). Decisões nos ADRs
[0022](docs/adr/0022-exporter-lendo-o-oracle.md),
[0023](docs/adr/0023-alertas-e-paineis-versionados.md) e
[0024](docs/adr/0024-avaliacao-da-deteccao-com-gabarito.md).

## Fase 6: base pronta para IA

O esquema `hub_ai_ready` é a porta de entrada para análise e IA: visões estáveis sobre o dw
(produtos, clientes, pedidos, itens, fechamento diário, validade e divergências), sem chaves
técnicas e sem dados de contato dos clientes. O usuário `hub_ai_reader` lê essas visões e
não enxerga o dw.

```bash
make dictionary                         # docs/data_dictionary.md a partir dos comentários do banco
make lineage DATE=2026-10-30 CHANNEL=B2B  # de onde veio o valor vendido no dia
make ai-model-download ai-model ai-embed  # modelo de embeddings (~117 MB) e vetores dos produtos
make ai-search Q="remédio para dor de cabeça"
make ai-eval                            # acerto da busca em 16 perguntas conhecidas
```

- **Dicionário de dados** ([docs/data_dictionary.md](docs/data_dictionary.md)): gerado dos
  `COMMENT ON` do dw, das rotinas analíticas e da camada `ai_ready`. Um teste falha se
  aparecer coluna sem comentário.
- **Linhagem**: o valor de um dia e canal no relatório é recalculado no dw e cada pedido é
  ligado à carga do dw, à da stg e ao lote de origem (leitura do ERP ou integração da loja).
- **Busca por similaridade**: vetores das descrições de produtos no tipo `VECTOR` do Oracle,
  calculados dentro do banco por um modelo ONNX (all-MiniLM-L12-v2). Um glossário das
  categorias em linguagem simples levou o acerto de 8 para **12 de 16 perguntas**
  ([resultado](docs/avaliacao_busca.md)).

Decisões nos ADRs [0025](docs/adr/0025-camada-ai-ready-e-dicionario.md) e
[0026](docs/adr/0026-busca-por-vetores-no-oracle.md).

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
| Cloud | Oracle Cloud Free Tier | 6 |
| Orquestradores | Airflow 3 (`dags/`), com ADR comparando Prefect e cron | 3 |
| Git e código limpo | GitHub Actions (ruff, mypy, pytest, build), ADRs, PRs | 1 em diante |

## Requisitos

- Docker Desktop com WSL2 (Windows) e 8 GB de memória para o Docker. O Oracle usa de 2,5 a 3 GB.
- Uns 10 GB de disco livre (mais uns 3 GB para a imagem do Airflow). O Airflow soma perto de 1,5 GB de memória e só sobe com `make airflow-up`. A observabilidade soma uns 500 MB e só sobe com `make observability-up`.
- Python 3.12 e GNU Make (`winget install ezwinports.make` no Windows).

O Oracle Free limita o banco a 2 threads, 2 GB de RAM e 12 GB de dados
([ADR 0001](docs/adr/0001-imagem-oracle.md)).

## Como rodar

Primeira vez:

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

## Testando a Fase 2 passo a passo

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

## Sistemas de origem (Fase 1)

- **ERP** (esquema `erp`): clientes, produtos com lote e validade, estoque por CD, pedidos e
  notas. Regras em packages: preço por tabela e vigência (`pkg_pricing`), reserva FEFO com
  `SELECT ... FOR UPDATE` (`pkg_stock`), ciclo do pedido e nota por lote (`pkg_order`). Erros
  vão para `hub_audit.error_log` em transação autônoma. Conceitos em
  [docs/conceitos-oracle.md](docs/conceitos-oracle.md).
- **Loja B2B** (8001), **CRM** (8002) e **Pagamentos** (8003): FastAPI com token, paginação
  por cursor, 429 com `Retry-After` e webhooks assinados (`X-Signature: t=...,v1=HMAC`). Docs
  em `http://127.0.0.1:800X/docs`.
- **Fornecedor** (SFTP 2222): `inbox/fornecedor_AAAAMMDD.csv` com `;`, vírgula decimal e
  datas `dd/mm/aaaa`. O envio grava com nome temporário e renomeia no fim.
- **Caos controlado**: [`simulator/chaos.yaml`](simulator/chaos.yaml) liga cada problema
  separadamente e registra o que foi injetado em `data/chaos/` (gabarito). Começa desligado;
  `CHAOS=demo` liga tudo.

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
docs/runbook.md    o que fazer em cada alerta
```
