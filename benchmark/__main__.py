"""python -m benchmark generate|run|api|chart"""

from __future__ import annotations

import argparse
from datetime import date

from benchmark import api_fetch, chart
from benchmark.data import generate
from benchmark.runner import STAGES, Benchmark, Measurement
from benchmark.settings import BenchSettings, connect
from simulator.settings import load_config


def _print(results: list[Measurement]) -> None:
    base: dict[str, float] = {}
    print(f"\n{'versão':<6} {'mediana (s)':>12} {'ganho':>8}  descrição")
    for m in results:
        first = base.setdefault(m.scenario, m.median)
        gain = first / m.median if m.median else 0
        flag = " (projetada)" if m.estimated else ""
        print(f"{m.version:<6} {m.median:>12.2f} {gain:>7.1f}x  {m.description}{flag}")
        if m.waits:
            print("       esperas: " + "; ".join(f"{e} {s:.1f} s" for e, s in m.waits))
        if m.note:
            print(f"       {m.note}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="benchmark", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="gera a origem com o simulador")
    gen.add_argument("--profile", default="benchmark")
    run = sub.add_parser("run", help="mede todas as versões")
    run.add_argument("--repetitions", type=int, default=3)
    run.add_argument("--v0-limit", type=int, default=180, help="segundos até interromper a V0")
    run.add_argument(
        "--month",
        type=date.fromisoformat,
        help="mês reprocessado (padrão: 2 meses antes do dia medido)",
    )
    run.add_argument(
        "--stages",
        default=",".join(STAGES),
        help="etapas separadas por vírgula: full (V0-V2), incremental (V3-V4b), rowscn (só V4b), month",
    )
    api = sub.add_parser("api", help="V6: busca na API sequencial contra assíncrona")
    api.add_argument("--requests", type=int, default=200)
    api.add_argument("--latency", type=float, default=0.1, help="segundos por chamada")
    sub.add_parser("chart", help="gera docs/benchmark/tempos.svg a partir de bench_results")
    args = parser.parse_args(argv)

    if args.command == "api":
        api_fetch.run(requests=args.requests, latency=args.latency)
        return 0

    with connect(BenchSettings()) as conn:
        if args.command == "chart":
            print(chart.render(chart.medians(conn.cursor())))
            return 0
        if args.command == "generate":
            generate(conn, load_config(profile_name=args.profile))
            return 0
        cur = conn.cursor()
        cur.execute("select min(full_date), max(full_date) from dim_date")
        first, last = (d.date() for d in cur.fetchone())
        # padrão: um mês fechado, dois meses antes do dia medido (ou o primeiro mês do histórico)
        months_back = last.year * 12 + last.month - 1 - 2
        month = args.month or max(
            date(months_back // 12, months_back % 12 + 1, 1), first.replace(day=1)
        )
        stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
        if unknown := set(stages) - set(STAGES):
            parser.error(f"etapas desconhecidas: {', '.join(sorted(unknown))}")
        results = Benchmark(conn, args.repetitions, args.v0_limit).run(month, stages)
        _print(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
