# 0026. Busca por similaridade com VECTOR e modelo ONNX dentro do Oracle

- Status: aceito
- Data: 2026-12-14

## Contexto

O caso de IA da Fase 6 é achar produtos parecidos com um texto livre ("remédio para dor de
cabeça"). É um caso demonstrativo: o foco do projeto continua sendo integração. O modelo de
embeddings tem de rodar localmente e ser configurável.

## Decisão

- O Oracle 26ai tem o tipo `VECTOR` e roda modelos ONNX dentro do banco. Usamos o
  all-MiniLM-L12-v2 que a própria Oracle publica já pronto em ONNX (Apache 2.0, 384
  dimensões, ~130 MB). `make ai-model-download` baixa e `make ai-model` carrega com
  `dbms_vector.load_onnx_model`. Nome e arquivo do modelo ficam no `.env`.
- `hub_ai_ready.product_embeddings` guarda um vetor por produto. O `pkg_ai_search` recalcula
  só o que mudou (hash do texto), como os `MERGE` do dw: rodar de novo grava zero linhas.
- O texto vetorizado junta descrição, princípio ativo e um glossário das categorias em
  linguagem simples (`category_glossary`).
- Índice vetorial IVF (`neighbor partitions`), que fica em disco.

## Medição

Dezesseis perguntas com a categoria esperada (`make ai-eval`, acerto entre os 3 primeiros):

| Texto vetorizado | Acertos |
|---|---:|
| Descrição, princípio ativo e código da categoria | 8 de 16 (50%) |
| Com o glossário das categorias | 12 de 16 (75%) |

O que ainda erra ("pressão alta", "falta de ar", "soro na veia", "trombose") é limite do
modelo, treinado em inglês: nomes de remédio funcionam, frases em português nem sempre.

## Alternativas consideradas

| Opção | Por que não |
|---|---|
| Modelo em Python (sentence-transformers) | Puxa PyTorch (vários GB) e tira o cálculo do banco; a busca teria de ir e voltar entre Python e Oracle. |
| Serviço local de embeddings (Ollama) | Mais um container e mais memória. Continua possível: `dbms_vector` também chama APIs externas. |
| Índice HNSW (grafo em memória) | Mais rápido, mas exige reservar `vector_memory_size` no SGA, que o Oracle Free (2 GB) não tem de sobra: deu ORA-51962. Com 400 produtos, a busca exata já leva milissegundos. |
| Banco vetorial separado (pgvector, Qdrant) | Duplicaria o catálogo e criaria mais uma sincronização. No Oracle, vetor e dado ficam na mesma transação. |

## Consequências

- O próximo ganho de qualidade é trocar por um modelo multilíngue convertido para ONNX
  (por exemplo, paraphrase-multilingual-MiniLM-L12-v2 com o OML4Py): é só mudar o `.env`,
  carregar e rodar `make ai-embed` e `make ai-eval`.
- O modelo não vai para o git (fica em `data/models`). Sem ele, o teste da busca é pulado;
  o resto da camada funciona.
