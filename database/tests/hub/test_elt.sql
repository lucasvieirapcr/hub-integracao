-- Testes das cargas stg -> dw. Rodam no esquema hub_test, criado só para os testes.
-- As cargas são chamadas com p_commit => false: o utPLSQL desfaz tudo no fim de cada teste.

create or replace package test_elt authid definer as
    --%suite(ELT: cargas da stg e do dw)
    --%suitepath(hub)

    --%test(Pagamento: evento fora de ordem não sobrescreve a versão mais nova)
    procedure payment_out_of_order_keeps_newest;

    --%test(Pagamento: webhook parcial mantém os campos que ele não traz)
    procedure payment_webhook_keeps_missing_fields;

    --%test(Linha inválida vai para stg_rejects e o resto do lote é gravado)
    procedure invalid_row_is_rejected;

    --%test(Rodar a mesma carga de novo não grava nada)
    procedure rerun_writes_nothing;

    --%test(SCD 2: mudança de segmento fecha a versão atual e abre outra)
    procedure scd2_segment_change_opens_version;

    --%test(SCD 1: mudança de e-mail atualiza a versão atual sem criar outra)
    procedure scd1_email_change_keeps_version;

    --%test(Pedido usa a versão do cliente vigente na data em que foi criado)
    procedure order_uses_customer_version_at_order_time;

    --%test(Backfill reprocessa o intervalo sem mexer na marca d'água)
    procedure backfill_keeps_watermark;

    --%test(Pedido do ERP com updated_at anterior à marca d'água entra mesmo assim)
    procedure erp_order_with_old_timestamp_is_loaded;

    --%test(Backfill de dias passados não grava foto do estoque com o saldo de hoje)
    procedure backfill_skips_past_inventory_snapshot;

    --%test(Linhagem registra lote de origem e quantidade gravada)
    procedure lineage_is_recorded;

    --%test(Qualidade: pedido B2B pago que não chegou ao ERP é detectado)
    procedure dq_detects_b2b_order_missing_in_erp;
end test_elt;
/

create or replace package body test_elt as

    g_read     number;
    g_written  number;
    g_rejected number;

    type t_late_order is record (price_table number, warehouse number, customer number, order_id number);

    -- 16 caracteres: cabe nas chaves com prefixo (pay_ut_, B2B-UT-, ut-).
    function new_id return varchar2 is
    begin
        return substr(lower(rawtohex(sys_guid())), 1, 16);
    end new_id;

    -- Agora em UTC, sem frações de segundo (os JSONs de teste guardam só segundos).
    function now_s return timestamp is
    begin
        return to_timestamp(to_char(sys_extract_utc(systimestamp), 'YYYY-MM-DD HH24:MI:SS'),
                            'YYYY-MM-DD HH24:MI:SS');
    end now_s;

    function iso(p_ts in timestamp) return varchar2 is
    begin
        return to_char(p_ts, 'YYYY-MM-DD"T"HH24:MI:SS"Z"');
    end iso;

    procedure add_raw(p_table in varchar2, p_source_system in varchar2, p_source_id in varchar2,
                      p_updated_at in timestamp, p_payload in varchar2) is
    begin
        execute immediate
            'insert into hub_raw.' || dbms_assert.simple_sql_name(p_table)
            || ' (source_system, source_id, source_updated_at, payload, payload_hash, batch_id)'
            || ' values (:1, :2, :3, :4, :5, :6)'
            using p_source_system, p_source_id, p_updated_at, p_payload, new_id, 'ut-' || new_id || new_id;
    end add_raw;

    function payment_json(p_id in varchar2, p_status in varchar2, p_updated_at in timestamp,
                          p_amount_cents in varchar2 default '10000') return varchar2 is
    begin
        return '{"payment_id":"' || p_id || '","order_ref":"B2B-UT-' || p_id || '",'
            || '"amount_cents":' || p_amount_cents || ',"method":"PIX","status":"' || p_status || '",'
            || '"created_at":"' || iso(p_updated_at - interval '1' hour) || '",'
            || '"updated_at":"' || iso(p_updated_at) || '",'
            || '"events":[{"event_id":"' || new_id || '","event_type":"payment.' || p_status || '",'
            || '"occurred_at":"' || iso(p_updated_at) || '"}]}';
    end payment_json;

    function crm_json(p_code in varchar2, p_segment in varchar2, p_email in varchar2,
                      p_updated_at in timestamp) return varchar2 is
    begin
        return '{"customer_code":"' || p_code || '","legal_name":"Cliente UT Ltda",'
            || '"trade_name":"Cliente UT","cnpj":"11222333000181","customer_type":"PHARMACY",'
            || '"city_ibge_code":3550308,"state":"SP","segment":"' || p_segment || '",'
            || '"contact_name":"Contato UT","email":"' || p_email || '","phone":"+55 11 90000-0000",'
            || '"updated_at":"' || iso(p_updated_at) || '"}';
    end crm_json;

    procedure load_stg_payments(p_run_id in varchar2) is
    begin
        hub_stg.pkg_load_stg.load_payments(p_run_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
    end load_stg_payments;

    procedure load_customers_to_dw(p_run_id in varchar2) is
    begin
        hub_stg.pkg_load_stg.load_customers(p_run_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        -- O teste não confirma nada, e o ORA_ROWSCN só muda no commit: a segunda carga
        -- não enxergaria a mudança pela marca d'água. Por isso a dimensão lê tudo (backfill).
        hub_dw.pkg_load_dw.load_dim_customer(p_run_id, date '1900-01-01', trunc(sysdate) + 1,
            p_commit => false, x_read => g_read, x_written => g_written, x_rejected => g_rejected);
    end load_customers_to_dw;

    -- Cliente do ERP com data de alteração antiga, para a mudança vir do CRM.
    function erp_customer_code return varchar2 is
        l_wh   number := erp.test_fixtures.new_warehouse;
        l_id   number := erp.test_fixtures.new_customer(erp.test_fixtures.new_price_table, l_wh);
        l_code varchar2(20);
    begin
        update erp.customers set updated_at = systimestamp - interval '30' day
         where customer_id = l_id
        returning customer_code into l_code;
        return l_code;
    end erp_customer_code;

    -- ------------------------------------------------------------------ testes

    procedure payment_out_of_order_keeps_newest is
        l_id     varchar2(40) := 'pay_ut_' || new_id;
        l_status varchar2(10);
        l_now    timestamp := now_s;
    begin
        add_raw('payments', 'payments_api', l_id, l_now, payment_json(l_id, 'refunded', l_now));
        -- chega depois, mas aconteceu antes
        add_raw('payments', 'payments_api', l_id, l_now - interval '1' day,
                payment_json(l_id, 'approved', l_now - interval '1' day));

        load_stg_payments('ut-' || new_id);

        select status into l_status from hub_stg.stg_payments where payment_id = l_id;
        ut.expect(l_status).to_equal('REFUNDED');
    end payment_out_of_order_keeps_newest;

    procedure payment_webhook_keeps_missing_fields is
        l_id         varchar2(40) := 'pay_ut_' || new_id;
        l_now        timestamp := now_s;
        l_status     varchar2(10);
        l_created_at timestamp;
        l_refund_at  timestamp;
    begin
        add_raw('payments', 'payments_api', l_id, l_now - interval '1' day,
                payment_json(l_id, 'approved', l_now - interval '1' day));
        add_raw('payments', 'payments_webhook', l_id, l_now,
                '{"payment_id":"' || l_id || '","order_ref":"B2B-UT-' || l_id || '",'
                || '"amount_cents":10000,"method":"PIX","status":"refunded"}');

        load_stg_payments('ut-' || new_id);

        select status, created_at, refunded_at into l_status, l_created_at, l_refund_at
          from hub_stg.stg_payments where payment_id = l_id;
        ut.expect(l_status).to_equal('REFUNDED');
        ut.expect(l_created_at).to_equal(l_now - interval '1' day - interval '1' hour);
        ut.expect(l_refund_at).to_equal(l_now);
    end payment_webhook_keeps_missing_fields;

    procedure invalid_row_is_rejected is
        l_good    varchar2(40) := 'pay_ut_' || new_id;
        l_bad     varchar2(40) := 'pay_ut_' || new_id;
        l_run     varchar2(40) := 'ut-' || new_id;
        l_now     timestamp := now_s;
        l_count   number;
        l_message varchar2(4000);
    begin
        add_raw('payments', 'payments_api', l_good, l_now, payment_json(l_good, 'approved', l_now));
        add_raw('payments', 'payments_api', l_bad, l_now, payment_json(l_bad, 'approved', l_now, '"abc"'));

        load_stg_payments(l_run);

        ut.expect(g_rejected).to_equal(1);
        select count(*) into l_count from hub_stg.stg_payments where payment_id in (l_good, l_bad);
        ut.expect(l_count).to_equal(1);
        select error_message into l_message
          from hub_stg.stg_rejects r
          join hub_raw.payments p on p.raw_id = r.raw_id
         where r.run_id = l_run and p.source_id = l_bad;
        ut.expect(l_message).to_be_like('ORA-01400%');
    end invalid_row_is_rejected;

    procedure rerun_writes_nothing is
        l_id  varchar2(40) := 'pay_ut_' || new_id;
        l_now timestamp := now_s;
    begin
        add_raw('payments', 'payments_api', l_id, l_now, payment_json(l_id, 'approved', l_now));
        load_stg_payments('ut-' || new_id);
        ut.expect(g_written).to_be_greater_or_equal(1);

        load_stg_payments('ut-' || new_id);
        ut.expect(g_written).to_equal(0);

        hub_dw.pkg_load_dw.load_dim_date('ut-' || new_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        hub_dw.pkg_load_dw.load_fct_payments('ut-' || new_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        hub_dw.pkg_load_dw.load_fct_payments('ut-' || new_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        ut.expect(g_written).to_equal(0);
    end rerun_writes_nothing;

    procedure scd2_segment_change_opens_version is
        l_code     varchar2(20) := erp_customer_code;
        l_t1       timestamp := now_s - interval '10' day;
        l_t2       timestamp := now_s - interval '5' day;
        l_versions number;
        l_current  varchar2(5);
        l_old_to   timestamp;
        l_new_from timestamp;
    begin
        add_raw('crm_customers', 'crm_api', l_code, l_t1, crm_json(l_code, 'A', 'a@ut.example', l_t1));
        load_customers_to_dw('ut-' || new_id);
        add_raw('crm_customers', 'crm_webhook', l_code, l_t2, crm_json(l_code, 'B', 'a@ut.example', l_t2));
        load_customers_to_dw('ut-' || new_id);

        select count(*) into l_versions from hub_dw.dim_customer where customer_code = l_code;
        ut.expect(l_versions).to_equal(2);
        select segment, valid_from into l_current, l_new_from
          from hub_dw.dim_customer where customer_code = l_code and is_current = 'Y';
        select valid_to into l_old_to
          from hub_dw.dim_customer where customer_code = l_code and is_current = 'N';
        ut.expect(l_current).to_equal('B');
        ut.expect(l_old_to).to_equal(l_t2);
        ut.expect(l_new_from).to_equal(l_old_to);
    end scd2_segment_change_opens_version;

    procedure scd1_email_change_keeps_version is
        l_code     varchar2(20) := erp_customer_code;
        l_t1       timestamp := now_s - interval '10' day;
        l_t2       timestamp := now_s - interval '5' day;
        l_versions number;
        l_email    varchar2(200);
    begin
        add_raw('crm_customers', 'crm_api', l_code, l_t1, crm_json(l_code, 'A', 'old@ut.example', l_t1));
        load_customers_to_dw('ut-' || new_id);
        add_raw('crm_customers', 'crm_webhook', l_code, l_t2, crm_json(l_code, 'A', 'new@ut.example', l_t2));
        load_customers_to_dw('ut-' || new_id);

        select count(*), max(email) into l_versions, l_email
          from hub_dw.dim_customer where customer_code = l_code;
        ut.expect(l_versions).to_equal(1);
        ut.expect(l_email).to_equal('new@ut.example');
    end scd1_email_change_keeps_version;

    procedure order_uses_customer_version_at_order_time is
        l_code    varchar2(20) := erp_customer_code;
        l_t1      timestamp := now_s - interval '10' day;
        l_t2      timestamp := now_s - interval '5' day;
        l_now      timestamp := now_s;
        l_order    number;
        l_customer number;
        l_wh       number;
        l_segment  varchar2(5);
        l_run     varchar2(40) := 'ut-' || new_id;
    begin
        add_raw('crm_customers', 'crm_api', l_code, l_t1, crm_json(l_code, 'A', 'a@ut.example', l_t1));
        load_customers_to_dw('ut-' || new_id);
        add_raw('crm_customers', 'crm_webhook', l_code, l_t2, crm_json(l_code, 'B', 'a@ut.example', l_t2));
        load_customers_to_dw('ut-' || new_id);

        -- pedido criado entre as duas versões (antes da mudança para o segmento B)
        select customer_id, warehouse_id into l_customer, l_wh
          from erp.customers where customer_code = l_code;
        insert into erp.orders (customer_id, warehouse_id, channel, order_date, status,
                                total_amount, created_at, updated_at)
        values (l_customer, l_wh, 'PHONE', trunc(l_t1) + 2, 'OPEN', 0,
                l_t1 + interval '2' day, l_now)
        returning order_id into l_order;

        -- backfill pelo dia do pedido: sem commit, o pedido não ganha SCN novo (ADR 0015)
        hub_stg.pkg_load_stg.load_orders(l_run, trunc(l_t1) + 2, trunc(l_t1) + 2, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        hub_dw.pkg_load_dw.load_dim_date(l_run, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        hub_dw.pkg_load_dw.load_fct_orders(l_run, trunc(l_t1) + 2, trunc(l_t1) + 2, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);

        select c.segment into l_segment
          from hub_dw.fct_orders o
          join hub_dw.dim_customer c on c.customer_sk = o.customer_sk
         where o.order_id = l_order;
        ut.expect(l_segment).to_equal('A');
    end order_uses_customer_version_at_order_time;

    procedure backfill_keeps_watermark is
        l_before number;
        l_after  number;
        l_day    date := trunc(sysdate) - 3;
    begin
        select max(last_scn) into l_before
          from hub_stg.load_watermarks where source_name = 'erp.orders';

        hub_stg.pkg_load_stg.load_orders('ut-' || new_id, l_day, l_day, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);

        select max(last_scn) into l_after
          from hub_stg.load_watermarks where source_name = 'erp.orders';
        ut.expect(l_after).to_equal(l_before, a_nulls_are_equal => true);
    end backfill_keeps_watermark;

    -- O ORA_ROWSCN só existe depois do commit, e o utPLSQL desfaz o teste no fim. Por isso o
    -- pedido "atrasado" é gravado e apagado em transações autônomas, que confirmam sozinhas.
    function commit_late_order return t_late_order is
        pragma autonomous_transaction;
        l_ids t_late_order;
    begin
        l_ids.price_table := erp.test_fixtures.new_price_table;
        l_ids.warehouse := erp.test_fixtures.new_warehouse;
        l_ids.customer := erp.test_fixtures.new_customer(l_ids.price_table, l_ids.warehouse);
        insert into erp.orders (customer_id, warehouse_id, channel, order_date, status,
                                total_amount, created_at, updated_at)
        values (l_ids.customer, l_ids.warehouse, 'PHONE', date '2000-01-01', 'OPEN', 0,
                timestamp '2000-01-01 10:00:00', timestamp '2000-01-01 10:00:00')
        returning order_id into l_ids.order_id;
        commit;
        return l_ids;
    end commit_late_order;

    procedure delete_late_order(p_ids in t_late_order) is
        pragma autonomous_transaction;
    begin
        delete from erp.orders where order_id = p_ids.order_id;
        delete from erp.customers where customer_id = p_ids.customer;
        delete from erp.warehouses where warehouse_id = p_ids.warehouse;
        delete from erp.price_tables where price_table_id = p_ids.price_table;
        commit;
    end delete_late_order;

    procedure erp_order_with_old_timestamp_is_loaded is
        l_ids   t_late_order;
        l_count number;
    begin
        -- primeira carga: a marca d'água fica no ponto atual
        hub_stg.pkg_load_stg.load_orders('ut-' || new_id, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);

        -- pedido confirmado depois, mas com a data gravada pela aplicação no passado
        l_ids := commit_late_order;
        begin
            hub_stg.pkg_load_stg.load_orders('ut-' || new_id, p_commit => false,
                x_read => g_read, x_written => g_written, x_rejected => g_rejected);
            select count(*) into l_count from hub_stg.stg_orders where order_id = l_ids.order_id;
        exception
            when others then
                delete_late_order(l_ids);
                raise;
        end;
        delete_late_order(l_ids);
        ut.expect(l_count).to_equal(1);
    end erp_order_with_old_timestamp_is_loaded;

    procedure backfill_skips_past_inventory_snapshot is
        l_count number;
    begin
        hub_dw.pkg_load_dw.load_fct_inventory_daily('ut-' || new_id, date '2000-01-01',
            date '2000-01-02', p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);
        ut.expect(g_written).to_equal(0);
        select count(*) into l_count
          from hub_dw.fct_inventory_daily where snapshot_date_key = 20000102;
        ut.expect(l_count).to_equal(0);
    end backfill_skips_past_inventory_snapshot;

    procedure lineage_is_recorded is
        l_id    varchar2(40) := 'pay_ut_' || new_id;
        l_run   varchar2(40) := 'ut-' || new_id;
        l_batch varchar2(40);
        l_rows  number;
        l_now   timestamp := now_s;
    begin
        add_raw('payments', 'payments_api', l_id, l_now, payment_json(l_id, 'approved', l_now));
        select batch_id into l_batch from hub_raw.payments where source_id = l_id;

        load_stg_payments(l_run);

        select rows_written into l_rows
          from hub_audit.lineage
         where run_id = l_run and target_table = 'STG_PAYMENTS' and source_batch_id = l_batch;
        ut.expect(l_rows).to_equal(1);
    end lineage_is_recorded;

    procedure dq_detects_b2b_order_missing_in_erp is
        l_ref      varchar2(40) := 'B2B-UT-' || new_id;
        l_run      varchar2(40) := 'ut-' || new_id;
        l_now      timestamp := now_s;
        l_critical number;
        l_warning  number;
        l_observed number;
    begin
        -- um pedido pago antigo que nunca chegou ao ERP e um recente (referência de "hoje")
        add_raw('b2b_orders', 'b2b_store_api', l_ref, timestamp '2000-01-02 00:00:00',
                '{"order_id":"' || l_ref || '","customer_code":"CLI-UT","status":"SHIPPED",'
                || '"payment_method":"PIX","total_amount_cents":1000,"items":[{"line_number":1}],'
                || '"created_at":"2000-01-01T10:00:00Z","updated_at":"2000-01-02T00:00:00Z"}');
        add_raw('b2b_orders', 'b2b_store_api', l_ref || '-NOVO', l_now,
                '{"order_id":"' || l_ref || '-NOVO","customer_code":"CLI-UT","status":"CANCELLED",'
                || '"payment_method":"PIX","total_amount_cents":1000,"items":[{"line_number":1}],'
                || '"created_at":"' || iso(l_now) || '","updated_at":"' || iso(l_now) || '"}');
        hub_stg.pkg_load_stg.load_b2b_orders(l_run, p_commit => false,
            x_read => g_read, x_written => g_written, x_rejected => g_rejected);

        hub_ops.pkg_data_quality.run_checks(l_run, p_commit => false,
            x_failed_critical => l_critical, x_failed_warning => l_warning);

        select observed_value into l_observed
          from hub_ops.data_quality_results
         where run_id = l_run and rule_name = 'paid_b2b_orders_in_erp';
        ut.expect(l_observed).to_be_greater_or_equal(1);
    end dq_detects_b2b_order_missing_in_erp;

end test_elt;
/
