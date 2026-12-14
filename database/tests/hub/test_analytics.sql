-- Testes das rotinas analíticas. Montam pedidos, pagamentos e estoque direto no dw e
-- chamam o package com p_commit => false: o utPLSQL desfaz tudo no fim de cada teste.

create or replace package test_analytics authid definer as
    --%suite(Analytics: fechamento, conciliação e validade)
    --%suitepath(hub)

    --%test(Fechamento separa pedidos válidos e cancelados)
    procedure daily_sales_splits_cancelled;

    --%test(Fechamento: rodar o mesmo intervalo de novo não grava nada)
    procedure daily_sales_rerun_writes_nothing;

    --%test(Fechamento: combinação que sumiu do dw sai do resultado)
    procedure daily_sales_removes_vanished_rows;

    --%test(Conciliação: pagamento aprovado sem pedido no ERP depois do prazo)
    procedure recon_payment_without_erp_order;

    --%test(Conciliação: dentro do prazo de replicação não é divergência)
    procedure recon_respects_replication_grace;

    --%test(Conciliação: valor pago diferente do pedido)
    procedure recon_amount_mismatch;

    --%test(Conciliação: pedido B2B no ERP sem pagamento)
    procedure recon_order_without_payment;

    --%test(Conciliação: divergência corrigida na origem é marcada como resolvida)
    procedure recon_resolves_fixed_issue;

    --%test(Validade: lote vencendo em 20 dias entra na faixa 0-30; lote zerado fica de fora)
    procedure expiry_buckets_and_skips_empty_lots;
end test_analytics;
/

