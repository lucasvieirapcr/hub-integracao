# Arquitetura

Como o hub funciona, camada por camada. O resumo para quem decide está no
[README](../README.md); as razões de cada escolha estão nos [ADRs](adr/).

## Visão geral

```mermaid
flowchart LR
    subgraph Origens
        ERP[(ERP Oracle<br/>packages PL/SQL)]
        B2B[Loja B2B<br/>API REST]
        CRM[CRM<br/>webhooks]
        PAY[Pagamentos<br/>webhooks]
        SFTP[Fornecedor<br/>CSV por SFTP]
        PUB[BCB e IBGE<br/>APIs públicas]
    end
    subgraph Integracao[Integração em Python]
        SYNC[api_sync<br/>cursor, 429, retry]
        WH[webhook_receiver<br/>HMAC e inbox]
        FILES[supplier_files<br/>quarentena]
        CACHE[public_apis<br/>cache]
    end
    subgraph Oracle[Oracle 26ai]
        RAW[(hub_raw<br/>JSON por versão)]
        INT[(hub_int<br/>inbox, dead letter)]
        STG[(hub_stg<br/>tipado)]
        DW[(hub_dw<br/>estrela, SCD 2)]
        AN[(hub_analytics<br/>fechamento, conciliação, validade)]
        AI[(hub_ai_ready<br/>visões, linhagem, vetores)]
        OPS[(hub_ops e hub_audit<br/>execuções, qualidade, linhagem)]
    end
    B2B --> SYNC --> RAW
    CRM --> WH
    PAY --> WH --> INT --> RAW
    SFTP --> FILES --> RAW
    PUB --> CACHE --> RAW
    ERP --> STG
    RAW --> STG --> DW --> AN --> AI
    DW --> AI
    AN --> REL[Relatório por e-mail<br/>até as 7h]
    AIRFLOW{{Airflow}} -.agenda.-> Integracao
    AIRFLOW -.agenda.-> Oracle
    OPS --> EXP[exporter] --> PROM[Prometheus] --> GRAF[Grafana]
    PROM --> ALERT[Alertmanager] --> MAIL[e-mail]
```

As origens mandam tudo para a `hub_raw`. Os packages PL/SQL levam os dados para a
`hub_stg` e o `hub_dw`, as rotinas de `hub_analytics` fecham o dia e o relatório sai por
e-mail. A `hub_ai_ready` expõe visões curadas para análise e IA. O Airflow agenda tudo, e
cada etapa grava sua execução em `hub_ops`, que o Prometheus acompanha.

### Esquemas

| Esquema | Papel |
|---|---|
| `erp` | ERP simulado: clientes, produtos, lotes, estoque, pedidos e notas, com regras em packages |
| `hub_raw` | Dados como chegaram (JSON), uma linha por versão, com lote e hash |
| `hub_int` | Inbox de webhooks, estado das integrações, marcas d'água, quarentena e dead letter |
| `hub_stg` | Dados tipados e deduplicados; rejeitos em `stg_rejects` |
| `hub_dw` | Modelo estrela: fatos de pedidos, itens, pagamentos e estoque; cliente em SCD tipo 2 |
| `hub_analytics` | Fechamento diário, conciliação e validade |
| `hub_ai_ready` | Visões estáveis sem dados de contato, dicionário, linhagem e vetores |
| `hub_ops` / `hub_audit` | Execuções, chamadas externas, qualidade, entregas do relatório, linhagem e log de erros |
| `hub_monitor` | Usuário só de leitura do exporter |

Cada esquema é um usuário do Oracle; quem só lê (exporter, leitor da `ai_ready`) recebe só `select`.

## Componentes

### Sistemas de origem (Fase 1)

- **ERP** (esquema `erp`): clientes, produtos com lote e validade, estoque por CD, pedidos e
  notas. Regras em packages: preço por tabela e vigência (`pkg_pricing`), reserva FEFO com
  `SELECT ... FOR UPDATE` (`pkg_stock`), ciclo do pedido e nota por lote (`pkg_order`). Erros
  vão para `hub_audit.error_log` em transação autônoma. Conceitos em
  [docs/conceitos-oracle.md](conceitos-oracle.md).
- **Loja B2B** (8001), **CRM** (8002) e **Pagamentos** (8003): FastAPI com token, paginação
  por cursor, 429 com `Retry-After` e webhooks assinados (`X-Signature: t=...,v1=HMAC`). Docs
  em `http://127.0.0.1:800X/docs`.
- **Fornecedor** (SFTP 2222): `inbox/fornecedor_AAAAMMDD.csv` com `;`, vírgula decimal e
  datas `dd/mm/aaaa`. O envio grava com nome temporário e renomeia no fim.
- **Caos controlado**: [`simulator/chaos.yaml`](../simulator/chaos.yaml) liga cada problema
  separadamente e registra o que foi injetado em `data/chaos/` (gabarito). Começa desligado;
  `CHAOS=demo` liga tudo.

### Integrações (Fase 2)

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

