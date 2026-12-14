"""Linha de comando da camada ai_ready.

python -m ai_ready dictionary [--check]
python -m ai_ready lineage --date 2026-11-12 --channel B2B
python -m ai_ready load-model [--force]
python -m ai_ready embed
python -m ai_ready search "analgésico para dor de cabeça" [--top 5]
python -m ai_ready eval
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from ai_ready import dictionary, lineage, search, search_eval
from ai_ready.settings import AiSettings, connect

DICTIONARY_FILE = Path("docs/data_dictionary.md")
EVAL_FILE = Path("docs/avaliacao_busca.md")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ai_ready")
    commands = parser.add_subparsers(dest="command", required=True)
    dic = commands.add_parser("dictionary", help="gera docs/data_dictionary.md")
    dic.add_argument("--check", action="store_true", help="só falha se faltar comentário")
    trace = commands.add_parser("lineage", help="de onde veio o valor vendido num dia e canal")
    trace.add_argument("--date", type=date.fromisoformat, required=True)
    trace.add_argument("--channel", default="B2B", choices=["B2B", "PHONE", "SALES_REP"])
    commands.add_parser("load-model", help="carrega o modelo ONNX no banco").add_argument(
        "--force", action="store_true"
    )
    commands.add_parser("embed", help="calcula os vetores das descrições de produtos")
    find = commands.add_parser("search", help="produtos parecidos com um texto")
    find.add_argument("text")
    find.add_argument("--top", type=int, default=5)
    commands.add_parser("eval", help="mede o acerto da busca em perguntas conhecidas")
    args = parser.parse_args(argv)

    settings = AiSettings()
    conn = connect(settings)
    try:
        if args.command == "dictionary":
            tables = dictionary.load_catalog(conn)
            missing = dictionary.missing_comments(tables)
            if missing:
                print("Sem comentário:\n  " + "\n  ".join(missing), file=sys.stderr)
                return 1
            if not args.check:
                DICTIONARY_FILE.write_bytes(dictionary.render_markdown(tables).encode())
                print(f"{DICTIONARY_FILE} gerado: {len(tables)} tabelas e visões")
            return 0
        if args.command == "lineage":
            print(
                lineage.render_text(lineage.trace_daily_sales(conn, args.date, args.channel)),
                end="",
            )
            return 0
        if args.command == "load-model":
            loaded = search.load_model(conn, settings, force=args.force)
            print(
                f"Modelo {settings.embedding_model} "
                + ("carregado" if loaded else "já estava carregado")
            )
            return 0
        if args.command == "embed":
            written, deleted = search.refresh_embeddings(conn, settings.embedding_model)
            print(f"Vetores: {written} gravados, {deleted} removidos")
            return 0
        if args.command == "eval":
            outcomes = search_eval.evaluate(
                lambda q: search.similar_products(conn, q, settings.embedding_model, 3)
            )
            text = search_eval.render_markdown(outcomes, settings.embedding_model)
            EVAL_FILE.write_bytes(text.encode())
            print(text, end="")
            return 0
        for m in search.similar_products(conn, args.text, settings.embedding_model, args.top):
            print(f"{m.similarity:.3f}  {m.product_code}  {m.description} ({m.category})")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
