create or replace package pkg_data_quality authid definer as
    -- Roda as regras de qualidade sobre stg e dw e grava o resultado de cada uma em
    -- data_quality_results. Uma regra passa quando observed_value <= threshold.
    -- CRITICAL reprovada deve parar o pipeline; WARNING só avisa.
    procedure run_checks(
        p_run_id in varchar2,
        p_commit in boolean default true,
        x_failed_critical out number,
        x_failed_warning out number);
end pkg_data_quality;
/

create or replace package body pkg_data_quality as

    procedure check_rule(
        p_run_id in varchar2, p_rule in varchar2, p_table in varchar2, p_severity in varchar2,
        p_observed in number, p_threshold in number, p_description in varchar2,
        x_failed_critical in out number, x_failed_warning in out number
    ) is
        l_status varchar2(10) := case when p_observed <= p_threshold then 'PASS' else 'FAIL' end;
    begin
        insert into data_quality_results
            (run_id, rule_name, table_name, severity, status, observed_value, threshold, description)
        values (p_run_id, p_rule, p_table, p_severity, l_status, p_observed, p_threshold, p_description);
        if l_status = 'FAIL' then
            if p_severity = 'CRITICAL' then
                x_failed_critical := x_failed_critical + 1;
            else
                x_failed_warning := x_failed_warning + 1;
            end if;
        end if;
    end check_rule;

    procedure run_checks(
        p_run_id in varchar2,
        p_commit in boolean default true,
        x_failed_critical out number,
        x_failed_warning out number
    ) is
        l_value number;
    begin
        x_failed_critical := 0;
        x_failed_warning := 0;

        -- Conciliação de contagem: todo pedido do ERP chegou ao dw.
        select abs((select count(*) from erp.orders) - (select count(*) from hub_dw.fct_orders))
          into l_value from dual;
        check_rule(p_run_id, 'orders_count_matches_erp', 'FCT_ORDERS', 'CRITICAL', l_value, 0,
                   'Diferença entre a quantidade de pedidos no ERP e no dw.',
                   x_failed_critical, x_failed_warning);

        -- Conciliação de valor: soma dos pedidos não cancelados igual à do ERP.
        select abs(nvl((select sum(total_amount) from erp.orders where status <> 'CANCELLED'), 0)
                   - nvl((select sum(total_amount) from hub_dw.fct_orders where status <> 'CANCELLED'), 0))
          into l_value from dual;
        check_rule(p_run_id, 'orders_amount_matches_erp', 'FCT_ORDERS', 'CRITICAL', l_value, 0,
                   'Diferença em R$ entre o total dos pedidos no ERP e no dw.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.fct_orders o
         where o.status <> 'CANCELLED'
           and o.total_amount <> (select nvl(sum(i.line_amount), 0)
                                    from hub_dw.fct_order_items i where i.order_id = o.order_id);
        check_rule(p_run_id, 'order_total_matches_items', 'FCT_ORDERS', 'CRITICAL', l_value, 0,
                   'Pedidos cujo total difere da soma dos itens.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.fct_order_items i
         where not exists (select 1 from hub_dw.fct_orders o where o.order_id = i.order_id);
        check_rule(p_run_id, 'items_have_order', 'FCT_ORDER_ITEMS', 'CRITICAL', l_value, 0,
                   'Itens sem o pedido correspondente.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.fct_orders where customer_sk is null;
        check_rule(p_run_id, 'orders_have_customer', 'FCT_ORDERS', 'CRITICAL', l_value, 0,
                   'Pedidos sem versão do cliente vigente na data do pedido.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.fct_order_items where product_sk is null;
        check_rule(p_run_id, 'items_have_product', 'FCT_ORDER_ITEMS', 'CRITICAL', l_value, 0,
                   'Itens com produto que não existe na dim_product.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from (select customer_code from hub_dw.dim_customer
                 group by customer_code
                having count(case when is_current = 'Y' then 1 end) <> 1);
        check_rule(p_run_id, 'customer_one_current_version', 'DIM_CUSTOMER', 'CRITICAL', l_value, 0,
                   'Clientes sem exatamente uma versão atual (SCD 2).',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.dim_customer a
          join hub_dw.dim_customer b
            on b.customer_code = a.customer_code and b.customer_sk <> a.customer_sk
           and b.valid_from < a.valid_to and a.valid_from < b.valid_to;
        check_rule(p_run_id, 'customer_versions_do_not_overlap', 'DIM_CUSTOMER', 'CRITICAL', l_value, 0,
                   'Versões do mesmo cliente com vigências sobrepostas.',
                   x_failed_critical, x_failed_warning);

        -- Pedido pago na loja B2B que não chegou ao ERP depois de 1 dia (falha de replicação).
        select count(*) into l_value
          from hub_stg.stg_b2b_orders b
         where b.status in ('SHIPPED', 'REFUNDED')
           and b.created_at < (select max(created_at) from hub_stg.stg_b2b_orders) - interval '1' day
           and not exists (select 1 from hub_stg.stg_orders o where o.external_order_ref = b.order_ref);
        check_rule(p_run_id, 'paid_b2b_orders_in_erp', 'STG_B2B_ORDERS', 'WARNING', l_value, 0,
                   'Pedidos B2B pagos há mais de 1 dia que não existem no ERP.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_stg.stg_payments p
          join hub_stg.stg_b2b_orders b on b.order_ref = p.order_ref
         where p.amount <> b.total_amount;
        check_rule(p_run_id, 'payment_amount_matches_order', 'STG_PAYMENTS', 'WARNING', l_value, 0,
                   'Pagamentos com valor diferente do pedido B2B.',
                   x_failed_critical, x_failed_warning);

        select count(*) into l_value
          from hub_dw.fct_inventory_daily f
         where f.snapshot_date_key = (select max(snapshot_date_key) from hub_dw.fct_inventory_daily)
           and f.expiry_bucket = 'VENCIDO' and f.qty_on_hand > 0;
        check_rule(p_run_id, 'no_expired_stock', 'FCT_INVENTORY_DAILY', 'WARNING', l_value, 0,
                   'Lotes vencidos ainda com saldo em estoque na última foto.',
                   x_failed_critical, x_failed_warning);

        if p_commit then
            commit;
        end if;
    exception
        when others then
            hub_audit.pkg_error_log.log_error(
                'PKG_DATA_QUALITY', 'RUN_CHECKS', 'run_id=' || p_run_id, sqlcode, sqlerrm);
            if p_commit then
                rollback;
            end if;
            raise;
    end run_checks;

end pkg_data_quality;
/
