# 0020. Conciliação como divergências com ciclo de vida

- Status: aceito
- Data: 2026-12-14

## Contexto

Conciliar pedido x pagamento x nota é responder "o que não fecha hoje e desde quando".
Uma lista recalculada do zero a cada dia mostra o que está errado, mas não diz o que é
novo, o que foi corrigido nem quanto tempo cada problema levou para ser percebido. Essa
última medida é a que a avaliação do caos (Fase 5b) precisa.

## Decisão

- Cada divergência tem uma chave estável: tipo + pedido ou pagamento (ex.:
  `AMOUNT:pay_2026...`). O `MERGE` abre a divergência na primeira vez
  (`first_detected_at`), atualiza `last_seen_at` enquanto ela continuar aparecendo e preenche
  `resolved_at` quando some. Se voltar, reabre.
- Seis tipos, com severidade:
  - críticas: pago na loja B2B e ausente no ERP depois de 1 dia, pedido B2B sem pagamento,
    valor pago diferente do pedido, pedido faturado com pagamento recusado;
  - avisos: estorno com nota fiscal ativa, pedido sem nota 2 dias depois.
- Os prazos (1 e 2 dias) são constantes do package, para não acusar o que só está atrasado.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Recalcular a lista inteira todo dia (`delete` + `insert`) | Perde a data da primeira detecção e quebra o "nunca apaga tudo e insere" do projeto. |
| Uma regra de qualidade por tipo em `data_quality_results` | A regra guarda só a contagem; a conciliação precisa de cada pedido para alguém corrigir. |

## Consequências

- O relatório separa o que é novo nas últimas 24 horas do que já estava aberto.
- Os 231 estornos com nota ativa do histórico aparecem como aviso. No simulador, o estorno
  não gera nota de devolução; numa empresa real, essa é a lista para o fiscal.
- A conciliação sempre olha o estado atual do dw. Uma execução com data passada usa a data
  só para os prazos.
