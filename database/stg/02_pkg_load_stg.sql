create or replace package pkg_load_stg authid definer as
    -- Cargas da camada stg. Todas seguem o mesmo contrato:
    --   p_run_id    execução em hub_ops.pipeline_runs (vira load_run_id e linhagem)
    --   p_from/p_to backfill: reprocessa o intervalo sem mexer na marca d'água
    --   p_commit    false nos testes (utPLSQL desfaz tudo no fim de cada teste)
    --   x_read, x_written, x_rejected  contagens para o pipeline_runs
    -- Reexecutar qualquer carga não duplica nada: MERGE pela chave de negócio e
    -- atualização só quando o hash das colunas mudou.

    procedure load_municipalities(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_customers(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_products(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_lots(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_stock(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_b2b_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_payments(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);

    procedure load_supplier_prices(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number);
end pkg_load_stg;
/

create or replace package body pkg_load_stg as

    c_package    constant varchar2(30) := 'PKG_LOAD_STG';
    -- Folga na marca d'água do ERP: uma transação que gravou um pouco antes da leitura,
    -- mas só confirmou depois, ainda é lida na próxima execução (o MERGE absorve a repetição).
    c_overlap    constant interval day to second := interval '5' minute;
    c_batch_size constant pls_integer := 1000;

    -- ORA-24381: erros em FORALL ... SAVE EXCEPTIONS
    e_bulk_errors exception;
    pragma exception_init(e_bulk_errors, -24381);

    type t_ids is table of number index by pls_integer;

    -- ------------------------------------------------------------------ apoio

    function raw_watermark(p_source in varchar2) return number is
        l_value number;
    begin
        select last_raw_id into l_value from load_watermarks where source_name = p_source;
        return nvl(l_value, 0);
    exception
        when no_data_found then
            return 0;
    end raw_watermark;

    function ts_watermark(p_source in varchar2) return timestamp is
        l_value timestamp(6);
    begin
        select last_changed_at into l_value from load_watermarks where source_name = p_source;
        return l_value;
    exception
        when no_data_found then
            return null;
    end ts_watermark;

    -- A marca só anda para frente.
    procedure save_watermark(
        p_source in varchar2, p_run_id in varchar2,
        p_raw_id in number default null, p_changed_at in timestamp default null
    ) is
    begin
        merge into load_watermarks t
        using (select p_source source_name from dual) s
           on (t.source_name = s.source_name)
         when matched then update
              set t.last_raw_id = greatest(nvl(t.last_raw_id, 0), nvl(p_raw_id, 0)),
                  t.last_changed_at = case
                      when t.last_changed_at is null then p_changed_at
                      when p_changed_at is null then t.last_changed_at
                      else greatest(t.last_changed_at, p_changed_at)
                  end,
                  t.last_run_id = p_run_id,
                  t.updated_at = sys_extract_utc(systimestamp)
         when not matched then insert (source_name, last_raw_id, last_changed_at, last_run_id)
              values (p_source, p_raw_id, p_changed_at, p_run_id);
    end save_watermark;

    -- Uma linha de linhagem por (origem, lote) gravado nesta execução.
    procedure record_lineage(p_run_id in varchar2, p_table in varchar2, p_source_table in varchar2) is
    begin
        execute immediate
            'insert into hub_audit.lineage'
            || ' (run_id, layer, target_table, source_system, source_table, source_batch_id, rows_written)'
            || ' select :run_id, ''STG'', :target, source_system, :source_table, source_batch_id, count(*)'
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

    -- Guarda os erros de um FORALL ... SAVE EXCEPTIONS em stg_rejects. Copia
    -- SQL%BULK_EXCEPTIONS antes de qualquer outro comando, que zeraria a lista.
    procedure save_rejects(p_run_id in varchar2, p_source_table in varchar2, p_ids in t_ids,
                           x_rejected in out number) is
        type t_messages is table of varchar2(4000) index by pls_integer;
        l_raw_ids  t_ids;
        l_codes    t_ids;
        l_messages t_messages;
    begin
        for j in 1 .. sql%bulk_exceptions.count loop
            l_raw_ids(j) := p_ids(sql%bulk_exceptions(j).error_index);
            l_codes(j) := -sql%bulk_exceptions(j).error_code;
            l_messages(j) := sqlerrm(l_codes(j));
            if l_codes(j) in (-1400, -1407) then
                l_messages(j) := l_messages(j) || ' (campo obrigatório ausente ou inválido no JSON)';
            end if;
        end loop;
        forall j in 1 .. l_raw_ids.count
            insert into stg_rejects (run_id, source_table, raw_id, error_code, error_message)
            values (p_run_id, p_source_table, l_raw_ids(j), l_codes(j), l_messages(j));
        x_rejected := x_rejected + l_raw_ids.count;
    end save_rejects;

    -- ------------------------------------------------------------------ IBGE

    procedure load_municipalities(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from_id number := case when p_from is null then raw_watermark('hub_raw.ibge_municipalities') else 0 end;
        l_max_id  number;
    begin
        x_rejected := 0;
        select count(*), max(raw_id) into x_read, l_max_id
          from hub_raw.ibge_municipalities where raw_id > l_from_id;

        merge into stg_municipalities t
        using (
            select x.*, standard_hash(json_array(x.name, x.state null on null), 'SHA256') row_hash
              from (
                select json_value(r.payload, '$.id' returning number error on error) ibge_code,
                       json_value(r.payload, '$.nome' returning varchar2(100) error on error) name,
                       json_value(r.payload, '$.uf' returning varchar2(2) error on error) state,
                       r.source_system, r.batch_id,
                       row_number() over (partition by r.source_id order by r.raw_id desc) rn
                  from hub_raw.ibge_municipalities r
                 where r.raw_id > l_from_id
              ) x
             where x.rn = 1
        ) s
           on (t.ibge_code = s.ibge_code)
         when matched then update
              set t.name = s.name, t.state = s.state, t.source_system = s.source_system,
                  t.source_batch_id = s.batch_id, t.load_run_id = p_run_id,
                  t.loaded_at = sys_extract_utc(systimestamp), t.row_hash = s.row_hash
              where t.row_hash <> s.row_hash
         when not matched then insert
              (ibge_code, name, state, source_system, source_batch_id, load_run_id, row_hash)
              values (s.ibge_code, s.name, s.state, s.source_system, s.batch_id, p_run_id, s.row_hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'stg_municipalities', 'HUB_RAW.IBGE_MUNICIPALITIES');
        if p_from is null then
            save_watermark('hub_raw.ibge_municipalities', p_run_id, p_raw_id => l_max_id);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_MUNICIPALITIES', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_municipalities;

    -- ------------------------------------------------------------------ clientes

    -- ERP manda nas condições comerciais (tabela de preço, depósito, crédito, ativo).
    -- O CRM manda no cadastro comercial (nomes, tipo, cidade, segmento, contato).
    -- Um cliente que só existe no CRM entra com is_erp_customer = 'N'.
    procedure load_customers(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_erp_from timestamp(6);
        l_crm_from number := case when p_from is null then raw_watermark('hub_raw.crm_customers') else 0 end;
        l_erp_max  timestamp(6);
        l_crm_max  number;
        l_erp_read number;
    begin
        x_rejected := 0;
        if p_from is null then
            l_erp_from := ts_watermark('erp.customers') - c_overlap;
        end if;

        select count(*), max(updated_at) into l_erp_read, l_erp_max
          from erp.customers where l_erp_from is null or updated_at > l_erp_from;

        merge into stg_customers t
        using (
            select x.*,
                   standard_hash(json_array(x.customer_id, x.cnpj, x.price_table_name, x.warehouse_code,
                                            x.credit_limit, x.is_active null on null), 'SHA256') erp_row_hash
              from (
                select c.customer_code, c.customer_id, c.legal_name, c.trade_name, c.cnpj,
                       c.customer_type, c.city_ibge_code, c.state, pt.name price_table_name,
                       w.warehouse_code, c.credit_limit, c.is_active, c.updated_at
                  from erp.customers c
                  join erp.price_tables pt on pt.price_table_id = c.price_table_id
                  join erp.warehouses w on w.warehouse_id = c.warehouse_id
                 where l_erp_from is null or c.updated_at > l_erp_from
              ) x
        ) s
           on (t.customer_code = s.customer_code)
         when matched then update
              set t.erp_customer_id = s.customer_id, t.cnpj = s.cnpj,
                  t.price_table_name = s.price_table_name, t.warehouse_code = s.warehouse_code,
                  t.credit_limit = s.credit_limit, t.is_active = s.is_active,
                  t.is_erp_customer = 'Y', t.erp_updated_at = s.updated_at,
                  t.source_system = 'erp', t.source_batch_id = p_run_id, t.load_run_id = p_run_id,
                  t.loaded_at = sys_extract_utc(systimestamp), t.erp_row_hash = s.erp_row_hash
              where t.erp_row_hash is null or t.erp_row_hash <> s.erp_row_hash
         when not matched then insert
              (customer_code, erp_customer_id, legal_name, trade_name, cnpj, customer_type,
               city_ibge_code, state, price_table_name, warehouse_code, credit_limit, is_active,
               is_erp_customer, erp_updated_at, source_system, source_batch_id, load_run_id,
               erp_row_hash)
              values (s.customer_code, s.customer_id, s.legal_name, s.trade_name, s.cnpj,
                      s.customer_type, s.city_ibge_code, s.state, s.price_table_name,
                      s.warehouse_code, s.credit_limit, s.is_active, 'Y', s.updated_at, 'erp',
                      p_run_id, p_run_id, s.erp_row_hash);
        x_written := sql%rowcount;

        -- CRM: a versão mais nova de cada cliente entre as linhas novas da raw. Uma versão
        -- mais antiga que a já gravada (evento fora de ordem) não sobrescreve.
        select count(*), max(raw_id) into x_read, l_crm_max
          from hub_raw.crm_customers
         where (p_from is null and raw_id > l_crm_from)
            or (p_from is not null and source_updated_at >= p_from and source_updated_at < p_to + 1);
        x_read := x_read + l_erp_read;

        merge into stg_customers t
        using (
            select x.*,
                   standard_hash(json_array(x.legal_name, x.trade_name, x.customer_type,
                                            x.city_ibge_code, x.state, x.segment, x.contact_name,
                                            x.email, x.phone null on null), 'SHA256') crm_row_hash
              from (
                select json_value(r.payload, '$.customer_code' returning varchar2(20) error on error) customer_code,
                       json_value(r.payload, '$.legal_name' returning varchar2(200) error on error) legal_name,
                       json_value(r.payload, '$.trade_name' returning varchar2(120) error on error) trade_name,
                       json_value(r.payload, '$.cnpj' returning varchar2(14)) cnpj,
                       json_value(r.payload, '$.customer_type' returning varchar2(10) error on error) customer_type,
                       json_value(r.payload, '$.city_ibge_code' returning number error on error) city_ibge_code,
                       json_value(r.payload, '$.state' returning varchar2(2) error on error) state,
                       json_value(r.payload, '$.segment' returning varchar2(5)) segment,
                       json_value(r.payload, '$.contact_name' returning varchar2(120)) contact_name,
                       json_value(r.payload, '$.email' returning varchar2(200)) email,
                       json_value(r.payload, '$.phone' returning varchar2(40)) phone,
                       json_value(r.payload, '$.updated_at' returning timestamp error on error) crm_updated_at,
                       r.source_system, r.batch_id,
                       row_number() over (
                           partition by r.source_id
                           order by json_value(r.payload, '$.updated_at' returning timestamp) desc,
                                    r.raw_id desc) rn
                  from hub_raw.crm_customers r
                 where (p_from is null and r.raw_id > l_crm_from)
                    or (p_from is not null and r.source_updated_at >= p_from
                        and r.source_updated_at < p_to + 1)
              ) x
             where x.rn = 1
        ) s
           on (t.customer_code = s.customer_code)
         when matched then update
              set t.legal_name = s.legal_name, t.trade_name = s.trade_name,
                  t.customer_type = s.customer_type, t.city_ibge_code = s.city_ibge_code,
                  t.state = s.state, t.segment = s.segment, t.contact_name = s.contact_name,
                  t.email = s.email, t.phone = s.phone, t.crm_updated_at = s.crm_updated_at,
                  t.cnpj = coalesce(t.cnpj, s.cnpj),
                  t.source_system = s.source_system, t.source_batch_id = s.batch_id,
                  t.load_run_id = p_run_id, t.loaded_at = sys_extract_utc(systimestamp),
                  t.crm_row_hash = s.crm_row_hash
              where (t.crm_updated_at is null or s.crm_updated_at > t.crm_updated_at)
                and (t.crm_row_hash is null or t.crm_row_hash <> s.crm_row_hash)
         when not matched then insert
              (customer_code, legal_name, trade_name, cnpj, customer_type, city_ibge_code, state,
               segment, contact_name, email, phone, is_erp_customer, crm_updated_at,
               source_system, source_batch_id, load_run_id, crm_row_hash)
              values (s.customer_code, s.legal_name, s.trade_name, s.cnpj, s.customer_type,
                      s.city_ibge_code, s.state, s.segment, s.contact_name, s.email, s.phone, 'N',
                      s.crm_updated_at, s.source_system, s.batch_id, p_run_id, s.crm_row_hash);
        x_written := x_written + sql%rowcount;

        record_lineage(p_run_id, 'stg_customers', 'ERP.CUSTOMERS+HUB_RAW.CRM_CUSTOMERS');
        if p_from is null then
            save_watermark('erp.customers', p_run_id, p_changed_at => l_erp_max);
            save_watermark('hub_raw.crm_customers', p_run_id, p_raw_id => l_crm_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_CUSTOMERS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_customers;

    -- ------------------------------------------------------------------ produtos

    procedure load_products(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_erp_from timestamp(6);
        l_b2b_from number := case when p_from is null then raw_watermark('hub_raw.b2b_products') else 0 end;
        l_erp_max  timestamp(6);
        l_b2b_max  number;
        l_b2b_read number;
    begin
        x_rejected := 0;
        if p_from is null then
            l_erp_from := ts_watermark('erp.products') - c_overlap;
        end if;

        select count(*), max(updated_at) into x_read, l_erp_max
          from erp.products where l_erp_from is null or updated_at > l_erp_from;

        merge into stg_products t
        using (
            select p.*,
                   standard_hash(json_array(p.product_id, p.description, p.category,
                                            p.active_ingredient, p.manufacturer, p.pack_size,
                                            p.requires_prescription, p.list_price, p.is_active
                                            null on null), 'SHA256') erp_row_hash
              from erp.products p
             where l_erp_from is null or p.updated_at > l_erp_from
        ) s
           on (t.product_code = s.product_code)
         when matched then update
              set t.erp_product_id = s.product_id, t.description = s.description,
                  t.category = s.category, t.active_ingredient = s.active_ingredient,
                  t.manufacturer = s.manufacturer, t.pack_size = s.pack_size,
                  t.requires_prescription = s.requires_prescription, t.list_price = s.list_price,
                  t.is_active = s.is_active, t.erp_updated_at = s.updated_at,
                  t.source_system = 'erp', t.source_batch_id = p_run_id, t.load_run_id = p_run_id,
                  t.loaded_at = sys_extract_utc(systimestamp), t.erp_row_hash = s.erp_row_hash
              where t.erp_row_hash <> s.erp_row_hash
         when not matched then insert
              (product_code, erp_product_id, description, category, active_ingredient,
               manufacturer, pack_size, requires_prescription, list_price, is_active,
               erp_updated_at, source_system, source_batch_id, load_run_id, erp_row_hash)
              values (s.product_code, s.product_id, s.description, s.category,
                      s.active_ingredient, s.manufacturer, s.pack_size, s.requires_prescription,
                      s.list_price, s.is_active, s.updated_at, 'erp', p_run_id, p_run_id,
                      s.erp_row_hash);
        x_written := sql%rowcount;

        -- Preço da loja B2B: só complementa produtos que o ERP conhece.
        select count(*), max(raw_id) into l_b2b_read, l_b2b_max
          from hub_raw.b2b_products where raw_id > l_b2b_from;
        x_read := x_read + l_b2b_read;

        merge into stg_products t
        using (
            select x.*, standard_hash(json_array(x.b2b_unit_price null on null), 'SHA256') b2b_row_hash
              from (
                select json_value(r.payload, '$.product_code' returning varchar2(20) error on error) product_code,
                       json_value(r.payload, '$.unit_price_cents' returning number error on error) / 100 b2b_unit_price,
                       json_value(r.payload, '$.updated_at' returning timestamp error on error) b2b_updated_at,
                       r.source_system, r.batch_id,
                       row_number() over (
                           partition by r.source_id
                           order by json_value(r.payload, '$.updated_at' returning timestamp) desc,
                                    r.raw_id desc) rn
                  from hub_raw.b2b_products r
                 where r.raw_id > l_b2b_from
              ) x
             where x.rn = 1
        ) s
           on (t.product_code = s.product_code)
         when matched then update
              set t.b2b_unit_price = s.b2b_unit_price, t.b2b_updated_at = s.b2b_updated_at,
                  t.source_system = s.source_system, t.source_batch_id = s.batch_id,
                  t.load_run_id = p_run_id, t.loaded_at = sys_extract_utc(systimestamp),
                  t.b2b_row_hash = s.b2b_row_hash
              where (t.b2b_updated_at is null or s.b2b_updated_at > t.b2b_updated_at)
                and (t.b2b_row_hash is null or t.b2b_row_hash <> s.b2b_row_hash);
        x_written := x_written + sql%rowcount;

        record_lineage(p_run_id, 'stg_products', 'ERP.PRODUCTS+HUB_RAW.B2B_PRODUCTS');
        if p_from is null then
            save_watermark('erp.products', p_run_id, p_changed_at => l_erp_max);
            save_watermark('hub_raw.b2b_products', p_run_id, p_raw_id => l_b2b_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_PRODUCTS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_products;

    -- ------------------------------------------------------------------ lotes e estoque

    procedure load_lots(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from timestamp(6);
        l_max  timestamp(6);
    begin
        x_rejected := 0;
        if p_from is null then
            l_from := ts_watermark('erp.lots') - c_overlap;
        end if;

        select count(*), max(created_at) into x_read, l_max
          from erp.lots where l_from is null or created_at > l_from;

        merge into stg_lots t
        using (
            select l.lot_id, p.product_code, l.lot_number, l.manufactured_on, l.expires_on,
                   l.created_at,
                   standard_hash(json_array(p.product_code, l.lot_number, l.manufactured_on,
                                            l.expires_on null on null), 'SHA256') row_hash
              from erp.lots l
              join erp.products p on p.product_id = l.product_id
             where l_from is null or l.created_at > l_from
        ) s
           on (t.lot_id = s.lot_id)
         when matched then update
              set t.product_code = s.product_code, t.lot_number = s.lot_number,
                  t.manufactured_on = s.manufactured_on, t.expires_on = s.expires_on,
                  t.source_batch_id = p_run_id, t.load_run_id = p_run_id,
                  t.loaded_at = sys_extract_utc(systimestamp), t.row_hash = s.row_hash
              where t.row_hash <> s.row_hash
         when not matched then insert
              (lot_id, product_code, lot_number, manufactured_on, expires_on, erp_created_at,
               source_system, source_batch_id, load_run_id, row_hash)
              values (s.lot_id, s.product_code, s.lot_number, s.manufactured_on, s.expires_on,
                      s.created_at, 'erp', p_run_id, p_run_id, s.row_hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'stg_lots', 'ERP.LOTS');
        if p_from is null then
            save_watermark('erp.lots', p_run_id, p_changed_at => l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_LOTS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_lots;

    procedure load_stock(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from timestamp(6);
        l_max  timestamp(6);
    begin
        x_rejected := 0;
        if p_from is null then
            l_from := ts_watermark('erp.stock') - c_overlap;
        end if;

        select count(*), max(updated_at) into x_read, l_max
          from erp.stock where l_from is null or updated_at > l_from;

        merge into stg_stock t
        using (
            select w.warehouse_code, s.lot_id, s.qty_on_hand, s.qty_reserved, s.updated_at,
                   standard_hash(json_array(s.qty_on_hand, s.qty_reserved null on null), 'SHA256') row_hash
              from erp.stock s
              join erp.warehouses w on w.warehouse_id = s.warehouse_id
             where l_from is null or s.updated_at > l_from
        ) s
           on (t.warehouse_code = s.warehouse_code and t.lot_id = s.lot_id)
         when matched then update
              set t.qty_on_hand = s.qty_on_hand, t.qty_reserved = s.qty_reserved,
                  t.erp_updated_at = s.updated_at, t.source_batch_id = p_run_id,
                  t.load_run_id = p_run_id, t.loaded_at = sys_extract_utc(systimestamp),
                  t.row_hash = s.row_hash
              where t.row_hash <> s.row_hash
         when not matched then insert
              (warehouse_code, lot_id, qty_on_hand, qty_reserved, erp_updated_at,
               source_system, source_batch_id, load_run_id, row_hash)
              values (s.warehouse_code, s.lot_id, s.qty_on_hand, s.qty_reserved, s.updated_at,
                      'erp', p_run_id, p_run_id, s.row_hash);
        x_written := sql%rowcount;

        record_lineage(p_run_id, 'stg_stock', 'ERP.STOCK');
        if p_from is null then
            save_watermark('erp.stock', p_run_id, p_changed_at => l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_STOCK', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_stock;

    -- ------------------------------------------------------------------ pedidos do ERP

    -- Pedidos alterados (ou com nota alterada) desde a marca, ou, no backfill, os pedidos
    -- com order_date no intervalo. Itens vão junto com o pedido.
    procedure load_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        l_from timestamp(6);
        l_max  timestamp(6);
    begin
        x_rejected := 0;
        if p_from is null then
            l_from := ts_watermark('erp.orders') - c_overlap;
        end if;

        select count(*), max(greatest(o.updated_at, nvl(i.updated_at, o.updated_at)))
          into x_read, l_max
          from erp.orders o
          left join erp.invoices i on i.order_id = o.order_id
         where (p_from is not null and o.order_date between p_from and p_to)
            or (p_from is null and (l_from is null or o.updated_at > l_from or i.updated_at > l_from));

        merge into stg_orders t
        using (
            select x.*,
                   standard_hash(json_array(x.customer_code, x.warehouse_code, x.channel,
                                            x.external_order_ref, x.order_date, x.status,
                                            x.total_amount, x.invoice_number, x.invoiced_at
                                            null on null), 'SHA256') row_hash
              from (
                select o.order_id, c.customer_code, w.warehouse_code, o.channel,
                       o.external_order_ref, o.order_date, o.status, o.total_amount,
                       case when i.status = 'ISSUED' then i.invoice_number end invoice_number,
                       case when i.status = 'ISSUED' then i.issued_at end invoiced_at,
                       o.created_at, o.updated_at
                  from erp.orders o
                  join erp.customers c on c.customer_id = o.customer_id
                  join erp.warehouses w on w.warehouse_id = o.warehouse_id
                  left join erp.invoices i on i.order_id = o.order_id
                 where (p_from is not null and o.order_date between p_from and p_to)
                    or (p_from is null and (l_from is null or o.updated_at > l_from or i.updated_at > l_from))
              ) x
        ) s
           on (t.order_id = s.order_id)
         when matched then update
              set t.customer_code = s.customer_code, t.warehouse_code = s.warehouse_code,
                  t.channel = s.channel, t.external_order_ref = s.external_order_ref,
                  t.order_date = s.order_date, t.status = s.status, t.total_amount = s.total_amount,
                  t.invoice_number = s.invoice_number, t.invoiced_at = s.invoiced_at,
                  t.erp_updated_at = s.updated_at, t.source_batch_id = p_run_id,
                  t.load_run_id = p_run_id, t.loaded_at = sys_extract_utc(systimestamp),
                  t.row_hash = s.row_hash
              where t.row_hash <> s.row_hash
         when not matched then insert
              (order_id, customer_code, warehouse_code, channel, external_order_ref, order_date,
               status, total_amount, invoice_number, invoiced_at, erp_created_at, erp_updated_at,
               source_system, source_batch_id, load_run_id, row_hash)
              values (s.order_id, s.customer_code, s.warehouse_code, s.channel,
                      s.external_order_ref, s.order_date, s.status, s.total_amount,
                      s.invoice_number, s.invoiced_at, s.created_at, s.updated_at, 'erp',
                      p_run_id, p_run_id, s.row_hash);
        x_written := sql%rowcount;

        merge into stg_order_items t
        using (
            select oi.order_id, oi.line_number, p.product_code, oi.quantity, oi.unit_price,
                   oi.line_amount,
                   standard_hash(json_array(p.product_code, oi.quantity, oi.unit_price
                                            null on null), 'SHA256') row_hash
              from erp.order_items oi
              join erp.products p on p.product_id = oi.product_id
             where oi.order_id in (
                   select o.order_id
                     from erp.orders o
                     left join erp.invoices i on i.order_id = o.order_id
                    where (p_from is not null and o.order_date between p_from and p_to)
                       or (p_from is null and (l_from is null or o.updated_at > l_from or i.updated_at > l_from)))
        ) s
           on (t.order_id = s.order_id and t.line_number = s.line_number)
         when matched then update
              set t.product_code = s.product_code, t.quantity = s.quantity,
                  t.unit_price = s.unit_price, t.line_amount = s.line_amount,
                  t.source_batch_id = p_run_id, t.load_run_id = p_run_id,
                  t.loaded_at = sys_extract_utc(systimestamp), t.row_hash = s.row_hash
              where t.row_hash <> s.row_hash
         when not matched then insert
              (order_id, line_number, product_code, quantity, unit_price, line_amount,
               source_system, source_batch_id, load_run_id, row_hash)
              values (s.order_id, s.line_number, s.product_code, s.quantity, s.unit_price,
                      s.line_amount, 'erp', p_run_id, p_run_id, s.row_hash);
        x_written := x_written + sql%rowcount;

        record_lineage(p_run_id, 'stg_orders', 'ERP.ORDERS');
        record_lineage(p_run_id, 'stg_order_items', 'ERP.ORDER_ITEMS');
        if p_from is null then
            save_watermark('erp.orders', p_run_id, p_changed_at => l_max);
        end if;
        finish(p_commit);
    exception
        when others then
            fail('LOAD_ORDERS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_orders;

    -- ------------------------------------------------------------------ JSON da raw em lote
    -- Os três abaixo leem a raw em blocos de c_batch_size (BULK COLLECT ... LIMIT) e gravam
    -- com FORALL ... SAVE EXCEPTIONS: uma linha inválida vai para stg_rejects e o resto do
    -- bloco segue. Commit e marca por bloco, então uma falha no meio recomeça do último
    -- bloco confirmado.
    -- Detalhe: SAVE EXCEPTIONS só captura erros da gravação (DML), não da leitura. Por isso
    -- as conversões usam "null on error" / "default null on conversion error": um campo
    -- inválido ou ausente vira nulo, e a restrição NOT NULL da coluna rejeita a linha
    -- (ORA-01400, que diz qual coluna).

    procedure load_b2b_orders(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        cursor c_raw(p_min_id number) is
            select raw_id from hub_raw.b2b_orders
             where (p_from is null and raw_id > p_min_id)
                or (p_from is not null and source_updated_at >= p_from and source_updated_at < p_to + 1)
             order by raw_id;
        l_ids t_ids;
    begin
        x_read := 0; x_written := 0; x_rejected := 0;
        open c_raw(raw_watermark('hub_raw.b2b_orders'));
        loop
            fetch c_raw bulk collect into l_ids limit c_batch_size;
            exit when l_ids.count = 0;
            x_read := x_read + l_ids.count;
            begin
                forall i in 1 .. l_ids.count save exceptions
                    merge into stg_b2b_orders t
                    using (
                        select x.*,
                               standard_hash(json_array(x.customer_code, x.status, x.payment_method,
                                                        x.total_amount, x.item_count, x.created_at
                                                        null on null), 'SHA256') row_hash
                          from (
                            select json_value(r.payload, '$.order_id' returning varchar2(40)) order_ref,
                                   json_value(r.payload, '$.customer_code' returning varchar2(20)) customer_code,
                                   json_value(r.payload, '$.status' returning varchar2(10)) status,
                                   json_value(r.payload, '$.payment_method' returning varchar2(10)) payment_method,
                                   json_value(r.payload, '$.total_amount_cents' returning number) / 100 total_amount,
                                   json_value(r.payload, '$.items.size()' returning number) item_count,
                                   json_value(r.payload, '$.created_at' returning timestamp) created_at,
                                   json_value(r.payload, '$.updated_at' returning timestamp) source_updated_at,
                                   r.raw_id, r.source_system, r.batch_id
                              from hub_raw.b2b_orders r
                             where r.raw_id = l_ids(i)
                          ) x
                    ) s
                       on (t.order_ref = s.order_ref)
                     when matched then update
                          set t.customer_code = s.customer_code, t.status = s.status,
                              t.payment_method = s.payment_method, t.total_amount = s.total_amount,
                              t.item_count = s.item_count, t.created_at = s.created_at,
                              t.source_updated_at = s.source_updated_at, t.source_raw_id = s.raw_id,
                              t.source_system = s.source_system, t.source_batch_id = s.batch_id,
                              t.load_run_id = p_run_id, t.loaded_at = sys_extract_utc(systimestamp),
                              t.row_hash = s.row_hash
                          where s.source_updated_at > t.source_updated_at
                            and t.row_hash <> s.row_hash
                     when not matched then insert
                          (order_ref, customer_code, status, payment_method, total_amount,
                           item_count, created_at, source_updated_at, source_raw_id,
                           source_system, source_batch_id, load_run_id, row_hash)
                          values (s.order_ref, s.customer_code, s.status, s.payment_method,
                                  s.total_amount, s.item_count, s.created_at, s.source_updated_at,
                                  s.raw_id, s.source_system, s.batch_id, p_run_id, s.row_hash);
                x_written := x_written + sql%rowcount;
            exception
                when e_bulk_errors then
                    x_written := x_written + sql%rowcount;
                    save_rejects(p_run_id, 'HUB_RAW.B2B_ORDERS', l_ids, x_rejected);
            end;
            if p_from is null then
                save_watermark('hub_raw.b2b_orders', p_run_id, p_raw_id => l_ids(l_ids.count));
            end if;
            finish(p_commit);
        end loop;
        close c_raw;

        record_lineage(p_run_id, 'stg_b2b_orders', 'HUB_RAW.B2B_ORDERS');
        finish(p_commit);
    exception
        when others then
            if c_raw%isopen then
                close c_raw;
            end if;
            fail('LOAD_B2B_ORDERS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_b2b_orders;

    -- A API devolve o pagamento completo; o webhook traz só status, valor e método, e o
    -- momento do evento fica em raw.source_updated_at. O que o webhook não traz mantém o
    -- valor já gravado. Versão mais antiga (evento fora de ordem) não sobrescreve.
    procedure load_payments(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        cursor c_raw(p_min_id number) is
            select raw_id from hub_raw.payments
             where (p_from is null and raw_id > p_min_id)
                or (p_from is not null and source_updated_at >= p_from and source_updated_at < p_to + 1)
             order by raw_id;
        l_ids t_ids;
    begin
        x_read := 0; x_written := 0; x_rejected := 0;
        open c_raw(raw_watermark('hub_raw.payments'));
        loop
            fetch c_raw bulk collect into l_ids limit c_batch_size;
            exit when l_ids.count = 0;
            x_read := x_read + l_ids.count;
            begin
                forall i in 1 .. l_ids.count save exceptions
                    merge into stg_payments t
                    using (
                        select x.*,
                               standard_hash(json_array(x.order_ref, x.amount, x.method, x.status,
                                                        x.created_at, x.approved_at, x.declined_at,
                                                        x.refunded_at null on null), 'SHA256') row_hash
                          from (
                            select p.payment_id, p.order_ref, p.amount, p.method, p.status,
                                   coalesce(p.created_at, p.version_at) created_at,
                                   coalesce(p.approved_at, case when p.status = 'APPROVED' then p.version_at end) approved_at,
                                   coalesce(p.declined_at, case when p.status = 'DECLINED' then p.version_at end) declined_at,
                                   coalesce(p.refunded_at, case when p.status = 'REFUNDED' then p.version_at end) refunded_at,
                                   p.created_at payload_created_at,
                                   p.version_at source_updated_at, p.raw_id, p.source_system, p.batch_id
                              from (
                                select json_value(r.payload, '$.payment_id' returning varchar2(40)) payment_id,
                                       json_value(r.payload, '$.order_ref' returning varchar2(40)) order_ref,
                                       json_value(r.payload, '$.amount_cents' returning number) / 100 amount,
                                       json_value(r.payload, '$.method' returning varchar2(10)) method,
                                       upper(json_value(r.payload, '$.status' returning varchar2(10))) status,
                                       json_value(r.payload, '$.created_at' returning timestamp) created_at,
                                       json_value(r.payload, '$.events[*]?(@.event_type == "payment.approved").occurred_at'
                                                  returning timestamp) approved_at,
                                       json_value(r.payload, '$.events[*]?(@.event_type == "payment.declined").occurred_at'
                                                  returning timestamp) declined_at,
                                       json_value(r.payload, '$.events[*]?(@.event_type == "payment.refunded").occurred_at'
                                                  returning timestamp) refunded_at,
                                       coalesce(json_value(r.payload, '$.updated_at' returning timestamp),
                                                r.source_updated_at) version_at,
                                       r.raw_id, r.source_system, r.batch_id
                                  from hub_raw.payments r
                                 where r.raw_id = l_ids(i)
                              ) p
                          ) x
                    ) s
                       on (t.payment_id = s.payment_id)
                     when matched then update
                          set t.order_ref = s.order_ref, t.amount = s.amount, t.method = s.method,
                              t.status = s.status,
                              t.created_at = case when s.payload_created_at is null then t.created_at
                                                  else s.created_at end,
                              t.approved_at = coalesce(s.approved_at, t.approved_at),
                              t.declined_at = coalesce(s.declined_at, t.declined_at),
                              t.refunded_at = coalesce(s.refunded_at, t.refunded_at),
                              t.source_updated_at = s.source_updated_at,
                              t.source_raw_id = s.raw_id, t.source_system = s.source_system,
                              t.source_batch_id = s.batch_id, t.load_run_id = p_run_id,
                              t.loaded_at = sys_extract_utc(systimestamp), t.row_hash = s.row_hash
                          where s.source_updated_at > t.source_updated_at
                            and t.row_hash <> s.row_hash
                     when not matched then insert
                          (payment_id, order_ref, amount, method, status, created_at, approved_at,
                           declined_at, refunded_at, source_updated_at, source_raw_id,
                           source_system, source_batch_id, load_run_id, row_hash)
                          values (s.payment_id, s.order_ref, s.amount, s.method, s.status,
                                  s.created_at, s.approved_at, s.declined_at, s.refunded_at,
                                  s.source_updated_at, s.raw_id, s.source_system, s.batch_id,
                                  p_run_id, s.row_hash);
                x_written := x_written + sql%rowcount;
            exception
                when e_bulk_errors then
                    x_written := x_written + sql%rowcount;
                    save_rejects(p_run_id, 'HUB_RAW.PAYMENTS', l_ids, x_rejected);
            end;
            if p_from is null then
                save_watermark('hub_raw.payments', p_run_id, p_raw_id => l_ids(l_ids.count));
            end if;
            finish(p_commit);
        end loop;
        close c_raw;

        record_lineage(p_run_id, 'stg_payments', 'HUB_RAW.PAYMENTS');
        finish(p_commit);
    exception
        when others then
            if c_raw%isopen then
                close c_raw;
            end if;
            fail('LOAD_PAYMENTS', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_payments;

    -- O CSV do fornecedor chega em texto no formato brasileiro (1.234,56 e DD/MM/AAAA).
    -- O separador de milhar é removido antes, porque a máscara com G exige os grupos.
    procedure load_supplier_prices(
        p_run_id in varchar2, p_from in date default null, p_to in date default null,
        p_commit in boolean default true,
        x_read out number, x_written out number, x_rejected out number
    ) is
        cursor c_raw(p_min_id number) is
            select raw_id from hub_raw.supplier_prices
             where (p_from is null and raw_id > p_min_id)
                or (p_from is not null and ingested_at >= p_from and ingested_at < p_to + 1)
             order by raw_id;
        l_ids t_ids;
    begin
        x_read := 0; x_written := 0; x_rejected := 0;
        open c_raw(raw_watermark('hub_raw.supplier_prices'));
        loop
            fetch c_raw bulk collect into l_ids limit c_batch_size;
            exit when l_ids.count = 0;
            x_read := x_read + l_ids.count;
            begin
                forall i in 1 .. l_ids.count save exceptions
                    merge into stg_supplier_prices t
                    using (
                        select x.*,
                               standard_hash(json_array(x.supplier_code, x.unit_price, x.qty_available,
                                                        x.expires_on null on null), 'SHA256') row_hash
                          from (
                            select json_value(r.payload, '$.codigo_produto' returning varchar2(20)) product_code,
                                   json_value(r.payload, '$.lote' returning varchar2(30)) lot_number,
                                   to_date(json_value(r.payload, '$.data_referencia') default null on conversion error, 'DD/MM/YYYY') reference_date,
                                   json_value(r.payload, '$.codigo_fornecedor' returning varchar2(20)) supplier_code,
                                   to_number(replace(json_value(r.payload, '$.preco_unitario'), '.', '')
                                             default null on conversion error,
                                             'FM999999999990D9999', 'nls_numeric_characters='',.''') unit_price,
                                   to_number(replace(json_value(r.payload, '$.quantidade_disponivel'), '.', '')
                                             default null on conversion error) qty_available,
                                   to_date(json_value(r.payload, '$.validade') default null on conversion error, 'DD/MM/YYYY') expires_on,
                                   json_value(r.payload, '$._arquivo' returning varchar2(200)) file_name,
                                   json_value(r.payload, '$._linha' returning number) file_line,
                                   r.raw_id, r.source_system, r.batch_id
                              from hub_raw.supplier_prices r
                             where r.raw_id = l_ids(i)
                          ) x
                    ) s
                       on (t.product_code = s.product_code and t.lot_number = s.lot_number
                           and t.reference_date = s.reference_date)
                     when matched then update
                          set t.supplier_code = s.supplier_code, t.unit_price = s.unit_price,
                              t.qty_available = s.qty_available, t.expires_on = s.expires_on,
                              t.file_name = s.file_name, t.file_line = s.file_line,
                              t.source_raw_id = s.raw_id, t.source_system = s.source_system,
                              t.source_batch_id = s.batch_id, t.load_run_id = p_run_id,
                              t.loaded_at = sys_extract_utc(systimestamp), t.row_hash = s.row_hash
                          where s.raw_id > t.source_raw_id and t.row_hash <> s.row_hash
                     when not matched then insert
                          (product_code, lot_number, reference_date, supplier_code, unit_price,
                           qty_available, expires_on, file_name, file_line, source_raw_id,
                           source_system, source_batch_id, load_run_id, row_hash)
                          values (s.product_code, s.lot_number, s.reference_date, s.supplier_code,
                                  s.unit_price, s.qty_available, s.expires_on, s.file_name,
                                  s.file_line, s.raw_id, s.source_system, s.batch_id, p_run_id,
                                  s.row_hash);
                x_written := x_written + sql%rowcount;
            exception
                when e_bulk_errors then
                    x_written := x_written + sql%rowcount;
                    save_rejects(p_run_id, 'HUB_RAW.SUPPLIER_PRICES', l_ids, x_rejected);
            end;
            if p_from is null then
                save_watermark('hub_raw.supplier_prices', p_run_id, p_raw_id => l_ids(l_ids.count));
            end if;
            finish(p_commit);
        end loop;
        close c_raw;

        record_lineage(p_run_id, 'stg_supplier_prices', 'HUB_RAW.SUPPLIER_PRICES');
        finish(p_commit);
    exception
        when others then
            if c_raw%isopen then
                close c_raw;
            end if;
            fail('LOAD_SUPPLIER_PRICES', p_run_id, p_from, p_to, p_commit);
            raise;
    end load_supplier_prices;

end pkg_load_stg;
/
