-- Depois de criados os packages: hub_int executa as cargas e as regras de qualidade.
grant execute on hub_stg.pkg_load_stg to hub_int;
grant execute on hub_dw.pkg_load_dw to hub_int;
grant execute on hub_ops.pkg_data_quality to hub_int;
