# Gargalos e otimização da carga do dw

Benchmark da carga da fato de itens de pedido com 2,3 milhões de pedidos e 9,2 milhões de
itens, do jeito mais ingênuo ao otimizado. Cada versão muda uma coisa em relação à anterior
e todas terminam com o mesmo conteúdo, conferido por uma assinatura (contagem, soma dos
valores e soma de um hash por linha).

## Cenário

O dw tem tudo até a véspera do último dia do histórico. No dia medido chegam 1.533 pedidos
novos e 2.256 pedidos são faturados. A pergunta é: quanto custa levar esse dia para o dw?

| Origem | Linhas |
|---|---|
| `src_orders` | 2.303.268 |
| `src_order_items` | 9.215.930 |
| Pedidos do dia medido | 1.533 novos + 2.256 faturados |

Ambiente: Oracle 26ai Free num container Docker, limitado a 2 threads e 2 GB de memória, num
notebook. Os números valem para comparar as versões entre si, não como tempo de produção.

## Como foi medido

- `make benchmark-data` gera a origem com o simulador (seed fixa) no esquema `hub_bench`
  (ADR 0016). `make benchmark` roda as medições.
- Antes de cada repetição o dw volta ao estado da véspera (`pkg_bench.reset_fct`, fora do
  cronômetro).
- Três repetições por versão; vale a mediana.
- A V0 é interrompida aos 180 segundos e a duração é projetada pelo ritmo medido (as linhas
  são todas parecidas, então o ritmo é estável).
- Para cada versão: duração, linhas lidas e gravadas, plano real (`DBMS_XPLAN.DISPLAY_CURSOR`,
  em [`docs/benchmark/plans/`](benchmark/plans/)) e as maiores esperas da sessão
  (`V$SESSION_EVENT`).

## Versões

| Versão | O que muda |
|---|---|
| V0 | Recarga completa linha a linha: apaga tudo, três consultas por linha nas dimensões (a de data com `trunc()` na coluna), `insert` e `commit` por linha. Sem índices. |
| V1 | Mesma recarga completa, em blocos de 10 mil linhas (`BULK COLLECT` + `FORALL`), junções na consulta e um `commit` no fim. |
| V2 | Um `MERGE` sobre a origem inteira; só grava a linha cujo hash mudou. |
| V3 | Incremental: só os pedidos com `trunc(updated_at) >= trunc(marca)`, ainda sem índices. |
| V4 | Mesmo filtro da V3 sem função na coluna (`updated_at >= trunc(marca)`) e os índices certos (origem, dimensões e fato). |
| V4b | Incremental pelo `ORA_ROWSCN`, como o pipeline real (ADR 0015). |
| M1 | Reprocessar um mês na tabela comum: `delete` + `insert`. |
| M2 | Reprocessar um mês na tabela particionada: `truncate partition` + `insert /*+ append */` (ADR 0017). |
| Q1 / Q2 | Total de um mês na tabela comum e na particionada. |
| V6 | Fora do banco: buscar 200 pedidos por id na API da loja B2B, em série e em paralelo (4 e 16 chamadas abertas), com 100 ms de latência por chamada e dois limites da origem (600 e 6.000 por minuto) (ADR 0018). |

## Resultados

![Mediana por versão](benchmark/tempos.svg)

### Carga do dia (9,2 milhões de linhas na fato, 3.789 pedidos alterados)

| Versão | Mediana | Ganho sobre a V0 | Linhas lidas | Maiores esperas / observação |
|---|---:|---:|---:|---|
| V0 linha a linha | 7,3 h (projetada) | 1x | 9,2 mi | interrompida aos 180 s; `log file sync` de um commit por linha |
| V1 BULK COLLECT + FORALL | 25,6 min | 17x | 9,2 mi | recarga completa, um commit |
| V2 MERGE com hash | 6,5 min | 68x | 9,2 mi | lê tudo, grava só o que mudou |
| V3 incremental, `trunc()` na coluna, sem índices | 3,3 s | 7.980x | 3.789 pedidos | varreduras completas com hash join, tudo em memória |
| V4 incremental, filtro sem função, com índices | 14,1 s | 1.870x | 3.789 pedidos | mais lenta que a V3 (ver abaixo) |
| V4b incremental pelo `ORA_ROWSCN` | 4,3 s | 6.130x | 3.789 pedidos | `free buffer waits` 10,9 s na 1ª repetição |

### Reprocessar um mês (08/2026, cerca de 400 mil linhas)

