# 0016. Benchmark num esquema separado, com origem simplificada

- Status: aceito
- Data: 2026-12-11

## Contexto

A Fase 4 mede a carga do dw com cerca de 2,3 milhões de pedidos e 9 milhões de itens. O
ERP e o dw do dia a dia têm alguns milhares, e o Airflow roda sobre eles. Carregar o volume
do benchmark ali deixaria todo o resto lento e misturaria o teste com os dados de trabalho.

## Decisão

- Esquema `hub_bench` numa tablespace própria (`bench`, até 8 GB), criado pelo `make db-setup`.
- Origem simplificada: `src_orders` e `src_order_items` com as colunas que a carga usa, e
  dimensões só com a chave. Os dados vêm do simulador (`ActivityGenerator`, mesma seed), não
  de geradores aleatórios em SQL, para terem a mesma distribuição do projeto.
- O último dia do histórico é o "dia medido": o dw de referência (`fct_baseline`) tem tudo
  até a véspera; depois entram os pedidos do dia e os faturamentos feitos nele. Toda medição
  começa de `fct_baseline` (`pkg_bench.reset_fct`, fora do cronômetro).
- Cada medição confere o resultado com uma assinatura (contagem, soma dos valores e soma de
  um hash por linha). Versão rápida que muda o resultado não conta.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Medir no `hub_dw` | Misturaria dados de teste com os de trabalho e travaria o Airflow. |
| Outro container Oracle | Dobra a memória; o Oracle Free já usa ~2 GB. |
| Gerar os dados em SQL (`connect by level`) | Mais rápido, mas distribuição artificial (todo cliente igual, todo dia igual). |

## Consequências

- A carga medida é menor que a real (sem SCD 2, sem pagamentos), mas as técnicas são as
  mesmas e os ganhos são comparáveis.
- Gerar a origem leva dezenas de minutos e ocupa alguns GB; `make benchmark-data` só é
  preciso uma vez.
- O teste de integração do benchmark usa o perfil `test` e se recusa a apagar a origem grande.
