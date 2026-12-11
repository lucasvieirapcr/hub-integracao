-- Versões da carga de itens de pedido no dw, da mais ingênua à otimizada (docs/otimizacao.md).
-- Cada versão muda uma coisa em relação à anterior; todas terminam com o mesmo conteúdo.

create or replace package pkg_bench authid definer as

    -- Prepara o estado "fim do dia anterior": fct_baseline a partir da origem atual e as
    -- marcas d'água (maior updated_at e SCN atual). Chamada antes de aplicar o dia novo.
    procedure snapshot_baseline;

    -- Volta o dw e as marcas d'água para o estado do fim do dia anterior (não é medido).
    procedure reset_fct;

    -- Cria ou remove os índices que as versões ingênuas não têm.
    procedure set_indexes(p_enabled in boolean);

    -- V0: recarga completa, linha a linha, consultas por linha nas dimensões, commit por linha.
    -- p_time_limit (segundos) interrompe o loop; o medidor projeta a duração total.
    procedure v0_naive(p_time_limit in number, x_delete_seconds out number,
                       x_written out number);

    -- V1: recarga completa em lote (BULK COLLECT + FORALL), um commit no fim.
    procedure v1_bulk(x_written out number);

    -- V2: uma instrução MERGE; só grava o que mudou (hash da linha).
    procedure v2_merge(x_written out number);

    -- V3: incremental, mas com função na coluna filtrada e sem os índices.
    procedure v3_incremental_trunc(x_read out number, x_written out number);

    -- V4: mesmo filtro da V3 sem função na coluna, com os índices certos.
    procedure v4_incremental_indexed(x_read out number, x_written out number);

    -- V4b: incremental pelo ORA_ROWSCN, como o pipeline real (ADR 0015).
    procedure v4b_incremental_rowscn(x_read out number, x_written out number);

    -- Reprocessamento de um mês: tabela comum (delete + insert) contra particionada
    -- (truncate da partição + insert direto).
    procedure month_heap(p_month in date, x_written out number);
    procedure month_partitioned(p_month in date, x_written out number);

    -- Copia o estado atual de fct_order_lines para a tabela particionada.
    procedure load_partitioned;

end pkg_bench;
/

