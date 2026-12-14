-- Busca por similaridade nas descrições de produtos (tipo VECTOR do Oracle 23ai/26ai).
-- O embedding é calculado dentro do banco por um modelo ONNX carregado com
-- dbms_vector.load_onnx_model (make ai-model). 384 dimensões = all-MiniLM-L12-v2.

-- Glossário das categorias em linguagem simples. Entra no texto do vetor para a busca
-- entender "pressão alta" mesmo que a descrição do produto só diga "Losartana 50mg".
create table if not exists category_glossary (
    category           varchar2(40)   not null,
    label              varchar2(60)   not null,
    plain_description  varchar2(300)  not null,
    constraint pk_category_glossary primary key (category)
);

comment on table category_glossary is 'Categorias de produto explicadas em linguagem simples (usadas na busca).';
comment on column category_glossary.category is 'Código da categoria no ERP.';
comment on column category_glossary.label is 'Nome da categoria para exibir.';
comment on column category_glossary.plain_description is 'Para que servem os produtos da categoria, em palavras do dia a dia.';

merge into category_glossary t
using (
        select 'ANALGESICO' category, 'Analgésico' label, 'alívio de dor e febre, dor de cabeça, dor no corpo' plain_description from dual union all
        select 'ANTIBIOTICO' category, 'Antibiótico' label, 'tratamento de infecção bacteriana' plain_description from dual union all
        select 'ANTI_HIPERTENSIVO' category, 'Anti-hipertensivo' label, 'controle da pressão alta (hipertensão arterial) e do coração' plain_description from dual union all
        select 'ANTI_INFLAMATORIO' category, 'Anti-inflamatório' label, 'inflamação, dor e inchaço, dor muscular e nas articulações' plain_description from dual union all
        select 'ANTIALERGICO' category, 'Antialérgico' label, 'alergia, rinite, coceira e urticária' plain_description from dual union all
        select 'ANSIOLITICO' category, 'Ansiolítico' label, 'ansiedade, insônia e agitação' plain_description from dual union all
        select 'ANTIULCEROSO' category, 'Antiulceroso' label, 'azia, gastrite, refluxo e úlcera no estômago' plain_description from dual union all
        select 'HORMONIO' category, 'Hormônio' label, 'reposição hormonal, tireoide e anticoncepcional' plain_description from dual union all
        select 'HIPOLIPEMIANTE' category, 'Hipolipemiante' label, 'colesterol alto e triglicerídeos' plain_description from dual union all
        select 'ANTIDIABETICO' category, 'Antidiabético' label, 'diabetes e controle do açúcar no sangue (glicose)' plain_description from dual union all
        select 'ANTIDEPRESSIVO' category, 'Antidepressivo' label, 'depressão e transtornos de humor' plain_description from dual union all
        select 'HIGIENE' category, 'Higiene' label, 'limpeza, antissepsia e cuidado pessoal' plain_description from dual union all
        select 'BRONCODILATADOR' category, 'Broncodilatador' label, 'asma, bronquite e falta de ar' plain_description from dual union all
        select 'SOLUCAO_PARENTERAL' category, 'Solução parenteral' label, 'soro e hidratação na veia, uso hospitalar' plain_description from dual union all
        select 'DIURETICO' category, 'Diurético' label, 'retenção de líquido, inchaço e pressão alta' plain_description from dual union all
        select 'ANTICOAGULANTE' category, 'Anticoagulante' label, 'prevenção de trombose e coágulos no sangue' plain_description from dual union all
        select 'MATERIAL_HOSPITALAR' category, 'Material hospitalar' label, 'seringas, luvas, máscaras e curativos para procedimentos' plain_description from dual union all
        select 'SUPLEMENTO' category, 'Suplemento' label, 'vitaminas e minerais para reposição nutricional' plain_description from dual union all
        select 'CORTICOIDE' category, 'Corticoide' label, 'inflamação intensa, alergia grave e doenças autoimunes' plain_description from dual
) s
on (t.category = s.category)
when matched then update set t.label = s.label, t.plain_description = s.plain_description
     where t.label <> s.label or t.plain_description <> s.plain_description
when not matched then insert (category, label, plain_description)
     values (s.category, s.label, s.plain_description);
commit;

create table if not exists product_embeddings (
    product_code    varchar2(20)   not null,
    model_name      varchar2(128)  not null,
    source_text     varchar2(1000) not null,
    source_hash     raw(32)        not null,
    embedding       vector(384, float32) not null,
    embedded_at     timestamp(6)   default sys_extract_utc(systimestamp) not null,
    constraint pk_product_embeddings primary key (product_code)
);

