# 0008. Limite do nosso lado, retry com Retry-After e cache das APIs públicas

- Status: aceito
- Data: 2026-12-10

## Contexto

A loja B2B, o CRM e o gateway limitam requisições (429 com `Retry-After`) e às vezes caem
(503). As APIs do Banco Central e do IBGE são públicas e sem limite documentado, então
precisam ser usadas com cuidado. Os dados do IBGE quase não mudam, e as séries do BCB mudam
no máximo uma vez por dia.

## Decisão

- `integrations/http.py` espaça as chamadas para ficar em 90% do limite de cada origem.
- 429, 500, 502, 503, 504 e erro de conexão são repetidos com `tenacity`. Quando existe
  `Retry-After`, ele é respeitado (até 120 s). Sem ele, a espera é exponencial com jitter.
  Outros 4xx não são repetidos.
- Se as tentativas acabarem, a página vai para a dead letter e a marca d'água não anda: a
  próxima execução relê do mesmo ponto.
- A carga incremental usa `updated_since` = marca d'água menos 5 minutos. O que for relido já
  existe na raw e é ignorado pelo hash.
- BCB e IBGE passam por um cache em disco (`data/cache`): 6 horas para o BCB, 30 dias para o
  IBGE.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Só reagir ao 429 | Funciona, mas gasta tentativas e gera ruído nos logs da origem. |
| Cache no Oracle | Possível, mas o cache aqui é só para não repetir chamada; a raw já guarda o dado. |
| Assíncrono com várias requisições em paralelo | Fica para a Fase 4, medindo o ganho contra o limite de cada origem. |

## Consequências

- Uma carga pode demorar mais, mas não é bloqueada pela origem.
- O cache em disco é local; na nuvem (Fase 6) ele passa para o Object Storage ou sai.
