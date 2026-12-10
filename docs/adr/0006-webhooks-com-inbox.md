# 0006. Webhooks gravados numa inbox no Oracle e processados depois

- Status: aceito
- Data: 2026-12-10

## Contexto

O CRM e o gateway de pagamento mandam webhooks assinados com HMAC. Eles reenviam quando não
recebem 2xx, às vezes mandam o mesmo evento duas vezes e às vezes fora de ordem. Se o
receptor processar o evento na hora (validar, gravar na raw, atualizar estado), qualquer
lentidão ou erro no banco vira timeout na origem, que reenvia, e o problema cresce.

## Decisão

- O receptor (`integrations/webhook_receiver.py`) só valida a assinatura e a janela de 5
  minutos, confere o envelope e grava o corpo em `hub_int.webhook_inbox`. Responde 200.
- `(source, event_id)` é único. O mesmo evento de novo responde 200 com `"duplicate"` e só
  incrementa `duplicate_count`. Responder erro faria a origem continuar reenviando.
- O processamento (`integrations/inbox.py`) lê os pendentes com `FOR UPDATE SKIP LOCKED`,
  grava o retrato na raw e atualiza `hub_int.entity_state` só se o evento for mais novo
  (`occurred_at`, empate pelo `event_id`). Evento mais antigo fica como `STALE`.
- Evento com conteúdo inválido vai direto para a dead letter. Erro de banco volta para a fila
  até `INBOX_MAX_ATTEMPTS` e depois também vai para a dead letter.
  `integrations.cli reprocess-dead-letter` devolve à fila depois de corrigir a causa.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Processar na própria requisição | Acopla o tempo de resposta ao banco e às regras; erro vira reenvio. |
| Fila externa (RabbitMQ, Redis) | Mais um serviço para operar e ocupar memória. O volume cabe no Oracle, e a inbox fica consultável por SQL junto com o resto. |
| Ignorar duplicados só na raw (índice único) | Resolve duplicado, mas não fora de ordem, e perde a contagem para monitorar. |

## Consequências

- O receptor fica simples e rápido. Se o processamento parar, os eventos esperam na inbox.
- Ordem é decidida pelo `occurred_at` da origem, não pela chegada. Se dois eventos tiverem o
  mesmo horário, o desempate pelo `event_id` é arbitrário, mas sempre igual.
- A raw guarda todos os retratos, inclusive os `STALE`: na Fase 3 o `stg` escolhe a versão
  certa, e dá para auditar o que chegou.
