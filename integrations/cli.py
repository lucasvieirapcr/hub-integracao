"""Linha de comando das integrações.

python -m integrations.cli sync [--only b2b_store.orders] [--since 2026-01-01]
python -m integrations.cli process-inbox
python -m integrations.cli reprocess-dead-letter [--source payments]
python -m integrations.cli ingest-files
python -m integrations.cli public-apis
python -m integrations.cli run-all
python -m integrations.cli reset --yes
"""

from __future__ import annotations

import argparse
import io
import sys
from datetime import UTC, date, datetime
from typing import Any

from integrations import api_sync, inbox, public_apis, supplier_files
from integrations.db import connect, fetch_all, reset_hub
from integrations.http import ApiClient, HttpError, RetryableHttpError
from integrations.runs import track_run
from integrations.settings import IntegrationSettings

PIPELINE = "integrations"


def _client_for(settings: IntegrationSettings, source: str) -> ApiClient:
    base_url, token, per_minute = {
        "b2b_store": (
            settings.b2b_base_url,
            settings.b2b_api_token,
            settings.b2b_rate_limit_per_minute,
        ),
        "crm": (settings.crm_base_url, settings.crm_api_token, settings.crm_rate_limit_per_minute),
        "payments": (
            settings.payments_base_url,
            settings.payments_api_token,
            settings.payments_rate_limit_per_minute,
        ),
    }[source]
    # fica um pouco abaixo do limite da origem para sobrar folga
    return ApiClient(
        base_url,
        token=token.get_secret_value(),
        per_minute=max(1, int(per_minute * 0.9)),
        max_attempts=settings.http_max_attempts,
    )


def cmd_sync(conn: Any, settings: IntegrationSettings, args: argparse.Namespace) -> int:
    since = datetime.fromisoformat(args.since).replace(tzinfo=UTC) if args.since else None
    failures = 0
    for target in api_sync.TARGETS:
        if args.only and target.name not in args.only:
            continue
        with _client_for(settings, target.source) as client:
            try:
                with track_run(conn, PIPELINE, f"sync.{target.name}") as run:
                    api_sync.sync_target(
                        conn, client, target, run, since=since, page_size=settings.page_size
                    )
                print(f"{run.summary()} (novas tentativas: {client.retries})")
            except (RetryableHttpError, HttpError) as error:
                failures += 1
                print(f"{target.name}: FALHOU depois das tentativas ({error})", file=sys.stderr)
    return 1 if failures else 0


def cmd_process_inbox(conn: Any, settings: IntegrationSettings, args: argparse.Namespace) -> int:
    with track_run(conn, PIPELINE, "process_inbox") as run:
        while inbox.process_pending(
            conn, run, limit=args.limit, max_attempts=settings.inbox_max_attempts
        ):
            pass
    print(run.summary())
    for status, total in fetch_all(
        conn, "select status, count(*) from hub_int.webhook_inbox group by status order by 1"
    ):
        print(f"  inbox {status}: {total}")
    return 0


def cmd_reprocess_dead_letter(
    conn: Any, settings: IntegrationSettings, args: argparse.Namespace
) -> int:
    count = inbox.reprocess_dead_letters(conn, args.source)
    print(f"{count} webhook(s) devolvidos à inbox")
    return cmd_process_inbox(conn, settings, args)


def cmd_ingest_files(conn: Any, settings: IntegrationSettings, _: argparse.Namespace) -> int:
    files = supplier_files.SftpFiles(settings)
    try:
        with track_run(conn, PIPELINE, "ingest_files") as run:
            supplier_files.ingest_files(conn, files, run, print)
    finally:
        files.close()
    print(run.summary())
    return 0


def cmd_public_apis(conn: Any, settings: IntegrationSettings, _: argparse.Namespace) -> int:
    cache = public_apis.FileCache(settings.public_api_cache_dir)
    bcb = ApiClient(public_apis.BCB_BASE_URL, per_minute=public_apis.PUBLIC_PER_MINUTE)
    with bcb, track_run(conn, PIPELINE, "public_apis.bcb") as run:
        public_apis.load_bcb_series(
            conn, bcb, cache, run, settings.bcb_series_codes, settings.bcb_days, date.today()
        )
    print(run.summary())
    ibge = ApiClient(public_apis.IBGE_BASE_URL, per_minute=public_apis.PUBLIC_PER_MINUTE)
    with ibge, track_run(conn, PIPELINE, "public_apis.ibge") as run:
        public_apis.load_ibge_municipalities(conn, ibge, cache, run)
    print(run.summary())
    print(f"  cache: {cache.hits} acertos, {cache.misses} buscas na fonte")
    return 0


def cmd_reset(conn: Any, _: IntegrationSettings, args: argparse.Namespace) -> int:
    if not args.yes:
        print("Isto apaga todos os dados do hub (raw, inbox, marcas d'água, quarentena,")
        print("dead letter e execuções). Rode de novo com --yes para confirmar.")
        return 1
    deleted = reset_hub(conn)
    print(f"Hub zerado: {sum(deleted.values())} linhas apagadas em {len(deleted)} tabelas")
    return 0


def cmd_run_all(conn: Any, settings: IntegrationSettings, args: argparse.Namespace) -> int:
    status = 0
    for step in (cmd_sync, cmd_ingest_files, cmd_process_inbox, cmd_public_apis):
        try:
            status |= step(conn, settings, args)
        except Exception as error:  # uma etapa com problema não impede as outras
            print(f"{step.__name__}: {type(error).__name__}: {error}", file=sys.stderr)
            status = 1
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="integrations")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "run-all"):
        p = sub.add_parser(name)
        p.add_argument("--only", nargs="*", help="ex.: b2b_store.orders crm.customers")
        p.add_argument("--since", help="backfill a partir desta data (ISO), sem mexer na marca")
        p.add_argument("--limit", type=int, default=500)
    sub.add_parser("process-inbox").add_argument("--limit", type=int, default=500)
    reprocess = sub.add_parser("reprocess-dead-letter")
    reprocess.add_argument("--source", choices=["crm", "payments"])
    reprocess.add_argument("--limit", type=int, default=500)
    sub.add_parser("reset").add_argument("--yes", action="store_true")
    sub.add_parser("ingest-files")
    sub.add_parser("public-apis")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # console do Windows

    commands = {
        "sync": cmd_sync,
        "process-inbox": cmd_process_inbox,
        "reprocess-dead-letter": cmd_reprocess_dead_letter,
        "ingest-files": cmd_ingest_files,
        "public-apis": cmd_public_apis,
        "run-all": cmd_run_all,
        "reset": cmd_reset,
    }
    settings = IntegrationSettings()
    conn = connect(settings)
    try:
        return commands[args.command](conn, settings, args)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
