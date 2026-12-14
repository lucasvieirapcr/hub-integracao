# Conceitos de Oracle e PL/SQL usados no projeto

Guia de estudo: cada conceito aparece aqui na primeira vez em que é usado no código, com o
porquê e onde encontrá-lo.

## Fase 1

### Esquema = usuário
No Oracle, criar o usuário `erp` cria também o esquema `erp`, o "dono" das tabelas
(`erp.orders`). Separar camadas em esquemas permite dar a cada processo só o acesso de que
ele precisa. Arquivo: `database/admin/01_users.sql`.

### CDB e PDB
O Oracle moderno é um contêiner (CDB, chamado `FREE`) com bancos plugáveis dentro (PDB,
chamado `FREEPDB1`). Os dados da aplicação ficam no PDB; por isso o `setup.sh` faz
`alter session set container = FREEPDB1` e as conexões usam o serviço `FREEPDB1`.

### `DB_DEVELOPER_ROLE`
Papel criado no 23ai/26ai com os privilégios típicos de desenvolvimento (criar tabelas,
views, packages, tipos), sem poderes de administrador. Substitui a lista manual de `GRANT`s.

### `IF NOT EXISTS`
`create table if not exists` (23ai/26ai) deixa o script reexecutável: na segunda vez, o
Oracle simplesmente não faz nada. Atenção: se a tabela já existe com outra estrutura, ela
**não** é alterada.

### Coluna virtual
`line_amount ... generated always as (round(quantity * unit_price, 2)) virtual` não ocupa
espaço: é calculada na leitura e nunca fica dessincronizada de quantidade e preço.
Arquivo: `database/erp/01_tables.sql`.

### Package (especificação + corpo)
Um package agrupa procedimentos relacionados.
- A **especificação** (`create package`) é o contrato público: o que pode ser chamado,
  constantes e exceções.
- O **corpo** (`create package body`) é a implementação, inclusive rotinas privadas.

Quem chama depende só da especificação: dá para mudar o corpo sem invalidar os
chamadores. Também é possível esconder detalhes (as funções `lock_order` e
`require_status` do `pkg_order` não existem fora dele). Arquivos: `database/erp/0*_pkg_*.sql`.

### `%TYPE` e `%ROWTYPE`
`l_price customers.price_table_id%type` declara a variável com o tipo da coluna. Se a
coluna mudar de `NUMBER(10)` para `NUMBER(12)`, o código acompanha sem edição.
`orders%rowtype` é um registro com todas as colunas da tabela.

### Exceções nomeadas e `RAISE_APPLICATION_ERROR`
Erros de negócio usam códigos de -20000 a -20999. `pragma exception_init(e_insufficient_stock,
-20101)` dá um nome ao código, e quem chama pode escrever
`when pkg_stock.e_insufficient_stock then` em vez de comparar números.

| Código | Exceção | Significado |
|---|---|---|
| -20001 / -20002 | `pkg_pricing.e_product_not_found` / `e_customer_not_found` | cadastro inexistente |
| -20101 | `pkg_stock.e_insufficient_stock` | estoque insuficiente para a reserva |
| -20102 | `pkg_stock.e_invalid_quantity` | quantidade nula, zero, negativa ou fracionada |
| -20201 | `pkg_order.e_invalid_status` | operação não permitida no status atual |
| -20202 | `pkg_order.e_empty_order` | confirmar pedido sem itens |
| -20203 | `pkg_order.e_order_not_found` | pedido inexistente |

### `SAVEPOINT` e `ROLLBACK TO`
Os packages **não fazem COMMIT**: quem chama decide quando confirmar. Cada procedimento marca
um ponto de salvamento no início e, se der erro, desfaz só o próprio trabalho
(`rollback to sp_confirm_order`), sem apagar o que o chamador fez antes.

### Transação autônoma (`pragma autonomous_transaction`)
O `pkg_error_log.log_error` roda numa transação independente e faz `commit` só do log. Se o
pedido der erro e for desfeito, o registro do erro continua gravado. Sem isso, o rollback
apagaria a prova do problema. Arquivo: `database/audit/02_pkg_error_log.sql`.

### `DBMS_UTILITY.FORMAT_ERROR_BACKTRACE`
Devolve a linha exata onde o erro nasceu, mesmo depois de passar por vários `raise`.
`SQLERRM` diz o quê; o backtrace diz onde.

### `SELECT ... FOR UPDATE` e `WHERE CURRENT OF`
A reserva FEFO lê os saldos com `for update`, que trava essas linhas até o fim da transação.
Dois pedidos disputando o mesmo lote não reservam a mesma unidade: o segundo espera o
primeiro terminar. `where current of c_lots` atualiza exatamente a linha que o cursor acabou
de ler. Arquivo: `database/erp/04_pkg_stock.sql`.