| Versão | Mediana | Ganho | Observação |
|---|---:|---:|---|
| M1 tabela comum: `delete` + `insert` | 11,6 s | 1x | `delete` pelo índice de data; `log buffer space` 3,9 s (redo de cada linha apagada) |
| M2 particionada: `truncate partition` + `insert /*+ append */` | 2,9 s | 4,0x | sem undo das linhas apagadas, gravação direta |
| Q1 total do mês, tabela comum | 0,37 s | 1x | `TABLE ACCESS FULL` nas 9,2 mi de linhas |
| Q2 total do mês, particionada | 0,04 s | 10x | `PARTITION RANGE ITERATOR`: lê só a partição do mês |

### Busca na API (V6, 200 pedidos, 100 ms de latência por chamada)

| Limite da origem | Em série | 4 em paralelo | 16 em paralelo |
|---|---:|---:|---:|
| 600 por minuto | 24,9 s | 22,2 s | 22,2 s |
| 6.000 por minuto | 24,1 s | 6,3 s (3,8x) | 2,4 s (10x) |

Todas as versões terminaram com a mesma assinatura da fato (9.215.930 linhas, soma dos
valores e soma do hash por linha iguais). Planos completos em
[`docs/benchmark/plans/`](benchmark/plans/).

### Notas honestas sobre a medição

- O notebook suspendeu durante a 2ª repetição da V1 (log de energia do Windows: espera das
  10:32 às 14:36). Ela foi descartada; a V1 é a mediana das duas repetições válidas.
- A 1ª repetição de cada versão costuma ser mais lenta (dados ainda fora do cache), por isso
  vale a mediana. M1 teve uma repetição de 68 s, provavelmente por gravação do redo em disco
  ao mesmo tempo; a mediana a ignora.
- O PC reiniciou depois da V4; V4b e o mês foram medidos numa segunda execução, a partir do
  mesmo estado (`reset_fct`).

## O que os números dizem

1. **O maior ganho é parar de trabalhar linha a linha** (V0 → V1, 17x) e **parar de reler o
   que não mudou** (V2 → V3, 118x). Nenhum índice chega perto disso.
2. **Incremental exige uma marca d'água certa.** A primeira versão da V4 usava
   `updated_at > marca` e a conferência barrou: 41 pedidos faturados logo depois da
   meia-noite (UTC) tinham horário anterior à marca (00:09:27), vinda de um pedido lançado
   tarde na véspera. É o mesmo bug que o pipeline real teve na Fase 3 (ADR 0015). Rápido e
   errado não conta.
3. **Partição compensa quando o mês é a unidade de trabalho**: apagar um mês vira DDL
   (4x mais rápido) e a consulta do mês lê só a partição (10x).
4. **Assíncrono só ajuda se a origem deixar**: com 600 chamadas por minuto o teto é o limite,
   e 16 chamadas abertas levam o mesmo tempo que 4.

## Quando não vale a pena

- **Índice para ler pouco de uma tabela que cabe na memória.** A V4 foi mais lenta que a V3.
  O plano mostra que a única diferença está na fato: a V3 varre as 9,2 mi de linhas em
  sequência (com o cache quente, poucos segundos) e a V4 busca cerca de 15 mil linhas uma a
  uma pelo `UX_FCT_LINES`, em blocos espalhados, além de manter os índices a cada linha
  gravada. Criar os índices levou de 300 a 526 s. Índice vale quando a tabela é bem maior que
  a memória ou a consulta é muito seletiva e frequente.
- **Partição em tabela pequena.** No perfil `test` (921 linhas), M2 levou 0,63 s contra
  0,08 s da M1: o `truncate partition` é DDL, faz commit implícito e espera o banco descartar
  os blocos do objeto (`enq: RO - fast object reuse`). Abaixo de alguns milhões de linhas, o
  `delete` simples ganha.
- **`ORA_ROWSCN` não tem índice.** A V4b sempre lê a tabela de pedidos inteira; aqui custa
  poucos segundos, mas cresce com a tabela. Em troca, não perde registro (ADR 0015). Com
  bilhões de linhas, a saída seria uma coluna de controle preenchida pelo banco (trigger ou
  `ROWDEPENDENCIES` + log de alterações).
- **Paralelismo contra uma API com limite baixo.** Mais conexões só fazem a origem devolver
  429; o ganho é zero (V6 com 600/min).
- **`BULK COLLECT` quando não há lógica em PL/SQL entre ler e gravar.** Um `insert ... select`
  ou `merge` faz o mesmo sem trazer as linhas para a memória do PL/SQL.

## Como reproduzir

```bash
make db-setup         # cria o esquema hub_bench
make benchmark-data   # ~2,3 mi de pedidos; dezenas de minutos e alguns GB
make benchmark        # todas as etapas, a API e o gráfico; a V0 é interrompida aos 180 s
```

Etapas separadas: `python -m benchmark run --stages incremental,month` (as etapas são
`full`, `incremental`, `rowscn` e `month`). Uma rodada completa leva algumas horas; mantenha
o computador na tomada e sem suspensão.
