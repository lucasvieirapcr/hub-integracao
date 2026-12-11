# 0018. Busca assíncrona com limite de concorrência e de requisições

- Status: aceito
- Data: 2026-12-11

## Contexto

O sync das APIs (ADR 0008) faz uma chamada por vez. Na paginação por cursor isso é
obrigatório, porque cada página depende do cursor da anterior. Já buscar o detalhe de
muitos pedidos por id são chamadas independentes: em série, o tempo é a soma das latências
de rede. O ADR 0008 deixou o paralelismo para esta fase, medindo o ganho contra o limite de
cada origem.

## Decisão

- `integrations/async_http.py`: cliente `httpx.AsyncClient` com dois limites separados.
  - Concorrência (`asyncio.Semaphore`): quantas chamadas ficam abertas ao mesmo tempo.
  - Ritmo (`AsyncThrottle`): o início das chamadas é espaçado para ficar em 90% do limite
    por minuto da origem, somando todas as tarefas.
- 429, 5xx e erro de conexão são repetidos como no cliente síncrono (`Retry-After` quando
  existe, senão espera exponencial com jitter). Outros 4xx não.
- `get_many` devolve as respostas na ordem da entrada.
- A paginação por cursor continua no cliente síncrono.
- A medição (V6 em `docs/otimizacao.md`) usa a API da loja B2B no mesmo processo, com o
  limite dela ligado e uma latência fixa por chamada no lugar da rede.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Threads (`ThreadPoolExecutor`) com o cliente síncrono | Funciona para poucas chamadas, mas cada uma prende uma thread enquanto espera; o `asyncio` espera centenas com uma só. |
| Só o semáforo, sem controle de ritmo | Com concorrência alta, passa do limite da origem, toma 429 e perde tempo esperando o `Retry-After`. |
| Paralelizar as páginas por faixa de data | Possível, mas troca o cursor (que a origem garante) por faixas que podem perder ou repetir registros. |

## Consequências

- O ganho é limitado pelo menor dos dois: concorrência ÷ latência, ou o limite da origem.
  Com limite baixo, assíncrono e síncrono levam quase o mesmo tempo.
- Duas formas de chamar API no projeto. A assíncrona só entra onde as chamadas são
  independentes e numerosas.
