"""Linha de comando das rotinas analíticas e do relatório.

python -m analytics run [--from 2026-11-01 --to 2026-11-07] [--only reconciliation]
python -m analytics report [--date 2026-12-14] [--force]
"""

from __future__ import annotations

import argparse
from datetime import date

from analytics import delivery, routines
from integrations.db import connect
from integrations.settings import IntegrationSettings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="fechamento, conciliação e validade")
    run.add_argument("--from", dest="date_from", type=date.fromisoformat)
    run.add_argument("--to", dest="date_to", type=date.fromisoformat)
    run.add_argument("--only", nargs="+", choices=routines.ROUTINES, default=())

    send = commands.add_parser("report", help="envia o relatório gerencial do dia")
    send.add_argument("--date", type=date.fromisoformat, help="dia do envio (padrão: hoje)")
    send.add_argument("--force", action="store_true", help="reenvia mesmo se já saiu")

    args = parser.parse_args(argv)
    settings = IntegrationSettings()
    conn = connect(settings)
    try:
        if args.command == "run":
            routines.run_analytics(conn, args.date_from, args.date_to, tuple(args.only))
            return 0
        result = delivery.deliver_report(conn, settings, args.date, force=args.force)
    finally:
        conn.close()
    if result.skipped:
        print(
            f"Relatório de {result.report_date} já tinha sido enviado (use --force para reenviar)."
        )
        return 0
    sla = "cumprido" if result.sla_met else "PERDIDO"
    print(
        f"Relatório de {result.report_date} (dados de {result.reference_date}) enviado por "
        f"{', '.join(result.channels)}; prazo {result.deadline_at:%Y-%m-%d %H:%M} UTC, SLA {sla}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
