# 0025. Camada ai_ready com visões curadas e dicionário gerado do banco

- Status: aceito
- Data: 2026-12-14

## Contexto

Analistas, painéis e um futuro assistente de IA precisam ler os dados sem conhecer chaves
substitutas, versões do SCD 2 ou colunas de controle de carga. Também não devem ver dados
de contato dos clientes. A documentação das colunas costuma ficar desatualizada quando
mora num arquivo separado.

## Decisão

- Esquema `hub_ai_ready` com visões estáveis sobre o dw e as rotinas analíticas:
  produtos, clientes (versão atual), pedidos, itens, fechamento diário, validade,
  divergências abertas e linhagem dos pedidos. As visões escondem `customer_sk`, hashes e
  colunas de rastreio, e não têm pessoa de contato, e-mail, telefone nem razão social.
- `hub_ai_ready` recebe `select ... with grant option` nas tabelas de origem; sem isso, não
  pode liberar as próprias visões para outro usuário. `hub_ai_reader` só tem `create session`
  e leitura das visões: não enxerga o dw.
- Toda tabela e coluna do dw, do analytics e da camada `ai_ready` tem `COMMENT ON`. O
  `docs/data_dictionary.md` é gerado desses comentários (`make dictionary`), e um teste de
  integração falha se surgir coluna sem comentário.
- A linhagem de um número do relatório é consultável: `v_order_lineage` liga cada pedido às
  cargas do dw e da stg e ao lote de origem, e `make lineage` recalcula o valor do dia no dw,
  compara com o fechamento e lista as execuções envolvidas.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Expor o dw direto | Quem consome teria de entender SCD 2 e chaves substitutas, e veria dados de contato. Qualquer mudança no dw quebraria quem lê. |
| Dicionário escrito à mão (planilha ou Markdown) | Fica velho na primeira mudança de tabela. Comentário no banco aparece em qualquer cliente SQL e vira documento com um comando. |
| Catálogo de dados (DataHub, OpenMetadata) | Bom com dezenas de fontes; aqui seria mais um serviço para manter num projeto local. Os comentários servem de entrada para um catálogo no futuro. |

## Consequências

- Mudar uma coluna da visão é mudar um contrato: vale avisar quem consome.
- A camada `ai_ready` é o ponto de entrada de casos de IA: perguntas em linguagem natural
  (um modelo gera SQL só sobre essas visões e o dicionário), previsão de demanda (série do
  fechamento diário) e a busca por similaridade (ADR 0026).
