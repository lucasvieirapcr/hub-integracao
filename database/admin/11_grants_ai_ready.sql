-- Depois de criar as visões: leitura para hub_ai_reader e para o hub_int (testes e CLI).
begin
    for v in (select view_name from dba_views where owner = 'HUB_AI_READY') loop
        execute immediate 'grant select on hub_ai_ready.' || v.view_name || ' to hub_ai_reader';
        execute immediate 'grant select on hub_ai_ready.' || v.view_name || ' to hub_int';
    end loop;
end;
/
grant execute on hub_ai_ready.pkg_ai_search to hub_ai_reader;
grant execute on hub_ai_ready.pkg_ai_search to hub_int;
grant select on hub_ai_ready.product_embeddings to hub_int;