create or replace package body test_analytics as

    g_read     number;
    g_written  number;
    g_rejected number;

    -- Dia dos cenários, garantido na dim_date. Variáveis (e não funções) porque função
    -- privada do package não pode ser usada dentro de um comando SQL.
    g_day     date := trunc(sysdate) - 10;
    g_day_key number := to_number(to_char(trunc(sysdate) - 10, 'YYYYMMDD'));

    function key_of(p_day in date) return number is
    begin
        return to_number(to_char(p_day, 'YYYYMMDD'));
    end key_of;

    function new_id return varchar2 is
    begin
        return substr(lower(rawtohex(sys_guid())), 1, 16);
    end new_id;

    -- Ids acima dos gerados pelo ERP, para não colidir.
    function new_order_id return number is
    begin
        return 900000000000 + trunc(dbms_random.value(1, 99999999999));
    end new_order_id;

    procedure ensure_dates is
    begin
        hub_dw.pkg_load_dw.load_dim_date('ut-' || new_id, g_day - 5, g_day + 5,
            p_commit => false, x_read => g_read, x_written => g_written, x_rejected => g_rejected);
    end ensure_dates;

    procedure add_order(p_order_id in number, p_channel in varchar2, p_status in varchar2,
                        p_total in number, p_ref in varchar2 default null,
                        p_invoice in number default null, p_day in date default null) is
        l_key number := key_of(nvl(p_day, g_day));
    begin
        insert into hub_dw.fct_orders
            (order_id, order_date_key, customer_sk, customer_code, warehouse_code, channel,
             external_order_ref, status, total_amount, item_count, total_quantity,
             invoice_number, invoiced_at, source_system, source_batch_id, load_run_id,
             source_row_hash)
        values (p_order_id, l_key, null, 'UT', 'UT', p_channel, p_ref,
                p_status, p_total, 1, 1, p_invoice,
                case when p_invoice is not null then systimestamp end,
                'ut', 'ut', 'ut', hextoraw('00'));
    end add_order;

    procedure add_item(p_order_id in number, p_quantity in number, p_amount in number) is
    begin
        insert into hub_dw.fct_order_items
            (order_id, line_number, order_date_key, customer_sk, product_sk, quantity,
             unit_price, line_amount, source_system, source_batch_id, load_run_id,
             source_row_hash)
        values (p_order_id, 1, g_day_key, null, null, p_quantity,
                round(p_amount / p_quantity, 2), p_amount, 'ut', 'ut', 'ut', hextoraw('00'));
    end add_item;

    procedure add_payment(p_payment_id in varchar2, p_ref in varchar2, p_order_id in number,
                          p_status in varchar2, p_amount in number, p_day in date) is
        l_key number := key_of(p_day);
    begin
        insert into hub_dw.fct_payments
            (payment_id, order_ref, order_id, created_date_key, customer_sk, method, status,
             amount, source_system, source_batch_id, load_run_id, source_row_hash)
        values (p_payment_id, p_ref, p_order_id, l_key, null, 'PIX', p_status,
                p_amount, 'ut', 'ut', 'ut', hextoraw('00'));
    end add_payment;

    procedure refresh_sales(p_run_id in varchar2) is
    begin
        hub_analytics.pkg_analytics.refresh_daily_sales(p_run_id, g_day, g_day,
            p_commit => false, x_read => g_read, x_written => g_written, x_rejected => g_rejected);
    end refresh_sales;

    procedure refresh_recon(p_run_id in varchar2, p_day in date) is
    begin
        hub_analytics.pkg_analytics.refresh_reconciliation(p_run_id, null, p_day,
            p_commit => false, x_read => g_read, x_written => g_written, x_rejected => g_rejected);
    end refresh_recon;

    function open_issue(p_key in varchar2) return number is
        l_count number;
    begin
        select count(*) into l_count
          from hub_analytics.reconciliation_issues
         where issue_key = p_key and resolved_at is null;
        return l_count;
    end open_issue;

    -- Pedidos sem cliente e sem produto caem no grupo UF "--" / SEM CATEGORIA,
    -- que os dados do simulador nunca usam.
    function sales_row(x_orders out number, x_net out number, x_cancelled out number,
                       x_cancelled_amount out number) return number is
        l_count number;
    begin
        select count(*), max(orders_count), max(net_amount), max(cancelled_orders),
               max(cancelled_amount)
          into l_count, x_orders, x_net, x_cancelled, x_cancelled_amount
          from hub_analytics.daily_sales_close
         where sales_date = g_day and channel = 'PHONE' and state = '--'
           and category = 'SEM CATEGORIA';
        return l_count;
    end sales_row;

    -- ------------------------------------------------------------------ fechamento

    procedure daily_sales_splits_cancelled is
        l_valid     number := new_order_id;
        l_cancelled number := new_order_id;
        l_orders number; l_net number; l_canc number; l_canc_amount number;
    begin
        ensure_dates;
        add_order(l_valid, 'PHONE', 'INVOICED', 150);
        add_item(l_valid, 3, 150);
        add_order(l_cancelled, 'PHONE', 'CANCELLED', 40);
        add_item(l_cancelled, 2, 40);

        refresh_sales('ut-' || new_id);

        ut.expect(sales_row(l_orders, l_net, l_canc, l_canc_amount)).to_equal(1);
        ut.expect(l_orders).to_equal(1);
        ut.expect(l_net).to_equal(150);
        ut.expect(l_canc).to_equal(1);
        ut.expect(l_canc_amount).to_equal(40);
    end daily_sales_splits_cancelled;

    procedure daily_sales_rerun_writes_nothing is
        l_order number := new_order_id;
    begin
        ensure_dates;
        add_order(l_order, 'PHONE', 'INVOICED', 99);
        add_item(l_order, 1, 99);
        refresh_sales('ut-' || new_id);
        ut.expect(g_written).to_be_greater_than(0);

        refresh_sales('ut-' || new_id);
        ut.expect(g_written).to_equal(0);
    end daily_sales_rerun_writes_nothing;

    procedure daily_sales_removes_vanished_rows is
        l_order number := new_order_id;
        l_orders number; l_net number; l_canc number; l_canc_amount number;
    begin
        ensure_dates;
        add_order(l_order, 'PHONE', 'INVOICED', 99);
        add_item(l_order, 1, 99);
        refresh_sales('ut-' || new_id);
        ut.expect(sales_row(l_orders, l_net, l_canc, l_canc_amount)).to_equal(1);

        delete from hub_dw.fct_order_items where order_id = l_order;
        delete from hub_dw.fct_orders where order_id = l_order;
        refresh_sales('ut-' || new_id);
        ut.expect(sales_row(l_orders, l_net, l_canc, l_canc_amount)).to_equal(0);
    end daily_sales_removes_vanished_rows;

    -- ------------------------------------------------------------------ conciliação

    procedure recon_payment_without_erp_order is
        l_payment varchar2(40) := 'pay_ut_' || new_id;
    begin
        ensure_dates;
        add_payment(l_payment, 'B2B-UT-' || l_payment, null, 'APPROVED', 120, g_day);

        refresh_recon('ut-' || new_id, g_day + 2);
        ut.expect(open_issue('B2B_NOT_IN_ERP:' || l_payment)).to_equal(1);
    end recon_payment_without_erp_order;

    procedure recon_respects_replication_grace is
        l_payment varchar2(40) := 'pay_ut_' || new_id;
    begin
        ensure_dates;
        add_payment(l_payment, 'B2B-UT-' || l_payment, null, 'APPROVED', 120, g_day);

        refresh_recon('ut-' || new_id, g_day);
        ut.expect(open_issue('B2B_NOT_IN_ERP:' || l_payment)).to_equal(0);
    end recon_respects_replication_grace;

    procedure recon_amount_mismatch is
        l_order   number := new_order_id;
        l_payment varchar2(40) := 'pay_ut_' || new_id;
        l_ref     varchar2(40) := 'B2B-UT-' || new_id;
        l_expected number;
        l_observed number;
    begin
        ensure_dates;
        add_order(l_order, 'B2B', 'INVOICED', 200, l_ref, 1);
        add_payment(l_payment, l_ref, l_order, 'APPROVED', 180, g_day);

        refresh_recon('ut-' || new_id, g_day);
        select expected_amount, observed_amount into l_expected, l_observed
          from hub_analytics.reconciliation_issues where issue_key = 'AMOUNT:' || l_payment;
        ut.expect(l_expected).to_equal(200);
        ut.expect(l_observed).to_equal(180);
    end recon_amount_mismatch;

    procedure recon_order_without_payment is
        l_order number := new_order_id;
    begin
        ensure_dates;
        add_order(l_order, 'B2B', 'CONFIRMED', 75, 'B2B-UT-' || new_id);

        refresh_recon('ut-' || new_id, g_day);
        ut.expect(open_issue('NO_PAYMENT:' || l_order)).to_equal(1);
    end recon_order_without_payment;

    procedure recon_resolves_fixed_issue is
        l_order   number := new_order_id;
        l_payment varchar2(40) := 'pay_ut_' || new_id;
        l_ref     varchar2(40) := 'B2B-UT-' || new_id;
        l_resolved timestamp;
    begin
        ensure_dates;
        add_order(l_order, 'B2B', 'INVOICED', 200, l_ref, 1);
        add_payment(l_payment, l_ref, l_order, 'APPROVED', 180, g_day);
        refresh_recon('ut-' || new_id, g_day);
        ut.expect(open_issue('AMOUNT:' || l_payment)).to_equal(1);

        update hub_dw.fct_payments set amount = 200 where payment_id = l_payment;
        refresh_recon('ut-' || new_id, g_day);
        select resolved_at into l_resolved
          from hub_analytics.reconciliation_issues where issue_key = 'AMOUNT:' || l_payment;
        ut.expect(l_resolved).not_to_be_null();
    end recon_resolves_fixed_issue;

    -- ------------------------------------------------------------------ validade

    procedure expiry_buckets_and_skips_empty_lots is
        l_code    varchar2(20) := 'UT-' || substr(new_id, 1, 12);
        l_product number;
        l_lot_ok  number;
        l_lot_zero number;
        l_bucket  varchar2(10);
        l_value   number;
        l_count   number;

        function add_lot(p_number in varchar2) return number is
            l_sk number;
        begin
            insert into hub_dw.dim_lot
                (lot_id, product_sk, lot_number, manufactured_on, expires_on, source_system,
                 source_batch_id, load_run_id, source_row_hash)
            values (9000000000 + trunc(dbms_random.value(1, 999999999)), l_product, p_number,
                    g_day - 300, g_day + 20, 'ut', 'ut', 'ut', hextoraw('00'))
            returning lot_sk into l_sk;
            return l_sk;
        end add_lot;

        procedure add_stock(p_lot in number, p_qty in number) is
        begin
            insert into hub_dw.fct_inventory_daily
                (snapshot_date_key, warehouse_code, lot_sk, product_sk, qty_on_hand,
                 qty_reserved, qty_available, days_to_expiry, expiry_bucket, source_system,
                 source_batch_id, load_run_id, source_row_hash)
            values (g_day_key, 'UT', p_lot, l_product, p_qty, 0, p_qty, 20, '0-30',
                    'ut', 'ut', 'ut', hextoraw('00'));
        end add_stock;
    begin
        ensure_dates;
        insert into hub_dw.dim_product
            (product_code, description, category, active_ingredient, manufacturer, pack_size,
             requires_prescription, list_price, is_active, source_system, source_batch_id,
             load_run_id, source_row_hash)
        values (l_code, 'Produto UT', 'UT', 'UT', 'UT', 1, 'N', 12.5, 'Y', 'ut', 'ut', 'ut',
                hextoraw('00'))
        returning product_sk into l_product;
        l_lot_ok := add_lot('UT-OK');
        l_lot_zero := add_lot('UT-ZERO');
        add_stock(l_lot_ok, 8);
        add_stock(l_lot_zero, 0);

        hub_analytics.pkg_analytics.refresh_inventory_expiry('ut-' || new_id, null, g_day,
            p_commit => false, x_read => g_read, x_written => g_written, x_rejected => g_rejected);

        select max(expiry_bucket), max(stock_value), count(*) into l_bucket, l_value, l_count
          from hub_analytics.inventory_expiry
         where snapshot_date = g_day and product_code = l_code;
        ut.expect(l_count).to_equal(1);
        ut.expect(l_bucket).to_equal('0-30');
        ut.expect(l_value).to_equal(100);
    end expiry_buckets_and_skips_empty_lots;

end test_analytics;
/
