# Runbook do hub

O que fazer quando um alerta chega. Cada seção tem o nome do alerta em
`observability/prometheus/alerts.yml`. Os alertas chegam por e-mail (localmente, no Mailpit:
http://localhost:8025) e aparecem no Prometheus (http://localhost:9090/alerts). Os painéis
ficam no Grafana (http://localhost:3000, pasta "Hub de Integração").

Consultas abaixo rodam como `hub_int` em qualquer cliente SQL (porta 1521, serviço `FREEPDB1`).

## Primeiro passo em qualquer alerta

1. Abrir o painel **Hub · Pipelines e SLA** e ver se há etapas com falha.
2. Ver as últimas execuções:

   ```sql
   select pipeline, step, status, started_at, rows_read, rows_written, rows_rejected, error
     from hub_ops.pipeline_runs order by started_at desc fetch first 20 rows only;
   ```

3. Se o Airflow estiver no ar, abrir a DAG `hub_integracao_diaria` (http://localhost:8080) e o
   log da tarefa vermelha.

## ExporterSemBanco

**O que é:** o exporter não consegue ler o Oracle. Enquanto durar, os outros alertas não
veem nada: os painéis ficam parados no último valor.

1. `docker compose ps oracle hub-exporter`: o Oracle está `healthy`?
2. `docker compose logs --tail 50 hub-exporter`: o erro aparece como `falha ao ler o Oracle`.
   - `ORA-01017`: senha do `hub_monitor` diferente da `HUB_DB_PASSWORD` do `.env`. Rodar
     `make db-setup` de novo recria o usuário com a senha atual.
   - `ORA-00942`/`ORA-01031`: falta grant. Conferir `database/admin/09_monitor.sql`.
   - `DPY-6005`/conexão recusada: Oracle parado ou reiniciando; esperar o `healthy`.
3. O exporter reconecta sozinho na coleta seguinte (30 s).

## PipelineFalhou

**O que é:** a última execução de uma etapa (`step` no alerta) terminou com erro.

1. Ler a coluna `error` da etapa em `hub_ops.pipeline_runs`.
2. Por tipo de etapa:
   - `sync.*` (APIs): se for 429 ou 503 repetidos, a origem está fora ou limitando; o próximo
     ciclo retoma da marca d'água, sem perda. Erro 401: token errado no `.env`.
   - `ingest_files`: arquivo com problema de estrutura vai para `REJECTED` em
     `hub_int.file_log`; ver a seção ArquivoDoFornecedorAtrasado.
   - `stg.*`/`dw.*`: ver `hub_audit.error_log` (`error_message` e `error_backtrace`).
   - `analytics.*`/`analytics.report`: ver SlaDoRelatorioPerdido.
3. Corrigida a causa, rodar de novo só a etapa
   (`python -m integrations.cli sync --only crm.customers`, `make elt`, `make analytics`)
   ou limpar a tarefa no Airflow. Todas as etapas são idempotentes.
4. O alerta some quando a próxima execução da etapa termina bem.

## SlaDoRelatorioPerdido

**O que é:** o relatório gerencial não saiu até as 7h de Brasília (ou saiu depois).

1. Ver o registro do dia:

   ```sql
   select report_date, status, deadline_at, sent_at, sla_met, attempts, error
     from hub_ops.report_deliveries order by report_date desc fetch first 5 rows only;
   ```

2. Se a qualidade reprovou uma regra crítica, o relatório **não sai de propósito**: resolver
   a regra primeiro (RegraCriticaDeQualidadeReprovada).
3. Se o erro foi de SMTP, conferir `SMTP_HOST` e se o Mailpit está no ar.
4. Reenviar: `make report` (o envio é um por dia; `FORCE=1` só se o e-mail já saiu e
   precisa sair de novo). O SLA do dia continua perdido: o registro guarda o horário do
   primeiro envio.
5. Avisar a diretoria que o relatório saiu atrasado e o motivo.

## RegraCriticaDeQualidadeReprovada

**O que é:** uma regra crítica (`rule` no alerta) falhou na última verificação. O dw pode
estar inconsistente com o ERP.

1. Ver a regra e o valor observado:

   ```sql
   select rule_name, table_name, observed_value, threshold, description, checked_at
     from hub_ops.data_quality_results
    where status = 'FAIL' and severity = 'CRITICAL' order by checked_at desc;
   ```

2. Regras de contagem ou valor contra o ERP: quase sempre carga parcial. Rodar `make elt` de
   novo; se persistir, fazer backfill do intervalo (`make elt FROM=... TO=...`).
3. Regras de integridade (item sem pedido, pedido sem cliente): ver `hub_stg.stg_rejects` e
   `hub_audit.error_log` (`error_message`, `error_backtrace`) da última carga.
4. Depois de corrigir, `make dq` confirma e `make report` envia o relatório do dia.

## ArquivoDoFornecedorAtrasado

**O que é:** nenhum CSV do fornecedor foi carregado nas últimas 26 horas.

1. O arquivo está no SFTP? `make hub-status` mostra os últimos arquivos lidos.
2. Se chegou e foi recusado:

   ```sql
   select file_name, status, encoding, rows_read, rows_loaded, rows_quarantined, detail
     from hub_int.file_log order by loaded_at desc fetch first 5 rows only;
   ```

   Arquivo `REJECTED` é problema de estrutura (cabeçalho faltando, coluna que não dá para
   mapear). Pedir ao fornecedor o reenvio corrigido.
3. Se não chegou, cobrar o fornecedor. Localmente (caos), o arquivo atrasado é enviado com
   `make supplier-file DATE=AAAA-MM-DD` e lido no próximo `make ingest-files`.
4. Enquanto não chega, o dw usa o último preço conhecido; o relatório sai normalmente.

## DeadLetterAcimaDoLimite

**O que é:** mais de 10 itens na dead letter: webhooks que falharam em todas as tentativas.

1. Ver o que está parado e o erro:

   ```sql
   select source, kind, reference, error, attempts, created_at
     from hub_int.dead_letter where reprocessed_at is null order by created_at;
   ```

2. Corrigir a causa (quase sempre um campo novo ou inesperado no payload, ou o banco fora
   na hora do processamento).
3. Reprocessar: `python -m integrations.cli reprocess-dead-letter --source crm`. O
   processamento é idempotente: evento já aplicado é ignorado.

## DivergenciaCriticaNaConciliacao

**O que é:** a conciliação achou pedido, pagamento e nota que não fecham.

1. Ver as divergências abertas:

   ```sql
   select issue_type, reference_date, order_ref, payment_id, invoice_number,
          expected_amount, observed_amount, first_detected_at
     from hub_analytics.reconciliation_issues
    where resolved_at is null and severity = 'CRITICAL' order by first_detected_at;
   ```

2. Por tipo:
   - `B2B_NOT_IN_ERP`: pedido pago na loja que não chegou ao ERP. Verificar a replicação da
     loja para o ERP e lançar o pedido; o hub fecha a divergência sozinho quando ele aparecer.
   - `ORDER_WITHOUT_PAYMENT`: pedido B2B no ERP sem pagamento aprovado. Conferir no gateway.
   - `AMOUNT_MISMATCH`: valor do pagamento diferente do pedido. Acionar o financeiro.
   - `INVOICED_WITHOUT_PAYMENT`: nota emitida com pagamento recusado. Cancelar a nota ou
     cobrar o cliente.
3. As divergências são revistas a cada `make analytics`; não é preciso fechar à mão.

## MuitasRespostas429

**O que é:** uma origem devolveu mais de 50 respostas "limite excedido" em 24 horas.

1. O cliente já espera o `Retry-After` e tenta de novo, então não há perda de dado, só atraso.
2. Reduzir o ritmo do hub para essa origem no `.env` (`B2B_RATE_LIMIT_PER_MINUTE`,
   `CRM_RATE_LIMIT_PER_MINUTE`, `PAYMENTS_RATE_LIMIT_PER_MINUTE`).
3. Se o limite da origem mudou, registrar no ADR 0008.
