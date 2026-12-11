-- Cliente da stg já no formato da dim_customer, com o hash dos atributos rastreados
-- (SCD tipo 2) e o momento da mudança. Usada pelas três etapas da carga da dimensão.
create or replace view v_customer_source as
select c.customer_code, c.legal_name, c.trade_name, c.customer_type, c.segment,
       c.city_ibge_code, m.name city_name, c.state, c.price_table_name, c.warehouse_code,
       c.is_active, c.is_erp_customer, c.contact_name, c.email, c.phone,
       standard_hash(json_array(c.legal_name, c.trade_name, c.customer_type, c.segment,
                                c.city_ibge_code, c.state, c.price_table_name, c.warehouse_code,
                                c.is_active, c.is_erp_customer null on null), 'SHA256') scd_hash,
       greatest(nvl(c.erp_updated_at, timestamp '1900-01-01 00:00:00'),
                nvl(c.crm_updated_at, timestamp '1900-01-01 00:00:00')) changed_at,
       c.source_system, c.source_batch_id, c.loaded_at,
       -- SCN da última mudança no cliente ou no município (marca d'água da carga)
       greatest(c.ora_rowscn, nvl(m.ora_rowscn, 0)) row_scn
  from hub_stg.stg_customers c
  left join hub_stg.stg_municipalities m on m.ibge_code = c.city_ibge_code;