### FEFO
*First expired, first out*: sai primeiro o lote que vence primeiro, ignorando lotes com
menos de 30 dias de validade. Reduz perda por vencimento, uma exigência de boas práticas
de distribuição.

### `MERGE`
"Atualiza se existe, insere se não existe" num único comando atômico. Na Fase 1 aparece em
`receive_stock` (cria ou soma saldo) e em `release_order`/`ship_order` (atualiza vários
saldos de uma vez, em vez de um loop). Na Fase 3 é a base da sincronização `stg` → `dw`.

### `MAX(...) KEEP (DENSE_RANK LAST ORDER BY ...)`
"O valor da linha mais recente." Em `pkg_pricing`, pega o preço da vigência mais nova.
Como é uma agregação, devolve `NULL` (e não erro) quando não há linha.

### `DBMS_ASSERT`
Valida nomes usados em SQL dinâmico (`execute immediate 'truncate table ' || nome`),
protegendo contra injeção de SQL. Arquivo: `database/erp/02_pkg_admin.sql`.

### `IDENTITY ... START WITH LIMIT VALUE`
Depois de inserir IDs explícitos (carga histórica), faz a identidade continuar do maior valor
existente, evitando colisão de chave na próxima inserção pelo package.

### Array DML (`executemany`)
Do lado Python: o `python-oracledb` envia milhares de linhas numa única ida ao banco. É o
equivalente, no cliente, ao `FORALL` do PL/SQL (que aparece na Fase 3).

## Fase 3

### `BULK COLLECT ... LIMIT`
Lê do cursor um bloco de linhas para uma coleção em memória, numa única ida ao motor SQL.
O `LIMIT 1000` evita carregar 40 mil pedidos de uma vez. Arquivo:
`database/stg/02_pkg_load_stg.sql`.

### `FORALL ... SAVE EXCEPTIONS`
Manda o bloco inteiro de DML de uma vez. Com `SAVE EXCEPTIONS`, as linhas que falham não
param as outras: no fim sobe o ORA-24381, e `sql%bulk_exceptions` diz o índice e o código de
cada falha, que vão para `stg_rejects`. Pegadinha: só erros do DML são capturados. Um erro na
leitura (`json_value ... error on error` dentro do `USING`) derruba o bloco todo; por isso as
conversões devolvem `NULL` e a coluna `NOT NULL` recusa a linha (ADR 0011).

### `json_value` com `returning` e `on error`
Extrai um campo do JSON já no tipo certo (`returning number`, `returning timestamp`). Por
padrão um erro vira `NULL`; `error on error` faz falhar. `returning timestamp` converte `Z` e
deslocamentos (`-03:00`) para UTC.

### `to_number(... default null on conversion error, 'FM999999999990D9999', 'nls_numeric_characters='',.''')`
Converte "1234,56" no formato brasileiro sem depender da sessão. O separador de milhar é
retirado antes com `replace`, porque uma máscara com `G` exige todos os grupos.

### `standard_hash(json_array(... null on null), 'SHA256')`
Hash das colunas de negócio. O `MERGE` só atualiza quando o hash muda, então rodar a carga
de novo grava zero linhas. O `null on null` faz `NULL` entrar no hash (senão a posição se
perderia).

### SCD tipo 2 com `UPDATE` + `INSERT`
Primeiro fecha a versão atual (`valid_to`, `is_current = 'N'`) dos clientes cujo hash dos
atributos rastreados mudou, depois insere a versão nova. Não dá para fazer o fechamento com
`MERGE ... ON (is_current = 'Y')`: o Oracle não deixa o `MERGE` alterar coluna usada no `ON`
(ORA-38104). Arquivo: `database/dw/03_pkg_load_dw.sql`.

### Índice único parcial
`create unique index ... on dim_customer (case when is_current = 'Y' then customer_code end)`:
só as linhas atuais entram no índice, então o banco recusa duas versões atuais do mesmo
cliente.

### `OUTER APPLY`
Uma subconsulta que enxerga a linha da tabela da esquerda, como um `LEFT JOIN` com
parâmetro. Usada para contar itens e unidades de cada pedido.

### Commit por bloco
Cada bloco de 1000 linhas é confirmado junto com a marca d'água. Se a carga cair no bloco
13, a próxima execução recomeça do 13, sem reprocessar os 12 anteriores.

### `p_commit => false` nos testes
O utPLSQL abre um savepoint antes de cada teste e volta para ele no fim. Se a carga desse
commit, os dados do teste ficariam no banco. Com `p_commit => false` a carga não confirma
nada e o teste não deixa rastro.