create or replace package body pkg_bench as

    c_batch constant pls_integer := 10000;
    e_no_partition exception;
    pragma exception_init(e_no_partition, -2149);

    type t_index is record (name varchar2(30), ddl varchar2(300));
    type t_indexes is table of t_index;

    function index_list return t_indexes is
    begin
        return t_indexes(
            t_index('UX_DIM_CUSTOMER_ID', 'create unique index ux_dim_customer_id on dim_customer (customer_id)'),
            t_index('UX_DIM_PRODUCT_ID', 'create unique index ux_dim_product_id on dim_product (product_id)'),
            t_index('UX_DIM_DATE_FULL', 'create unique index ux_dim_date_full on dim_date (full_date)'),
            t_index('UX_SRC_ORDERS', 'create unique index ux_src_orders on src_orders (order_id)'),
            t_index('IX_SRC_ORDERS_UPDATED', 'create index ix_src_orders_updated on src_orders (updated_at)'),
            t_index('UX_SRC_ITEMS', 'create unique index ux_src_items on src_order_items (order_id, line_number)'),
            t_index('UX_FCT_LINES', 'create unique index ux_fct_lines on fct_order_lines (order_id, line_number)'),
            t_index('IX_FCT_LINES_DATE', 'create index ix_fct_lines_date on fct_order_lines (order_date)')
        );
    end index_list;

    procedure set_state(p_name in varchar2, p_num in number, p_ts in timestamp) is
    begin
        merge into bench_state t
        using (select p_name name from dual) s
        on (t.name = s.name)
        when matched then update set t.num_value = p_num, t.ts_value = p_ts
        when not matched then insert (name, num_value, ts_value) values (p_name, p_num, p_ts);
    end set_state;

    procedure snapshot_baseline is
        l_ts timestamp(6);
    begin
        execute immediate 'truncate table fct_baseline';
        insert /*+ append */ into fct_baseline
        select * from v_fct_source;
        commit;
        select max(updated_at) into l_ts from src_orders;
        set_state('BASE_TS', null, l_ts);
        set_state('BASE_SCN', dbms_flashback.get_system_change_number, null);
        commit;
    end snapshot_baseline;

    procedure reset_fct is
    begin
        execute immediate 'truncate table fct_order_lines';
        insert /*+ append */ into fct_order_lines
        select * from fct_baseline;
        commit;
        for b in (select name, num_value, ts_value from bench_state
                   where name in ('BASE_TS', 'BASE_SCN')) loop
            set_state(replace(b.name, 'BASE_', 'WM_'), b.num_value, b.ts_value);
        end loop;
        commit;
    end reset_fct;

    procedure set_indexes(p_enabled in boolean) is
        l_list   t_indexes := index_list;
        l_exists pls_integer;
    begin
        for i in 1 .. l_list.count loop
            select count(*) into l_exists from user_indexes where index_name = l_list(i).name;
            if p_enabled and l_exists = 0 then
                execute immediate l_list(i).ddl;
            elsif not p_enabled and l_exists = 1 then
                execute immediate 'drop index ' || l_list(i).name;
            end if;
        end loop;
        dbms_stats.gather_schema_stats(user, cascade => true);
    end set_indexes;

    -- ------------------------------------------------------------------ V0

    procedure v0_naive(p_time_limit in number, x_delete_seconds out number,
                       x_written out number) is
        l_start       pls_integer := dbms_utility.get_time;
        l_customer_sk number;
        l_product_sk  number;
        l_date_key    number;
    begin
        x_written := 0;
        delete from fct_order_lines;
        commit;
        x_delete_seconds := (dbms_utility.get_time - l_start) / 100;
        l_start := dbms_utility.get_time;

        for r in (select o.order_id, o.customer_id, o.order_date, o.status,
                         i.line_number, i.product_id, i.quantity, i.unit_price
                    from src_orders o
                    join src_order_items i on i.order_id = o.order_id)
        loop
            select customer_sk into l_customer_sk from dim_customer where customer_id = r.customer_id;
            select product_sk into l_product_sk from dim_product where product_id = r.product_id;
            -- função na coluna da tabela: impede índice em full_date
            select date_key into l_date_key from dim_date where trunc(full_date) = trunc(r.order_date);

            insert into fct_order_lines
                (order_id, line_number, order_date, date_key, customer_sk, product_sk, status,
                 quantity, unit_price, amount, row_hash)
            values
                (r.order_id, r.line_number, r.order_date, l_date_key, l_customer_sk, l_product_sk,
                 r.status, r.quantity, r.unit_price, r.quantity * r.unit_price,
                 standard_hash(r.status || '|' || r.quantity || '|' || r.unit_price || '|'
                               || l_customer_sk || '|' || l_product_sk || '|' || l_date_key, 'SHA256'));
            commit;
            x_written := x_written + 1;

            exit when p_time_limit is not null and mod(x_written, 500) = 0
                  and (dbms_utility.get_time - l_start) / 100 >= p_time_limit;
        end loop;
    end v0_naive;

    -- ------------------------------------------------------------------ V1

    procedure v1_bulk(x_written out number) is
        cursor c_source is select /*+ bench_v1 */ * from v_fct_source;
        type t_rows is table of c_source%rowtype;
        l_rows t_rows;
    begin
        x_written := 0;
        delete from fct_order_lines;
        open c_source;
        loop
            fetch c_source bulk collect into l_rows limit c_batch;
            forall i in 1 .. l_rows.count
                insert into fct_order_lines values l_rows(i);
            x_written := x_written + l_rows.count;
            exit when c_source%notfound;
        end loop;
        close c_source;
        commit;
    end v1_bulk;

    -- ------------------------------------------------------------------ V2

    procedure v2_merge(x_written out number) is
    begin
        merge /*+ bench_v2 */ into fct_order_lines t
        using v_fct_source s
        on (t.order_id = s.order_id and t.line_number = s.line_number)
        when matched then update
            set t.order_date = s.order_date, t.date_key = s.date_key,
                t.customer_sk = s.customer_sk, t.product_sk = s.product_sk, t.status = s.status,
                t.quantity = s.quantity, t.unit_price = s.unit_price, t.amount = s.amount,
                t.row_hash = s.row_hash
            where t.row_hash <> s.row_hash
        when not matched then insert
            (order_id, line_number, order_date, date_key, customer_sk, product_sk, status,
             quantity, unit_price, amount, row_hash)
        values
            (s.order_id, s.line_number, s.order_date, s.date_key, s.customer_sk, s.product_sk,
             s.status, s.quantity, s.unit_price, s.amount, s.row_hash);
        x_written := sql%rowcount;
        commit;
    end v2_merge;

    -- ------------------------------------------------------------------ V3, V4, V4b

    -- MERGE só dos pedidos que estão em bench_changed_orders.
    function merge_changed return number is
    begin
        merge /*+ bench_incremental */ into fct_order_lines t
        using (select s.*
                 from v_fct_source s
                 join bench_changed_orders c on c.order_id = s.order_id) s
        on (t.order_id = s.order_id and t.line_number = s.line_number)
        when matched then update
            set t.order_date = s.order_date, t.date_key = s.date_key,
                t.customer_sk = s.customer_sk, t.product_sk = s.product_sk, t.status = s.status,
                t.quantity = s.quantity, t.unit_price = s.unit_price, t.amount = s.amount,
                t.row_hash = s.row_hash
            where t.row_hash <> s.row_hash
        when not matched then insert
            (order_id, line_number, order_date, date_key, customer_sk, product_sk, status,
             quantity, unit_price, amount, row_hash)
        values
            (s.order_id, s.line_number, s.order_date, s.date_key, s.customer_sk, s.product_sk,
             s.status, s.quantity, s.unit_price, s.amount, s.row_hash);
        return sql%rowcount;
    end merge_changed;

    procedure v3_incremental_trunc(x_read out number, x_written out number) is
        l_wm timestamp(6);
        l_max timestamp(6);
    begin
        select ts_value into l_wm from bench_state where name = 'WM_TS';
        -- trunc() na coluna: relê o dia inteiro da marca e não usa índice em updated_at
        insert /*+ bench_v3 */ into bench_changed_orders
        select order_id from src_orders where trunc(updated_at) >= trunc(l_wm);
        x_read := sql%rowcount;
        x_written := merge_changed;
        select max(o.updated_at) into l_max
          from src_orders o join bench_changed_orders c on c.order_id = o.order_id;
        set_state('WM_TS', null, greatest(l_wm, nvl(l_max, l_wm)));
        commit;
    end v3_incremental_trunc;

    procedure v4_incremental_indexed(x_read out number, x_written out number) is
        l_wm timestamp(6);
        l_max timestamp(6);
    begin
        select ts_value into l_wm from bench_state where name = 'WM_TS';
        insert /*+ bench_v4 */ into bench_changed_orders
        -- relê desde o início do dia da marca, como a V3, mas com trunc() na variável:
        -- a coluna fica livre e o índice serve. "> l_wm" perderia pedidos com horário
        -- anterior à marca (ADR 0015)
        select order_id from src_orders where updated_at >= trunc(l_wm);
        x_read := sql%rowcount;
        x_written := merge_changed;
        select max(o.updated_at) into l_max
          from src_orders o join bench_changed_orders c on c.order_id = o.order_id;
        set_state('WM_TS', null, greatest(l_wm, nvl(l_max, l_wm)));
        commit;
    end v4_incremental_indexed;

    procedure v4b_incremental_rowscn(x_read out number, x_written out number) is
        l_wm  number;
        l_max number;
    begin
        select num_value into l_wm from bench_state where name = 'WM_SCN';
        -- pseudocoluna: não tem índice, então é sempre leitura completa de src_orders
        insert /*+ bench_v4b */ into bench_changed_orders
        select order_id from src_orders where ora_rowscn > l_wm;
        x_read := sql%rowcount;
        x_written := merge_changed;
        select max(o.ora_rowscn) into l_max
          from src_orders o join bench_changed_orders c on c.order_id = o.order_id;
        set_state('WM_SCN', greatest(l_wm, nvl(l_max, l_wm)), null);
        commit;
    end v4b_incremental_rowscn;

    -- ------------------------------------------------------------------ mês

    procedure month_heap(p_month in date, x_written out number) is
        l_from date := trunc(p_month, 'MM');
        l_to   date := add_months(trunc(p_month, 'MM'), 1);
    begin
        delete /*+ bench_month_heap */ from fct_order_lines
         where order_date >= l_from and order_date < l_to;
        insert into fct_order_lines
        select * from v_fct_source where order_date >= l_from and order_date < l_to;
        x_written := sql%rowcount;
        commit;
    end month_heap;

    procedure month_partitioned(p_month in date, x_written out number) is
        l_from date := trunc(p_month, 'MM');
        l_to   date := add_months(trunc(p_month, 'MM'), 1);
    begin
        -- truncate de uma partição: apaga o mês sem gerar undo linha a linha
        begin
            execute immediate 'alter table fct_order_lines_part truncate partition for (date '''
                || to_char(l_from, 'YYYY-MM-DD') || ''') update indexes';
        exception
            when e_no_partition then
                null;  -- mês ainda sem partição: nada a apagar
        end;
        insert /*+ append bench_month_part */ into fct_order_lines_part
        select * from v_fct_source where order_date >= l_from and order_date < l_to;
        x_written := sql%rowcount;
        commit;
    end month_partitioned;

    procedure load_partitioned is
    begin
        execute immediate 'truncate table fct_order_lines_part';
        insert /*+ append */ into fct_order_lines_part
        select * from fct_order_lines;
        commit;
        dbms_stats.gather_table_stats(user, 'FCT_ORDER_LINES_PART');
    end load_partitioned;

end pkg_bench;
/
