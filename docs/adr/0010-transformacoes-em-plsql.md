# 0010. Transformações em PL/SQL dentro do banco; Python só orquestra

- Status: aceito
- Data: 2026-12-11

## Contexto

Os dados de origem e de destino estão no mesmo Oracle. A vaga pede PL/SQL, e o volume
(centenas de milhares de linhas por carga cheia) cabe com folga no banco.

## Decisão

- `hub_stg.pkg_load_stg` e `hub_dw.pkg_load_dw` fazem as transformações com `MERGE`, e
  `hub_ops.pkg_data_quality` roda as regras de qualidade.
- Todas as cargas têm a mesma assinatura: `p_run_id`, `p_from`/`p_to` para backfill,
  `p_commit` e as saídas lidas/gravadas/rejeitadas. `p_commit => false` deixa o teste
  desfazer tudo.
- Incremental por marca d'água própria de cada camada: `raw_id` na raw e `ORA_ROWSCN` no
  ERP e na stg (ADR 0015; a primeira versão usava datas e perdia linhas). Backfill não move a
  marca d'água.
- O `MERGE` só atualiza quando o hash da linha muda. Rodar de novo grava zero linhas, o que
  torna a idempotência mensurável.
- `integrations/elt.py` chama as cargas na ordem certa e registra cada etapa em
  `hub_ops.pipeline_runs`. O Airflow (PR seguinte) chama o mesmo código.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| pandas/Polars no Python | Tiraria o dado do banco para devolvê-lo em seguida. |
| dbt | Bom para SQL declarativo, mas esconderia o PL/SQL que o projeto quer mostrar. |
| Views em vez de tabelas na stg | Recalcularia o JSON a cada consulta e não teria marca d'água. |

## Consequências

- A lógica fica perto dos dados e é testada com utPLSQL.
- Mais difícil de portar para outro banco; aceitável, o projeto é Oracle de propósito.
- Packages com `authid definer` precisam de grants diretos (não por role).