### `ORA_ROWSCN`
Pseudocoluna com o SCN (*system change number*, o relógio interno do banco) da transação que
confirmou a linha. Ao contrário de um `updated_at` gravado pela aplicação, ele só cresce na
ordem dos `commit`s, então serve de marca d'água sem perder linha (ADR 0015). Sem
`ROWDEPENDENCIES` na tabela, o valor é do bloco inteiro: dá releitura, nunca perda. Uma linha
ainda não confirmada não tem SCN novo.

### Transação autônoma em teste
`pragma autonomous_transaction` numa função do teste grava e confirma dados sem confirmar o
teste. Usado para criar o pedido "atrasado" com SCN de verdade e apagá-lo no fim, já que o
utPLSQL desfaz só a transação principal.

## Fase 4

### Linha a linha × conjunto
Um loop que lê uma linha, faz três consultas para achar as chaves e grava com `commit` a
cada volta troca de contexto entre PL/SQL e SQL milhões de vezes e espera o disco a cada
`commit` (`log file sync`). A mesma carga num único `insert ... select` ou `merge` deixa o
banco resolver tudo de uma vez, com junções em vez de consultas por linha. É a V0 do
benchmark. Arquivo: `database/bench/02_pkg_bench.sql`.

### `BULK COLLECT` + `FORALL` sem `SAVE EXCEPTIONS`
Meio-termo entre o loop e o SQL puro: lê 10 mil linhas por vez e grava o bloco numa só ida
ao motor SQL. Ajuda quando há lógica em PL/SQL entre a leitura e a gravação; quando não há,
um `insert ... select` costuma ser igual ou melhor.

### Filtro com função na coluna
`where trunc(updated_at) >= trunc(:wm)` não usa o índice de `updated_at`, porque o índice
guarda `updated_at`, não `trunc(updated_at)`. Levar a função para o outro lado,
`where updated_at >= trunc(:wm)`, dá o mesmo resultado e deixa o índice servir. A
alternativa seria um índice baseado em função, que só vale se o filtro não puder mudar.
Encurtar para `updated_at > :wm` lê menos, mas perde pedidos cujo horário é anterior à marca
(no benchmark, 41 faturamentos logo depois da meia-noite); por isso o pipeline usa o
`ORA_ROWSCN` (ADR 0015).

### Tabela temporária global (GTT)
`create global temporary table ... on commit delete rows`: a estrutura é permanente, os
dados são de cada sessão e somem no `commit`. Guarda a lista de pedidos alterados entre a
leitura incremental e o `MERGE`, sem gerar redo das linhas.

### `insert /*+ append */` (carga direta)
Grava blocos novos acima da marca de nível alto da tabela, sem passar pelo cache de buffers
e sem procurar espaço livre. Gera pouco undo, mas trava a tabela até o `commit` e a sessão
não consegue ler a tabela antes dele (ORA-12838).

### Particionamento por intervalo e poda
`partition by range (order_date) interval (numtoyminterval(1, 'MONTH'))` guarda cada mês num
segmento separado e cria a partição sozinho. Uma consulta com `order_date` entre duas datas
lê só as partições do intervalo (*partition pruning*; no plano aparece `PARTITION RANGE
SINGLE` ou `ITERATOR`). `truncate partition for (date ...)` apaga um mês sem apagar linha a
linha; `update indexes` mantém os índices globais válidos (ADR 0017).

### Índice local
Criado com `local`, tem um pedaço por partição. Truncar ou trocar uma partição mexe só no
pedaço dela, sem invalidar o resto.

### Plano de execução real (`DBMS_XPLAN.DISPLAY_CURSOR`)
`explain plan` mostra o que o otimizador *pretende* fazer; `display_cursor(sql_id)` mostra o
plano que de fato rodou, tirado da memória compartilhada. Para achar o `sql_id` de um
comando de dentro de um package, o comando leva um hint que não existe
(`/*+ bench_v2 */`): o PL/SQL apaga comentários comuns ao compilar, mas mantém hints, e o
Oracle ignora o que não reconhece. Os planos ficam em `docs/benchmark/plans/`.

### Eventos de espera (`V$SESSION_EVENT`)
Quanto tempo a sessão passou esperando, por motivo: `log file sync` (commit esperando o
disco), `db file sequential read` (leitura de um bloco, típico de índice),
`db file scattered read`/`direct path read` (leitura em sequência, típico de varredura),
`enq: RO - fast object reuse` (o truncate esperando o banco descartar os blocos do objeto).
A diferença entre a foto antes e depois de cada versão diz onde o tempo foi.

### Estatísticas do otimizador
`dbms_stats.gather_schema_stats` conta linhas, valores distintos e distribuição. Sem elas, o
otimizador chuta tamanhos e escolhe junções ruins. O benchmark coleta depois de gerar a
origem e depois de criar os índices.

