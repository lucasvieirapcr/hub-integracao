create or replace package pkg_analytics authid definer as
    -- Rotinas analíticas diárias sobre o dw. Mesmo contrato das cargas (pkg_load_dw):
    --   p_run_id, p_from/p_to (intervalo ou data de referência), p_commit (false nos testes)
    -- Sem datas, a referência é o último dia com pedidos no dw (o "hoje" dos dados).

    -- Fechamento de vendas de p_from a p_to (padrão: os 7 dias até a referência, porque
    -- pedidos e cancelamentos chegam atrasados).
    procedure refresh_daily_sales(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    -- Conciliação pedido x pagamento x nota na data p_to. x_written = divergências novas
    -- mais as resolvidas nesta execução; x_rejected = divergências em aberto.
    procedure refresh_reconciliation(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    -- Lotes vencidos ou vencendo em até 90 dias na última foto de estoque até p_to.
    procedure refresh_inventory_expiry(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    function region_of(p_state in varchar2) return varchar2 deterministic;
end pkg_analytics;
/

create or replace package body pkg_analytics as

    c_package constant varchar2(30) := 'PKG_ANALYTICS';
    -- Prazos antes de virar divergência: o pedido B2B pago leva até 1 dia para chegar ao
    -- ERP e o pedido leva até 2 dias para ser faturado.
    c_replication_days constant pls_integer := 1;
    c_invoice_days     constant pls_integer := 2;

    -- ------------------------------------------------------------------ apoio

    function region_of(p_state in varchar2) return varchar2 deterministic is
    begin
        return case
            when p_state in ('AC', 'AP', 'AM', 'PA', 'RO', 'RR', 'TO') then 'Norte'
            when p_state in ('AL', 'BA', 'CE', 'MA', 'PB', 'PE', 'PI', 'RN', 'SE') then 'Nordeste'
            when p_state in ('DF', 'GO', 'MT', 'MS') then 'Centro-Oeste'
            when p_state in ('ES', 'MG', 'RJ', 'SP') then 'Sudeste'
            when p_state in ('PR', 'RS', 'SC') then 'Sul'
            else 'Não informada'
        end;
    end region_of;

    function date_key(p_day in date) return number is
    begin
        return to_number(to_char(p_day, 'YYYYMMDD'));
    end date_key;

    -- Último dia com pedidos no dw; sem pedidos, hoje.
    function reference_day(p_to in date) return date is
        l_key number;
    begin
        if p_to is not null then
            return trunc(p_to);
        end if;
        select max(order_date_key) into l_key from hub_dw.fct_orders;
        return case when l_key is null then trunc(sysdate)
                    else to_date(to_char(l_key), 'YYYYMMDD') end;
    end reference_day;

    procedure finish(p_commit in boolean) is
    begin
        if p_commit then
            commit;
        end if;
    end finish;

    procedure fail(p_procedure in varchar2, p_run_id in varchar2, p_from in date, p_to in date,
                   p_commit in boolean) is
        l_code    number := sqlcode;
        l_message varchar2(4000) := sqlerrm;
    begin
        hub_audit.pkg_error_log.log_error(
            c_package, p_procedure,
            'run_id=' || p_run_id || ' from=' || to_char(p_from, 'YYYY-MM-DD')
                || ' to=' || to_char(p_to, 'YYYY-MM-DD'),
            l_code, l_message);
        if p_commit then
            rollback;
        end if;
    end fail;

    -- ------------------------------------------------------------------ fechamento diário

    procedure refresh_daily_sales(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_to   date := reference_day(p_to);
        l_from date := nvl(trunc(p_from), l_to - 6);
        l_from_key number := date_key(l_from);
        l_to_key   number := date_key(l_to);
    begin
        x_rejected := 0;
        if l_from > l_to then
            raise_application_error(-20001, 'p_from depois de p_to');
        end if;

        -- O "when matched ... where" só regrava o que mudou: rodar de novo o mesmo
        -- intervalo não grava nada.
        merge into daily_sales_close t
        using (
            select to_date(to_char(i.order_date_key), 'YYYYMMDD') sales_date,
                   o.channel,
                   region_of(nvl(c.state, '--')) region,
                   nvl(c.state, '--') state,
                   nvl(p.category, 'SEM CATEGORIA') category,
                   count(distinct case when o.status <> 'CANCELLED' then o.order_id end) orders_count,
                   sum(case when o.status <> 'CANCELLED' then i.quantity else 0 end) quantity,
                   sum(case when o.status <> 'CANCELLED' then i.line_amount else 0 end) net_amount,
                   count(distinct case when o.status = 'CANCELLED' then o.order_id end) cancelled_orders,
                   sum(case when o.status = 'CANCELLED' then i.line_amount else 0 end) cancelled_amount
              from hub_dw.fct_order_items i
              join hub_dw.fct_orders o on o.order_id = i.order_id
              left join hub_dw.dim_customer c on c.customer_sk = o.customer_sk
              left join hub_dw.dim_product p on p.product_sk = i.product_sk
             where i.order_date_key between l_from_key and l_to_key
             group by i.order_date_key, o.channel, nvl(c.state, '--'), nvl(p.category, 'SEM CATEGORIA')
        ) s
           on (t.sales_date = s.sales_date and t.channel = s.channel
               and t.state = s.state and t.category = s.category)
         when matched then update
              set t.region = s.region, t.orders_count = s.orders_count, t.quantity = s.quantity,
                  t.net_amount = s.net_amount, t.cancelled_orders = s.cancelled_orders,
                  t.cancelled_amount = s.cancelled_amount, t.run_id = p_run_id,
                  t.refreshed_at = sys_extract_utc(systimestamp)
              where t.orders_count <> s.orders_count or t.quantity <> s.quantity
                 or t.net_amount <> s.net_amount or t.cancelled_orders <> s.cancelled_orders
                 or t.cancelled_amount <> s.cancelled_amount
         when not matched then insert
              (sales_date, channel, region, state, category, orders_count, quantity, net_amount,
               cancelled_orders, cancelled_amount, run_id)
              values (s.sales_date, s.channel, s.region, s.state, s.category, s.orders_count,
                      s.quantity, s.net_amount, s.cancelled_orders, s.cancelled_amount, p_run_id);
        x_written := sql%rowcount;

        -- Combinação que deixou de existir no intervalo (ex.: item trocado de produto).
        -- NOT IN sobre colunas sem nulos vira um anti-join: o intervalo é lido uma vez só,
        -- em vez de uma subconsulta por linha (a versão com NOT EXISTS levava 90 s).
        delete from daily_sales_close t
         where t.sales_date between l_from and l_to
           and (to_number(to_char(t.sales_date, 'YYYYMMDD')), t.channel, t.state, t.category) not in (
               select i.order_date_key, o.channel, nvl(c.state, '--'), nvl(p.category, 'SEM CATEGORIA')
                 from hub_dw.fct_order_items i
                 join hub_dw.fct_orders o on o.order_id = i.order_id
                 left join hub_dw.dim_customer c on c.customer_sk = o.customer_sk
                 left join hub_dw.dim_product p on p.product_sk = i.product_sk
                where i.order_date_key between l_from_key and l_to_key);
        x_written := x_written + sql%rowcount;

        select count(*) into x_read
          from daily_sales_close where sales_date between l_from and l_to;
        finish(p_commit);
    exception
        when others then
            fail('REFRESH_DAILY_SALES', p_run_id, p_from, p_to, p_commit);
            raise;
    end refresh_daily_sales;

    -- ------------------------------------------------------------------ conciliação

    procedure refresh_reconciliation(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_day date := reference_day(p_to);
        l_now timestamp := sys_extract_utc(systimestamp);
        l_new number;
        -- chaves de data calculadas antes: função privada não pode ser usada dentro do SQL
        l_day_key         number := date_key(l_day);
        l_replication_key number := date_key(l_day - c_replication_days);
        l_invoice_key     number := date_key(l_day - c_invoice_days);
    begin
        merge into reconciliation_issues t
        using (
            -- Pagamento aprovado cujo pedido não chegou ao ERP no prazo.
            select 'B2B_NOT_IN_ERP:' || p.payment_id issue_key, 'B2B_NOT_IN_ERP' issue_type,
                   'CRITICAL' severity, to_date(to_char(p.created_date_key), 'YYYYMMDD') reference_date,
                   cast(null as number) order_id, p.order_ref, p.payment_id,
                   cast(null as number) invoice_number, p.amount expected_amount,
                   cast(null as number) observed_amount,
                   'Pagamento ' || lower(p.status) || ' de pedido B2B que não existe no ERP.' description
              from hub_dw.fct_payments p
             where p.status in ('APPROVED', 'REFUNDED')
               and p.order_id is null
               and p.created_date_key <= l_replication_key
            union all
            -- Pedido B2B no ERP sem nenhum pagamento no gateway.
            select 'NO_PAYMENT:' || o.order_id, 'ORDER_WITHOUT_PAYMENT', 'CRITICAL',
                   to_date(to_char(o.order_date_key), 'YYYYMMDD'), o.order_id,
                   o.external_order_ref, null, o.invoice_number, o.total_amount, null,
                   'Pedido B2B no ERP sem pagamento no gateway.'
              from hub_dw.fct_orders o
             where o.channel = 'B2B' and o.status <> 'CANCELLED'
               and o.order_date_key <= l_day_key
               and not exists (select 1 from hub_dw.fct_payments p
                                where p.order_ref = o.external_order_ref)
            union all
            -- Valor pago diferente do valor do pedido.
            select 'AMOUNT:' || p.payment_id, 'AMOUNT_MISMATCH', 'CRITICAL',
                   to_date(to_char(o.order_date_key), 'YYYYMMDD'), o.order_id, p.order_ref,
                   p.payment_id, o.invoice_number, o.total_amount, p.amount,
                   'Valor pago diferente do total do pedido.'
              from hub_dw.fct_payments p
              join hub_dw.fct_orders o on o.order_id = p.order_id
             where p.status in ('APPROVED', 'REFUNDED') and o.status <> 'CANCELLED'
               and o.order_date_key <= l_day_key
               and p.amount <> o.total_amount
            union all
            -- Nota emitida para pedido com pagamento recusado.
            select 'INVOICED_DECLINED:' || o.order_id, 'INVOICED_WITHOUT_PAYMENT', 'CRITICAL',
                   to_date(to_char(o.order_date_key), 'YYYYMMDD'), o.order_id, p.order_ref,
                   p.payment_id, o.invoice_number, o.total_amount, 0,
                   'Pedido faturado com pagamento recusado.'
              from hub_dw.fct_payments p
              join hub_dw.fct_orders o on o.order_id = p.order_id
             where p.status = 'DECLINED' and o.invoice_number is not null
               and o.status <> 'CANCELLED' and o.order_date_key <= l_day_key
            union all
            -- Estorno feito, mas a nota segue ativa (falta nota de devolução).
            select 'REFUND_INVOICED:' || p.payment_id, 'REFUND_WITH_ACTIVE_INVOICE', 'WARNING',
                   to_date(to_char(o.order_date_key), 'YYYYMMDD'), o.order_id, p.order_ref,
                   p.payment_id, o.invoice_number, o.total_amount, p.amount,
                   'Pagamento estornado com nota fiscal ainda ativa.'
              from hub_dw.fct_payments p
              join hub_dw.fct_orders o on o.order_id = p.order_id
             where p.status = 'REFUNDED' and o.invoice_number is not null
               and o.status <> 'CANCELLED' and o.order_date_key <= l_day_key
            union all
            -- Pedido de qualquer canal ainda sem nota depois do prazo.
            select 'NOT_INVOICED:' || o.order_id, 'ORDER_NOT_INVOICED', 'WARNING',
                   to_date(to_char(o.order_date_key), 'YYYYMMDD'), o.order_id,
                   o.external_order_ref, null, null, o.total_amount, null,
                   'Pedido sem nota fiscal ' || c_invoice_days || ' dias depois da data do pedido.'
              from hub_dw.fct_orders o
             where o.status <> 'CANCELLED' and o.invoice_number is null
               and o.order_date_key <= l_invoice_key
        ) s
           on (t.issue_key = s.issue_key)
         when matched then update
              set t.expected_amount = s.expected_amount, t.observed_amount = s.observed_amount,
                  t.invoice_number = s.invoice_number, t.order_id = s.order_id,
                  t.last_seen_at = l_now, t.last_run_id = p_run_id, t.resolved_at = null
         when not matched then insert
              (issue_key, issue_type, severity, reference_date, order_id, order_ref, payment_id,
               invoice_number, expected_amount, observed_amount, description,
               first_detected_at, first_run_id, last_seen_at, last_run_id)
              values (s.issue_key, s.issue_type, s.severity, s.reference_date, s.order_id,
                      s.order_ref, s.payment_id, s.invoice_number, s.expected_amount,
                      s.observed_amount, s.description, l_now, p_run_id, l_now, p_run_id);
        x_read := sql%rowcount;

        select count(*) into l_new from reconciliation_issues where first_run_id = p_run_id;

        -- O que estava aberto e não apareceu agora foi resolvido na origem.
        update reconciliation_issues
           set resolved_at = l_now
         where resolved_at is null and last_run_id <> p_run_id;
        x_written := l_new + sql%rowcount;

        select count(*) into x_rejected from reconciliation_issues where resolved_at is null;
        finish(p_commit);
    exception
        when others then
            fail('REFRESH_RECONCILIATION', p_run_id, p_from, p_to, p_commit);
            raise;
    end refresh_reconciliation;

    -- ------------------------------------------------------------------ validade

    procedure refresh_inventory_expiry(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_key number;
        l_day date;
        l_to_key number := case when p_to is not null then date_key(trunc(p_to)) end;
    begin
        x_rejected := 0;
        select max(snapshot_date_key) into l_key
          from hub_dw.fct_inventory_daily
         where l_to_key is null or snapshot_date_key <= l_to_key;
        if l_key is null then
            x_read := 0;
            x_written := 0;
            return;
        end if;
        l_day := to_date(to_char(l_key), 'YYYYMMDD');

        merge into inventory_expiry t
        using (
            select l_day snapshot_date, f.warehouse_code, l.lot_number, p.product_code,
                   p.description, p.category, l.expires_on, f.days_to_expiry, f.expiry_bucket,
                   f.qty_on_hand, round(f.qty_on_hand * p.list_price, 2) stock_value
              from hub_dw.fct_inventory_daily f
              join hub_dw.dim_lot l on l.lot_sk = f.lot_sk
              join hub_dw.dim_product p on p.product_sk = f.product_sk
             where f.snapshot_date_key = l_key
               and f.expiry_bucket in ('VENCIDO', '0-30', '31-60', '61-90')
               and f.qty_on_hand > 0
        ) s
           on (t.snapshot_date = s.snapshot_date and t.warehouse_code = s.warehouse_code
               and t.lot_number = s.lot_number and t.product_code = s.product_code)
         when matched then update
              set t.description = s.description, t.category = s.category,
                  t.expires_on = s.expires_on, t.days_to_expiry = s.days_to_expiry,
                  t.expiry_bucket = s.expiry_bucket, t.qty_on_hand = s.qty_on_hand,
                  t.stock_value = s.stock_value, t.run_id = p_run_id,
                  t.refreshed_at = sys_extract_utc(systimestamp)
              where t.qty_on_hand <> s.qty_on_hand or t.stock_value <> s.stock_value
                 or t.expiry_bucket <> s.expiry_bucket or t.days_to_expiry <> s.days_to_expiry
         when not matched then insert
              (snapshot_date, warehouse_code, lot_number, product_code, description, category,
               expires_on, days_to_expiry, expiry_bucket, qty_on_hand, stock_value, run_id)
              values (s.snapshot_date, s.warehouse_code, s.lot_number, s.product_code,
                      s.description, s.category, s.expires_on, s.days_to_expiry,
                      s.expiry_bucket, s.qty_on_hand, s.stock_value, p_run_id);
        x_written := sql%rowcount;

        -- Lote que zerou o saldo ou saiu da janela de 90 dias nesta foto.
        delete from inventory_expiry t
         where t.snapshot_date = l_day
           and not exists (
               select 1
                 from hub_dw.fct_inventory_daily f
                 join hub_dw.dim_lot l on l.lot_sk = f.lot_sk
                 join hub_dw.dim_product p on p.product_sk = f.product_sk
                where f.snapshot_date_key = l_key
                  and f.warehouse_code = t.warehouse_code
                  and l.lot_number = t.lot_number and p.product_code = t.product_code
                  and f.expiry_bucket in ('VENCIDO', '0-30', '31-60', '61-90')
                  and f.qty_on_hand > 0);
        x_written := x_written + sql%rowcount;

        select count(*) into x_read from inventory_expiry where snapshot_date = l_day;
        finish(p_commit);
    exception
        when others then
            fail('REFRESH_INVENTORY_EXPIRY', p_run_id, p_from, p_to, p_commit);
            raise;
    end refresh_inventory_expiry;

end pkg_analytics;
/