As decisões estão nos ADRs [0006](adr/0006-webhooks-com-inbox.md),
[0007](adr/0007-camada-raw-em-json.md) e
[0008](adr/0008-limites-e-cache-das-chamadas-externas.md).

### ELT em PL/SQL (Fase 3)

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
([ADR 0015](adr/0015-marca-dagua-por-ora-rowscn.md)), com um teste que reproduz o caso.

Decisões nos ADRs [0009](adr/0009-modelo-do-dw-e-scd2-no-cliente.md) a
[0012](adr/0012-linhagem-e-qualidade-no-banco.md) e 0015. Os conceitos de PL/SQL usados estão em
[`docs/conceitos-oracle.md`](conceitos-oracle.md).

#### Orquestração com Airflow

`make airflow-up` sobe o Airflow 3 (perfil `airflow` do compose) em http://localhost:8080.
Usuário `admin`; a senha sai em `make airflow-password`.

| DAG | Quando | O que faz |
|---|---|---|
| `hub_integracao_diaria` | todo dia às 6h UTC (3h de Brasília) | Ingestão em paralelo (uma tarefa por API, SFTP, inbox, BCB, IBGE) → stg em paralelo → dw respeitando dimensões antes dos fatos → regras de qualidade → rotinas analíticas → relatório gerencial. |
| `hub_reprocessamento_elt` | manual, com `date_from` e `date_to` | Refaz stg e dw do intervalo sem mexer nas marcas d'água. |

As tarefas só chamam `integrations/orchestration.py`; a mesma lógica roda pela CLI sem o
Airflow. Novas tentativas com espera crescente, pools para limitar o uso do Oracle e das
APIs, e regra crítica de qualidade reprovada falha a execução. Decisões nos ADRs
[0013](adr/0013-airflow-local.md) e [0014](adr/0014-airflow-prefect-cron.md).

### Gargalos e otimização (Fase 4)

Benchmark da carga da fato de itens com 2,3 milhões de pedidos e 9,2 milhões de itens, num
esquema separado (`hub_bench`), da versão linha a linha até a incremental com índices, e o
reprocessamento de um mês em tabela comum contra particionada. Fora do banco, a busca de
pedidos na API em série contra assíncrona com limite de concorrência. Cada versão confere o
resultado com as outras; números, planos de execução e esperas em
[`docs/otimizacao.md`](otimizacao.md).

A carga do dia caiu de 7,3 horas (linha a linha, projetada) para 3,3 segundos (incremental),
o reprocessamento de um mês ficou 4x mais rápido com partição e a consulta do mês, 10x. A
conferência também barrou uma versão "otimizada" que perdia 41 pedidos.

```bash
make benchmark-data   # gera a origem (uma vez; dezenas de minutos, alguns GB)
make benchmark        # roda as versões do banco (hub_bench.bench_results) e a da API
```

Decisões nos ADRs [0016](adr/0016-benchmark-em-esquema-separado.md),
[0017](adr/0017-particionamento-mensal-da-fato.md) e
[0018](adr/0018-busca-assincrona-com-limite.md).

### Rotinas analíticas e relatório gerencial (Fase 5)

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
nos ADRs [0019](adr/0019-rotinas-analiticas-em-tabelas-com-merge.md),
[0020](adr/0020-conciliacao-com-ciclo-de-vida.md) e
[0021](adr/0021-relatorio-por-email-com-sla.md).

#### Observabilidade: painéis, alertas e caos medido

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
sem acesso ao banco. Cada um tem uma seção no [runbook](runbook.md) com o que fazer.

O `make chaos-eval` cruza o gabarito do caos com o que o hub registrou. Na última rodada
(7 dias), **71 de 71 falhas avaliáveis foram percebidas, sem falso alarme**
([resultado](avaliacao_caos.md)). Decisões nos ADRs
[0022](adr/0022-exporter-lendo-o-oracle.md),
[0023](adr/0023-alertas-e-paineis-versionados.md) e
[0024](adr/0024-avaliacao-da-deteccao-com-gabarito.md).

### Base pronta para IA (Fase 6)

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

- **Dicionário de dados** ([docs/data_dictionary.md](data_dictionary.md)): gerado dos
  `COMMENT ON` do dw, das rotinas analíticas e da camada `ai_ready`. Um teste falha se
  aparecer coluna sem comentário.
- **Linhagem**: o valor de um dia e canal no relatório é recalculado no dw e cada pedido é
  ligado à carga do dw, à da stg e ao lote de origem (leitura do ERP ou integração da loja).
- **Busca por similaridade**: vetores das descrições de produtos no tipo `VECTOR` do Oracle,
  calculados dentro do banco por um modelo ONNX (all-MiniLM-L12-v2). Um glossário das
  categorias em linguagem simples levou o acerto de 8 para **12 de 16 perguntas**
  ([resultado](avaliacao_busca.md)).

Decisões nos ADRs [0025](adr/0025-camada-ai-ready-e-dicionario.md) e
[0026](adr/0026-busca-por-vetores-no-oracle.md).