### Tablespace `bigfile`
Um único arquivo de dados que pode crescer muito, em vez de vários de até 32 GB. Simples
para um esquema de teste que cresce e some; o benchmark fica isolado na tablespace `bench`
(ADR 0016).

## Fase 5

### Função privada do package dentro de SQL
Uma função declarada só no corpo do package (privada) pode ser chamada no PL/SQL, mas não
dentro de um comando SQL do mesmo package (`PLS-00231`). O SQL é executado pelo motor SQL,
que só enxerga o que está na especificação. Saídas: publicar a função na especificação
(como `region_of`) ou calcular o valor antes, numa variável, e usá-la como bind (como as
chaves de data em `pkg_analytics`). A variável ainda evita chamar a função uma vez por
linha.

### `MERGE` que só grava o que mudou
`when matched then update set ... where t.valor <> s.valor`: a linha só é atualizada quando
algum valor mudou. Rodar a rotina de novo grava zero linhas, o que deixa barato reexecutar e
fácil testar a idempotência (`sql%rowcount = 0`).

### `NOT EXISTS` correlacionado × `NOT IN` com anti-join
O `delete` das combinações antigas do fechamento primeiro usava `NOT EXISTS` com uma
subconsulta que juntava itens, pedidos, clientes e produtos para cada linha da tabela.
Levava 90 s. Reescrito como `(colunas) not in (select ...)`, o otimizador lê o intervalo uma
vez e faz um hash anti-join: 0,16 s. Atenção: `NOT IN` com algum nulo na subconsulta não
devolve nada; aqui as colunas usam `nvl`, então nunca são nulas.

### Divergência com ciclo de vida
Chave estável por problema + `MERGE` para abrir ou manter + `update` para fechar o que não
apareceu na execução atual. É o mesmo desenho de um SCD, aplicado a problemas: dá para saber
quando cada um começou, quando terminou e quantos estão abertos agora.

### Usuário só de leitura para monitoramento
O exporter conecta como `hub_monitor`, que tem `create session` e `select` em uma lista
fechada de tabelas, sem `select any table`. Se a senha vazar, ninguém grava nem lê o ERP com
ela. Em produção, o mesmo papel caberia num perfil (`create profile`) com limite de sessões,
para o monitoramento nunca disputar conexões com a carga.

### Última linha por grupo com `row_number()`
"Qual foi a última execução de cada etapa" sai numa passada só:
`row_number() over (partition by pipeline, step order by started_at desc)` numera as linhas
de cada etapa e o `where rn = 1` fica com a mais recente. Evita o `max()` seguido de join na
mesma tabela.

### Intervalo entre timestamps em segundos
`finished_at - started_at` entre dois `timestamp` devolve um `interval day to second`, não
um número. Para virar segundos: `extract(day ...) * 86400 + extract(hour ...) * 3600 +
extract(minute ...) * 60 + extract(second ...)`. Com `date`, a subtração já devolve dias
(número), e basta multiplicar por 86400.

## Fase 6

### `COMMENT ON` e o dicionário que se gera sozinho
`comment on table`/`comment on column` guardam a descrição dentro do próprio banco. Ela
aparece nas visões `all_tab_comments` e `all_col_comments` e em qualquer cliente SQL. O
`make dictionary` lê essas visões e escreve o `docs/data_dictionary.md`; documentação e
estrutura mudam juntas.

### `with grant option` e visões em outro esquema
Para criar uma visão sobre tabelas de outro esquema basta ter `select` nelas. Para liberar
essa visão a um terceiro, o dono precisa do `select ... with grant option`: senão, estaria
repassando um acesso que não pode repassar (ORA-01720).

### Tipo `VECTOR` e distância de cosseno
`vector(384, float32)` guarda 384 números. Textos parecidos viram vetores que apontam para a
mesma direção; `vector_distance(a, b, cosine)` vai de 0 (iguais) a 2 (opostos), e a
similaridade é `1 - distância`. `fetch approx first n rows only` pede os n mais próximos e
deixa o otimizador usar o índice vetorial.

### Modelo ONNX dentro do banco
`dbms_vector.load_onnx_model` carrega um modelo de embeddings como objeto do esquema
(`user_mining_models`). Depois, `vector_embedding(modelo using texto as data)` calcula o vetor
dentro do SQL, sem sair do banco. Um `MERGE` consegue então atualizar texto e vetor na mesma
transação.

### Índice vetorial IVF × HNSW
IVF (`organization neighbor partitions`) agrupa os vetores em partições e só olha as mais
próximas da pergunta; fica em disco. HNSW (`organization inmemory neighbor graph`) monta um
grafo em memória, mais rápido, mas exige a área `vector_memory_size` no SGA. Os dois são
aproximados: `target accuracy` diz quanto de precisão se aceita trocar por velocidade.

