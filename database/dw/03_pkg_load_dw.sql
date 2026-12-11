create or replace package pkg_load_dw authid definer as
    -- Cargas do dw a partir da stg. Mesmo contrato do pkg_load_stg:
    --   p_run_id, p_from/p_to (backfill por data do pedido), p_commit (false nos testes)
    -- Incremental: lê da stg só o que mudou desde a marca (ORA_ROWSCN das tabelas da stg).

    procedure load_dim_date(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_dim_product(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_dim_lot(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_dim_customer(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_fct_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_fct_payments(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    -- Foto do estoque do dia p_to (ou do último dia com pedidos).
    procedure load_fct_inventory_daily(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);
end pkg_load_dw;
/

create or replace package body pkg_load_dw as

    c_package constant varchar2(30) := 'PKG_LOAD_DW';
    -- Primeira versão de um cliente vale desde sempre: pedidos antigos também acham a versão.
    c_beginning constant timestamp := timestamp '1900-01-01 00:00:00';
    c_open_end  constant timestamp := timestamp '9999-12-31 00:00:00';

    -- ------------------------------------------------------------------ apoio

    -- Marca d'água pelo ORA_ROWSCN das tabelas da stg (ver o pacote da stg).
    function watermark(p_source in varchar2) return number is
        l_value number;
    begin
        select last_scn into l_value from load_watermarks where source_name = p_source;
        return l_value;
    exception
        when no_data_found then
            return null;
    end watermark;

    procedure save_watermark(p_source in varchar2, p_run_id in varchar2, p_scn in number) is
    begin
        if p_scn is null then
            return;
        end if;
        merge into load_watermarks t
        using (select p_source source_name from dual) s
           on (t.source_name = s.source_name)
         when matched then update
              set t.last_scn = greatest(nvl(t.last_scn, p_scn), p_scn),
                  t.last_run_id = p_run_id, t.updated_at = sys_extract_utc(systimestamp)
         when not matched then insert (source_name, last_scn, last_run_id)
              values (p_source, p_scn, p_run_id);
    end save_watermark;

    procedure record_lineage(p_run_id in varchar2, p_table in varchar2, p_source_table in varchar2) is
    begin
        execute immediate
            'insert into hub_audit.lineage'
            || ' (run_id, layer, target_table, source_system, source_table, source_batch_id, rows_written)'
            || ' select :run_id, ''DW'', :target, source_system, :source_table, source_batch_id, count(*)'
            || '   from ' || dbms_assert.simple_sql_name(p_table)
            || '  where load_run_id = :run_id2'
            || '  group by source_system, source_batch_id'
            using p_run_id, upper(p_table), p_source_table, p_run_id;
    end record_lineage;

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

    -- ------------------------------------------------------------------ dim_date

    -- Do primeiro pedido/pagamento até um ano depois do último (ou de hoje).
    procedure load_dim_date(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_today date := trunc(sys_extract_utc(systimestamp));
        l_first date;
        l_last  date;
    begin
        x_rejected := 0;
        select least(nvl(min(o.first_day), l_today), nvl(p_from, l_today)),
               greatest(nvl(max(o.last_day), l_today), nvl(p_to, l_today)) + 365
          into l_first, l_last
          from (
            select min(order_date) first_day, max(order_date) last_day from hub_stg.stg_orders
            union all
            select trunc(min(created_at)), trunc(max(created_at)) from hub_stg.stg_payments
          ) o;

        x_read := l_last - l_first + 1;
        merge into dim_date t
        using (
            select to_number(to_char(d, 'YYYYMMDD')) date_key, d full_date,
                   extract(year from d) year,
                   to_number(to_char(d, 'Q')) quarter,
                   extract(month from d) month,
                   to_char(d, 'fmMonth', 'nls_date_language=''BRAZILIAN PORTUGUESE''') month_name,
                   extract(day from d) day_of_month,
                   trunc(d) - trunc(d, 'IW') + 1 day_of_week,
                   to_char(d, 'fmDay', 'nls_date_language=''BRAZILIAN PORTUGUESE''') day_name,
                   case when trunc(d) - trunc(d, 'IW') >= 5 then 'Y' else 'N' end is_weekend
              from (select l_first + level - 1 d from dual connect by level <= l_last - l_first + 1)
        ) s
           on (t.date_key = s.date_key)
         when not matched then insert
              (date_key, full_date, year, quarter, month, month_name, day_of_month,
               day_of_week, day_name, is_weekend)
              values (s.date_key, s.full_date, s.year, s.quarter, s.month, s.month_name,
                      s.day_of_month, s.day_of_week, s.day_name, s.is_weekend);
        x_written := sql%rowcount;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_DIM_DATE', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_dim_date;

    -- ------------------------------------------------------------------ dim_product e dim_lot

    procedure load_dim_product(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from number := case when p_from is null then watermark('dim_product') end;
        l_max  number;
    begin
        x_rejected := 0;
        select count(*), max(ora_rowscn) into x_read, l_max
          from hub_stg.stg_products where l_from is null or ora_rowscn > l_from;

        merge into dim_product t
        using (
            select p.*, standard_hash(rawtohex(p.erp_row_hash) || rawtohex(p.b2b_row_hash), 'SHA256') hash
              from hub_stg.stg_products p
             where l_from is null or p.ora_rowscn > l_from
        ) s
           on (t.product_code = s.product_code)
         when matched then update
              set t.description = s.description, t.category = s.category,
                  t.active_ingredient = s.active_ingredient, t.manufacturer = s.manufacturer,
                  t.pack_size = s.pack_size, t.requires_prescription = s.requires_prescription,
                  t.list_price = s.list_price, t.b2b_unit_price = s.b2b_unit_price,
                  t.is_active = s.is_active, t.source_system = s.source_system,
                  t.source_batch_id = s.source_batch_id, t.load_run_id = p_run_id,
                  t.source_row_hash = s.hash
              where t.source_row_hash <> s.hash
         when not matched then insert
              (product_code, description, category, active_ingredient, manufacturer, pack_size,
               requires_prescription, list_price, b2b_unit_price, is_active, source_system,
               source_batch_id, load_run_id, source_row_hash)
              values (s.product_code, s.description, s.category, s.active_ingredient,
                      s.manufacturer, s.pack_size, s.requires_prescription, s.list_price,
                      s.b2b_unit_price, s.is_active, s.source_system, s.source_batch_id,
                      p_run_id, s.hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'dim_product', 'HUB_STG.STG_PRODUCTS');
        if p_from is null then
            save_watermark('dim_product', p_run_id, l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_DIM_PRODUCT', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_dim_product;

    procedure load_dim_lot(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from number := case when p_from is null then watermark('dim_lot') end;
        l_max  number;
    begin
        x_rejected := 0;
        select count(*), max(ora_rowscn) into x_read, l_max
          from hub_stg.stg_lots where l_from is null or ora_rowscn > l_from;

        merge into dim_lot t
        using (
            select l.lot_id, p.product_sk, l.lot_number, l.manufactured_on, l.expires_on,
                   l.source_system, l.source_batch_id, l.row_hash
              from hub_stg.stg_lots l
              join dim_product p on p.product_code = l.product_code
             where l_from is null or l.ora_rowscn > l_from
        ) s
           on (t.lot_id = s.lot_id)
         when matched then update
              set t.product_sk = s.product_sk, t.lot_number = s.lot_number,
                  t.manufactured_on = s.manufactured_on, t.expires_on = s.expires_on,
                  t.source_system = s.source_system, t.source_batch_id = s.source_batch_id,
                  t.load_run_id = p_run_id, t.source_row_hash = s.row_hash
              where t.source_row_hash <> s.row_hash
         when not matched then insert
              (lot_id, product_sk, lot_number, manufactured_on, expires_on, source_system,
               source_batch_id, load_run_id, source_row_hash)
              values (s.lot_id, s.product_sk, s.lot_number, s.manufactured_on, s.expires_on,
                      s.source_system, s.source_batch_id, p_run_id, s.row_hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'dim_lot', 'HUB_STG.STG_LOTS');
        if p_from is null then
            save_watermark('dim_lot', p_run_id, l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_DIM_LOT', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_dim_lot;

    -- ------------------------------------------------------------------ dim_customer (SCD 2)

    -- Três passos, nesta ordem:
    --   1. tipo 1: contato, e-mail, telefone e nome da cidade sobrescrevem a versão atual
    --   2. fecha a versão atual dos clientes cujo hash rastreado mudou (valid_to = mudança)
    --   3. abre a versão nova para quem ficou sem versão atual (novos e os fechados no passo 2)
    -- Rodar de novo sem mudança na stg não altera nada: o hash é igual ao da versão atual.
    procedure load_dim_customer(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from number := case when p_from is null then watermark('dim_customer') end;
        l_max  number;
    begin
        x_rejected := 0;
        select count(*), max(row_scn) into x_read, l_max
          from v_customer_source where l_from is null or row_scn > l_from;

        merge into dim_customer t
        using (select * from v_customer_source where l_from is null or row_scn > l_from) s
           on (t.customer_code = s.customer_code and t.is_current = 'Y')
         when matched then update
              set t.contact_name = s.contact_name, t.email = s.email, t.phone = s.phone,
                  t.city_name = s.city_name, t.updated_run_id = p_run_id
              where t.scd_hash = s.scd_hash
                and (decode(t.contact_name, s.contact_name, 0, 1) = 1
                     or decode(t.email, s.email, 0, 1) = 1
                     or decode(t.phone, s.phone, 0, 1) = 1
                     or decode(t.city_name, s.city_name, 0, 1) = 1);
        x_written := sql%rowcount;

        -- UPDATE e não MERGE: o MERGE não deixa alterar is_current, que está na condição ON.
        update dim_customer t
           set t.valid_to = greatest(
                   (select s.changed_at from v_customer_source s where s.customer_code = t.customer_code),
                   t.valid_from + interval '1' second),
               t.is_current = 'N',
               t.updated_run_id = p_run_id
         where t.is_current = 'Y'
           and exists (select 1 from v_customer_source s
                        where s.customer_code = t.customer_code
                          and (l_from is null or s.row_scn > l_from)
                          and s.scd_hash <> t.scd_hash);

        insert into dim_customer (
            customer_code, legal_name, trade_name, customer_type, segment, city_ibge_code,
            city_name, state, price_table_name, warehouse_code, is_active, is_erp_customer,
            contact_name, email, phone, scd_hash, valid_from, source_system, source_batch_id,
            load_run_id)
        select s.customer_code, s.legal_name, s.trade_name, s.customer_type, s.segment,
               s.city_ibge_code, s.city_name, s.state, s.price_table_name, s.warehouse_code,
               s.is_active, s.is_erp_customer, s.contact_name, s.email, s.phone, s.scd_hash,
               nvl((select max(h.valid_to) from dim_customer h where h.customer_code = s.customer_code),
                   c_beginning),
               s.source_system, s.source_batch_id, p_run_id
          from v_customer_source s
         where (l_from is null or s.row_scn > l_from)
           and not exists (select 1 from dim_customer c
                            where c.customer_code = s.customer_code and c.is_current = 'Y');
        x_written := x_written + sql%rowcount;

        record_lineage(p_run_id, 'dim_customer', 'HUB_STG.STG_CUSTOMERS');
        if p_from is null then
            save_watermark('dim_customer', p_run_id, l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_DIM_CUSTOMER', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_dim_customer;

    -- ------------------------------------------------------------------ fct_orders e itens

    -- O cliente do fato é a versão vigente quando o pedido foi criado (não a atual).
    procedure load_fct_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from number := case when p_from is null then watermark('fct_orders') end;
        l_max  number;
    begin
        x_rejected := 0;
        select count(*), max(o.ora_rowscn) into x_read, l_max
          from hub_stg.stg_orders o
         where (p_from is not null and o.order_date between p_from and p_to)
            or (p_from is null and (l_from is null or o.ora_rowscn > l_from));

        merge into fct_orders t
        using (
            select x.*,
                   standard_hash(rawtohex(x.row_hash) || '|' || x.customer_sk || '|'
                                 || x.item_count || '|' || x.total_quantity, 'SHA256') hash
              from (
                select o.order_id, to_number(to_char(o.order_date, 'YYYYMMDD')) order_date_key, c.customer_sk,
                       o.customer_code, o.warehouse_code, o.channel, o.external_order_ref,
                       o.status, o.total_amount, nvl(i.item_count, 0) item_count,
                       nvl(i.total_quantity, 0) total_quantity, o.invoice_number, o.invoiced_at,
                       o.source_system, o.source_batch_id, o.row_hash
                  from hub_stg.stg_orders o
                  outer apply (
                      select count(*) item_count, sum(quantity) total_quantity
                        from hub_stg.stg_order_items oi
                       where oi.order_id = o.order_id
                  ) i
                  left join dim_customer c
                    on c.customer_code = o.customer_code
                   and o.erp_created_at >= c.valid_from and o.erp_created_at < c.valid_to
                 where (p_from is not null and o.order_date between p_from and p_to)
                    or (p_from is null and (l_from is null or o.ora_rowscn > l_from))
              ) x
        ) s
           on (t.order_id = s.order_id)
         when matched then update
              set t.order_date_key = s.order_date_key, t.customer_sk = s.customer_sk,
                  t.customer_code = s.customer_code, t.warehouse_code = s.warehouse_code,
                  t.channel = s.channel, t.external_order_ref = s.external_order_ref,
                  t.status = s.status, t.total_amount = s.total_amount,
                  t.item_count = s.item_count, t.total_quantity = s.total_quantity,
                  t.invoice_number = s.invoice_number, t.invoiced_at = s.invoiced_at,
                  t.source_system = s.source_system, t.source_batch_id = s.source_batch_id,
                  t.load_run_id = p_run_id, t.source_row_hash = s.hash
              where t.source_row_hash <> s.hash
         when not matched then insert
              (order_id, order_date_key, customer_sk, customer_code, warehouse_code, channel,
               external_order_ref, status, total_amount, item_count, total_quantity,
               invoice_number, invoiced_at, source_system, source_batch_id, load_run_id,
               source_row_hash)
              values (s.order_id, s.order_date_key, s.customer_sk, s.customer_code,
                      s.warehouse_code, s.channel, s.external_order_ref, s.status,
                      s.total_amount, s.item_count, s.total_quantity, s.invoice_number,
                      s.invoiced_at, s.source_system, s.source_batch_id, p_run_id, s.hash);
        x_written := sql%rowcount;

        merge into fct_order_items t
        using (
            select x.*,
                   standard_hash(rawtohex(x.row_hash) || '|' || x.customer_sk || '|'
                                 || x.product_sk || '|' || x.order_date_key, 'SHA256') hash
              from (
                select oi.order_id, oi.line_number, to_number(to_char(o.order_date, 'YYYYMMDD')) order_date_key,
                       c.customer_sk, p.product_sk, oi.quantity, oi.unit_price, oi.line_amount,
                       oi.source_system, oi.source_batch_id, oi.row_hash
                  from hub_stg.stg_order_items oi
                  join hub_stg.stg_orders o on o.order_id = oi.order_id
                  left join dim_product p on p.product_code = oi.product_code
                  left join dim_customer c
                    on c.customer_code = o.customer_code
                   and o.erp_created_at >= c.valid_from and o.erp_created_at < c.valid_to
                 where (p_from is not null and o.order_date between p_from and p_to)
                    or (p_from is null and (l_from is null or oi.ora_rowscn > l_from or o.ora_rowscn > l_from))
              ) x
        ) s
           on (t.order_id = s.order_id and t.line_number = s.line_number)
         when matched then update
              set t.order_date_key = s.order_date_key, t.customer_sk = s.customer_sk,
                  t.product_sk = s.product_sk, t.quantity = s.quantity,
                  t.unit_price = s.unit_price, t.line_amount = s.line_amount,
                  t.source_system = s.source_system, t.source_batch_id = s.source_batch_id,
                  t.load_run_id = p_run_id, t.source_row_hash = s.hash
              where t.source_row_hash <> s.hash
         when not matched then insert
              (order_id, line_number, order_date_key, customer_sk, product_sk, quantity,
               unit_price, line_amount, source_system, source_batch_id, load_run_id,
               source_row_hash)
              values (s.order_id, s.line_number, s.order_date_key, s.customer_sk, s.product_sk,
                      s.quantity, s.unit_price, s.line_amount, s.source_system,
                      s.source_batch_id, p_run_id, s.hash);
        x_written := x_written + sql%rowcount;

        record_lineage(p_run_id, 'fct_orders', 'HUB_STG.STG_ORDERS');
        record_lineage(p_run_id, 'fct_order_items', 'HUB_STG.STG_ORDER_ITEMS');
        if p_from is null then
            save_watermark('fct_orders', p_run_id, l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_FCT_ORDERS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_fct_orders;

    -- ------------------------------------------------------------------ fct_payments

    -- Também relê pagamentos cujo pedido B2B chegou ao ERP depois (order_id passa a existir).
    procedure load_fct_payments(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from number := case when p_from is null then watermark('fct_payments') end;
        l_max  number;
    begin
        x_rejected := 0;
        select count(*), max(greatest(p.ora_rowscn, nvl(o.ora_rowscn, p.ora_rowscn)))
          into x_read, l_max
          from hub_stg.stg_payments p
          left join hub_stg.stg_orders o on o.external_order_ref = p.order_ref
         where (p_from is not null and p.created_at >= p_from and p.created_at < p_to + 1)
            or (p_from is null and (l_from is null or p.ora_rowscn > l_from or o.ora_rowscn > l_from));

        merge into fct_payments t
        using (
            select x.*,
                   standard_hash(rawtohex(x.row_hash) || '|' || x.order_id || '|' || x.customer_sk,
                                 'SHA256') hash
              from (
                select p.payment_id, p.order_ref, o.order_id,
                       to_number(to_char(trunc(p.created_at), 'YYYYMMDD')) created_date_key, c.customer_sk, p.method,
                       p.status, p.amount, p.approved_at, p.declined_at, p.refunded_at,
                       p.source_system, p.source_batch_id, p.row_hash
                  from hub_stg.stg_payments p
                  left join hub_stg.stg_orders o on o.external_order_ref = p.order_ref
                  left join hub_stg.stg_b2b_orders b on b.order_ref = p.order_ref
                  left join dim_customer c
                    on c.customer_code = b.customer_code
                   and p.created_at >= c.valid_from and p.created_at < c.valid_to
                 where (p_from is not null and p.created_at >= p_from and p.created_at < p_to + 1)
                    or (p_from is null and (l_from is null or p.ora_rowscn > l_from or o.ora_rowscn > l_from))
              ) x
        ) s
           on (t.payment_id = s.payment_id)
         when matched then update
              set t.order_ref = s.order_ref, t.order_id = s.order_id,
                  t.created_date_key = s.created_date_key, t.customer_sk = s.customer_sk,
                  t.method = s.method, t.status = s.status, t.amount = s.amount,
                  t.approved_at = s.approved_at, t.declined_at = s.declined_at,
                  t.refunded_at = s.refunded_at, t.source_system = s.source_system,
                  t.source_batch_id = s.source_batch_id, t.load_run_id = p_run_id,
                  t.source_row_hash = s.hash
              where t.source_row_hash <> s.hash
         when not matched then insert
              (payment_id, order_ref, order_id, created_date_key, customer_sk, method, status,
               amount, approved_at, declined_at, refunded_at, source_system, source_batch_id,
               load_run_id, source_row_hash)
              values (s.payment_id, s.order_ref, s.order_id, s.created_date_key, s.customer_sk,
                      s.method, s.status, s.amount, s.approved_at, s.declined_at, s.refunded_at,
                      s.source_system, s.source_batch_id, p_run_id, s.hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'fct_payments', 'HUB_STG.STG_PAYMENTS');
        if p_from is null then
            save_watermark('fct_payments', p_run_id, l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_FCT_PAYMENTS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_fct_payments;

    -- ------------------------------------------------------------------ fct_inventory_daily

    procedure load_fct_inventory_daily(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_day date;
    begin
        x_rejected := 0;
        x_read := 0;
        x_written := 0;
        -- A foto é do dia de negócio: o último dia com pedidos no ERP. No projeto o calendário
        -- é simulado; em produção seria o dia de hoje.
        select nvl(max(order_date), trunc(sys_extract_utc(systimestamp)))
          into l_day from hub_stg.stg_orders;
        -- O ERP só guarda o saldo atual. Um backfill de dias passados não tem como refazer a
        -- foto daqueles dias, então não grava nada (em vez de pôr o saldo de hoje na data antiga).
        if p_to is not null and p_to < l_day then
            finish(p_commit);
            return;
        end if;
        select count(*) into x_read from hub_stg.stg_stock;

        merge into fct_inventory_daily t
        using (
            select x.*,
                   case
                       when x.days_to_expiry < 0 then 'VENCIDO'
                       when x.days_to_expiry <= 30 then '0-30'
                       when x.days_to_expiry <= 60 then '31-60'
                       when x.days_to_expiry <= 90 then '61-90'
                       else '90+'
                   end expiry_bucket,
                   standard_hash(x.qty_on_hand || '|' || x.qty_reserved || '|' || x.days_to_expiry
                                 || '|' || x.product_sk, 'SHA256') hash
              from (
                select to_number(to_char(l_day, 'YYYYMMDD')) snapshot_date_key, s.warehouse_code, l.lot_sk, l.product_sk,
                       s.qty_on_hand, s.qty_reserved, s.qty_on_hand - s.qty_reserved qty_available,
                       l.expires_on - l_day days_to_expiry, s.source_system, s.source_batch_id
                  from hub_stg.stg_stock s
                  join dim_lot l on l.lot_id = s.lot_id
              ) x
        ) s
           on (t.snapshot_date_key = s.snapshot_date_key and t.warehouse_code = s.warehouse_code
               and t.lot_sk = s.lot_sk)
         when matched then update
              set t.product_sk = s.product_sk, t.qty_on_hand = s.qty_on_hand,
                  t.qty_reserved = s.qty_reserved, t.qty_available = s.qty_available,
                  t.days_to_expiry = s.days_to_expiry, t.expiry_bucket = s.expiry_bucket,
                  t.source_system = s.source_system, t.source_batch_id = s.source_batch_id,
                  t.load_run_id = p_run_id, t.source_row_hash = s.hash
              where t.source_row_hash <> s.hash
         when not matched then insert
              (snapshot_date_key, warehouse_code, lot_sk, product_sk, qty_on_hand, qty_reserved,
               qty_available, days_to_expiry, expiry_bucket, source_system, source_batch_id,
               load_run_id, source_row_hash)
              values (s.snapshot_date_key, s.warehouse_code, s.lot_sk, s.product_sk,
                      s.qty_on_hand, s.qty_reserved, s.qty_available, s.days_to_expiry,
                      s.expiry_bucket, s.source_system, s.source_batch_id, p_run_id, s.hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'fct_inventory_daily', 'HUB_STG.STG_STOCK');
        finish(p_commit);
    exception
        when others then
            fail('LOAD_FCT_INVENTORY_DAILY', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_fct_inventory_daily;

end pkg_load_dw;
/