comment on table product_embeddings is 'Embedding da descrição de cada produto, para busca por similaridade.';
comment on column product_embeddings.product_code is 'Código do produto.';
comment on column product_embeddings.model_name is 'Modelo que gerou o vetor.';
comment on column product_embeddings.source_text is 'Texto que virou vetor (descrição, princípio ativo, categoria e para que serve).';
comment on column product_embeddings.source_hash is 'Hash do texto; só recalcula o vetor quando o texto muda.';
comment on column product_embeddings.embedding is 'Vetor de 384 dimensões.';
comment on column product_embeddings.embedded_at is 'Quando o vetor foi calculado.';

-- Índice vetorial IVF (vizinhos agrupados em partições, em disco). O HNSW, em memória,
-- exige reservar vector_memory_size no SGA, que o Oracle Free não tem de sobra (ADR 0026).
-- Com poucos milhares de produtos a busca exata já é rápida; o índice mostra o caminho
-- para quando houver volume.
create vector index if not exists ix_product_embeddings_ivf on product_embeddings (embedding)
    organization neighbor partitions distance cosine with target accuracy 95;

create or replace package pkg_ai_search authid definer as
    -- Texto do produto que vira vetor.
    function product_text(p_description in varchar2, p_active_ingredient in varchar2,
                          p_category in varchar2, p_use in varchar2) return varchar2 deterministic;

    -- Calcula os vetores que faltam ou cujo texto mudou; apaga os de produtos que sumiram.
    -- Rodar de novo sem mudança no catálogo não grava nada.
    procedure refresh_embeddings(p_model in varchar2, x_written out number, x_deleted out number);

    -- Produtos mais parecidos com o texto, do mais para o menos parecido.
    function similar_products(p_text in varchar2, p_model in varchar2, p_top in number default 5)
        return sys_refcursor;
end pkg_ai_search;
/

create or replace package body pkg_ai_search as
    function product_text(p_description in varchar2, p_active_ingredient in varchar2,
                          p_category in varchar2, p_use in varchar2) return varchar2 deterministic is
    begin
        return p_description || '. Princípio ativo: ' || p_active_ingredient
               || '. ' || p_category || nvl2(p_use, ': ' || p_use, '') || '.';
    end product_text;

    procedure refresh_embeddings(p_model in varchar2, x_written out number, x_deleted out number) is
        -- O nome do modelo entra no SQL como identificador, não como bind.
        l_model varchar2(130) := dbms_assert.simple_sql_name(p_model);
    begin
        execute immediate q'[
            merge into product_embeddings t
            using (
                select product_code, txt, standard_hash(txt, 'SHA256') h
                  from (select p.product_code,
                               pkg_ai_search.product_text(p.description, p.active_ingredient,
                                   nvl(g.label, p.category), g.plain_description) txt
                          from v_products p
                          left join category_glossary g on g.category = p.category)
            ) s
            on (t.product_code = s.product_code)
            when matched then update
                 set t.source_text = s.txt, t.source_hash = s.h, t.model_name = :m1,
                     t.embedding = vector_embedding(]' || l_model || q'[ using s.txt as data),
                     t.embedded_at = sys_extract_utc(systimestamp)
               where t.source_hash <> s.h or t.model_name <> :m2
            when not matched then insert
                 (product_code, model_name, source_text, source_hash, embedding)
                 values (s.product_code, :m3, s.txt, s.h,
                         vector_embedding(]' || l_model || q'[ using s.txt as data))]'
            using upper(p_model), upper(p_model), upper(p_model);
        x_written := sql%rowcount;

        delete from product_embeddings t
         where not exists (select 1 from v_products p where p.product_code = t.product_code);
        x_deleted := sql%rowcount;
        commit;
    end refresh_embeddings;

    function similar_products(p_text in varchar2, p_model in varchar2, p_top in number default 5)
        return sys_refcursor is
        l_model  varchar2(130) := dbms_assert.simple_sql_name(p_model);
        l_cursor sys_refcursor;
    begin
        open l_cursor for q'[
            select e.product_code, p.description, p.category,
                   round(1 - vector_distance(e.embedding,
                         vector_embedding(]' || l_model || q'[ using :txt as data), cosine), 4) similarity
              from product_embeddings e
              join v_products p on p.product_code = e.product_code
             order by vector_distance(e.embedding,
                      vector_embedding(]' || l_model || q'[ using :txt2 as data), cosine)
             fetch approx first :top rows only]'
            using p_text, p_text, p_top;
        return l_cursor;
    end similar_products;
end pkg_ai_search;
/
