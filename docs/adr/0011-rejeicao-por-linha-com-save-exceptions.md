# 0011. Rejeição por linha com FORALL ... SAVE EXCEPTIONS

- Status: aceito
- Data: 2026-12-11

## Contexto

Uma linha ruim (JSON sem campo obrigatório, número em texto inválido) não pode derrubar uma
carga de 40 mil pedidos, nem pode sumir sem registro.

## Decisão

- Pedidos, pedidos B2B, pagamentos e preços do fornecedor são lidos com
  `BULK COLLECT ... LIMIT 1000` e gravados com `FORALL ... SAVE EXCEPTIONS`. As linhas que
  falham vão para `hub_stg.stg_rejects` com o código e a mensagem; o resto do bloco é gravado.
- Commit e marca d'água por bloco: uma falha no meio recomeça do último bloco confirmado.
- O `SAVE EXCEPTIONS` só captura erros do DML. Erro na leitura (`json_value ... error on
  error`, `to_number`) derruba o bloco inteiro. Por isso as conversões usam `null on error`
  ou `default null on conversion error`, e a coluna `NOT NULL` recusa a linha com ORA-01400.
- Fontes pequenas e já validadas na entrada (clientes do CRM, preços da loja B2B) usam um
  `MERGE` único e falham inteiras se o JSON vier quebrado.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| `LOG ERRORS INTO` no `MERGE` | Funciona, mas a tabela de erros guarda a linha inteira e não a origem na raw. |
| Validar tudo antes com `json_exists` | Duplica a regra e ainda deixa passar erro de tipo. |
| Linha a linha com `exception` | Correto, mas muito mais lento que `FORALL`. |

## Consequências

- O número em texto do fornecedor (1.234,56) é convertido tirando o separador de milhar
  antes, porque a máscara com `G` exige os grupos.
- A mensagem do ORA-01400 não diz a coluna; o loader acrescenta "campo obrigatório ausente
  ou inválido no JSON" e o `raw_id` aponta para o JSON original.
