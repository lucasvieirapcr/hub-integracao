# Roteiro de demonstração (2 minutos)

Para apresentar o hub numa entrevista ou gravar um vídeo curto. Cada bloco tem a tela, o
que dizer e o tempo.

## Antes de começar

Com o hub carregado (perfil `dev`, um ano de dados; ver "Como rodar" no README):

```bash
make airflow-up observability-up
make airflow-password                 # senha do admin
make report FORCE=1                   # relatório do dia no Mailpit
make ai-model ai-embed                # se o modelo ainda não estiver carregado
```

Deixe abertas: o README no GitHub, o Airflow (http://localhost:8080) na DAG
`hub_integracao_diaria`, o Grafana (http://localhost:3000) no painel de integrações, o
Mailpit (http://localhost:8025) e um terminal na pasta do projeto.

## Roteiro

**0:00 a 0:15 · O problema** (README, tabela "Diagnóstico")

> "Uma distribuidora de medicamentos com cinco sistemas que não conversam. O fechamento era
> feito à mão, a carga do dia levava horas e ninguém sabia de onde vinha cada número."

**0:15 a 0:35 · A solução rodando** (Airflow, visão em grade da DAG)

> "Todo dia às 3h o Airflow puxa as APIs, os webhooks, o arquivo do fornecedor e os dados do
> Banco Central e do IBGE, carrega stg e dw no Oracle com PL/SQL e só segue se as regras de
> qualidade passarem."

**0:35 a 0:55 · Resiliência medida** (Grafana, painel de integrações; depois
`docs/avaliacao_caos.md`)

> "Liguei falhas de propósito por uma semana: webhooks duplicados e fora de ordem, API fora
> do ar, linhas inválidas. O hub percebeu 71 de 71, sem nenhum alarme falso, e nenhum dado
> foi duplicado."

**0:55 a 1:15 · Gargalo resolvido** (`docs/otimizacao.md`, tabela da carga do dia)

> "A versão ingênua, linha a linha, levaria 7,3 horas para 9,2 milhões de itens. Medindo uma
> melhoria por vez, cheguei a 3,3 segundos com carga incremental. A conferência entre as
> versões ainda barrou uma 'otimização' que perdia 41 pedidos."

**1:15 a 1:35 · Relatório e rastreabilidade** (Mailpit, depois o terminal)

```bash
make lineage DATE=2026-10-30 CHANNEL=B2B
```

> "O relatório chega antes das 7h, e o prazo é monitorado. Qualquer número dele eu recalculo
> no dw e ligo à carga e ao lote de origem."

**1:35 a 1:50 · Pronto para IA** (terminal)

```bash
make ai-search Q="remédio para dor de cabeça"
```

> "As visões curadas não têm dados de contato, o dicionário é gerado do próprio banco e a
> busca por similaridade roda com vetores dentro do Oracle."

**1:50 a 2:00 · Fechamento** (README, "Resultados medidos")

> "Tudo com testes no GitHub Actions e uma decisão registrada para cada escolha. O próximo
> passo é a nuvem da Oracle."

## Se algo der errado ao vivo

- Airflow não sobe: mostre a mesma execução pela CLI com `make integrate elt`.
- Grafana vazio: os números do caos estão em `docs/avaliacao_caos.md`.
- Busca sem modelo: o resultado registrado está em `docs/avaliacao_busca.md`.
