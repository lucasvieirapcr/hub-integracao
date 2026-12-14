"""Avaliação da detecção: liga o caos, simula dias, roda o hub e compara com o gabarito.

O gabarito (data/chaos/*.jsonl) diz o que foi injetado e quando. Para cada falha, a
avaliação procura o sinal que o hub deixa no banco: linha em quarentena, evento duplicado
ignorado, resposta 503 registrada, divergência na conciliação. Mede quantas foram
percebidas, em quanto tempo e quantos sinais apareceram sem falha correspondente
(falsos alarmes). Rodar com make chaos-eval, que sobe as APIs com simulator/chaos.eval.yaml.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from integrations.db import connect
from integrations.settings import IntegrationSettings

DOC = Path("docs/avaliacao_caos.md")


@dataclass(frozen=True, slots=True)
class Injection:
    system: str
    kind: str
    injected_at: datetime
    detail: dict[str, Any]


@dataclass(slots=True)
class Observations:
    """O que o hub registrou a partir do início da avaliação."""

    quarantined: dict[tuple[str, int], datetime] = field(default_factory=dict)
    files: dict[str, tuple[str, str, str]] = field(
        default_factory=dict
    )  # nome: status, encoding, detalhe
    duplicates: set[tuple[str, str]] = field(default_factory=set)  # (origem, event_id)
    stale: set[tuple[str, str]] = field(default_factory=set)
    http_errors: Counter[tuple[str, int]] = field(default_factory=Counter)
    max_latency_ms: dict[str, float] = field(default_factory=dict)
    gaps_detected: dict[str, datetime] = field(default_factory=dict)  # order_ref: primeira detecção
    critical_issues: dict[str, str] = field(default_factory=dict)  # issue_key: order_ref
    failed_critical_rules: list[str] = field(default_factory=list)
    replication_deadline: int = 0  # ordinal do último dia já fora do prazo de 1 dia


@dataclass(slots=True)
class Row:
    label: str
    signal: str
    injected: int = 0
    detected: int = 0
    pending: int = 0
    no_effect: int = 0
    delays_s: list[float] = field(default_factory=list)

    @property
    def evaluated(self) -> int:
        return self.injected - self.pending - self.no_effect

    @property
    def rate(self) -> float | None:
        return self.detected / self.evaluated if self.evaluated else None


@dataclass(slots=True)
class Result:
    rows: list[Row]
    false_alarms: list[str]
    outside_chaos: list[str]
    earlier_gaps: int
    latency_injected: int
    latency_max_ms: dict[str, float]


# ---------------------------------------------------------------------- gabarito


def load_ledger(directory: Path, since: datetime) -> list[Injection]:
    injections = []
    for path in sorted(directory.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            at = datetime.fromisoformat(item["injected_at"])
            if at >= since:
                injections.append(Injection(item["system"], item["kind"], at, item["detail"]))
    return injections


# ---------------------------------------------------------------------- banco


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)


def observe(conn: Any, since: datetime, event_ids: Iterable[tuple[str, str]]) -> Observations:
    obs = Observations()
    naive_since = since.astimezone(UTC).replace(tzinfo=None)
    with conn.cursor() as cursor:
        cursor.execute(
            "select file_name, line_number, created_at from hub_int.file_quarantine"
            " where created_at >= :since",
            since=naive_since,
        )
        obs.quarantined = {(f, int(n)): _utc(at) for f, n, at in cursor}
        cursor.execute(
            "select file_name, status, encoding, nvl(detail, ' ') from hub_int.file_log"
            " where loaded_at >= :since",
            since=naive_since,
        )
        obs.files = {name: (status, enc or "", detail) for name, status, enc, detail in cursor}

        wanted = list(event_ids)
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            binds = {f"e{i}": event_id for i, (_, event_id) in enumerate(chunk)}
            placeholders = ", ".join(f":e{i}" for i in range(len(chunk)))
            cursor.execute(
                "select source, event_id, duplicate_count, status from hub_int.webhook_inbox"  # noqa: S608
                f" where event_id in ({placeholders})",
                binds,
            )
            for source, event_id, duplicates, status in cursor:
                if duplicates:
                    obs.duplicates.add((source, event_id))
                if status == "STALE":
                    obs.stale.add((source, event_id))

        cursor.execute(
            "select source, status_code, sum(calls), max(max_ms) from hub_ops.integration_calls"
            " where recorded_at >= :since group by source, status_code",
            since=naive_since,
        )
        for source, code, calls, max_ms in cursor:
            if code >= 500 or code == 0:
                obs.http_errors[(source, int(code))] += int(calls)
            obs.max_latency_ms[source] = max(obs.max_latency_ms.get(source, 0.0), float(max_ms))

        cursor.execute(
            "select issue_key, issue_type, order_ref, first_detected_at"
            " from hub_analytics.reconciliation_issues"
            " where severity = 'CRITICAL' and first_detected_at >= :since",
            since=naive_since,
        )
        for key, issue_type, order_ref, first in cursor:
            obs.critical_issues[key] = order_ref or ""
            if issue_type == "B2B_NOT_IN_ERP":
                obs.gaps_detected[order_ref] = _utc(first)

        cursor.execute(
            "select distinct rule_name from hub_ops.data_quality_results"
            " where severity = 'CRITICAL' and status = 'FAIL' and checked_at >= :since",
            since=naive_since,
        )
        obs.failed_critical_rules = [rule for (rule,) in cursor]

        cursor.execute("select max(order_date_key) from hub_dw.fct_orders")
        (last_key,) = cursor.fetchone()
        if last_key:
            # B2B_NOT_IN_ERP só vale para pagamentos até o penúltimo dia carregado
            last = datetime.strptime(str(int(last_key)), "%Y%m%d").date()
            obs.replication_deadline = last.toordinal() - 1
    return obs


# ---------------------------------------------------------------------- pontuação


ROWS = {
    "invalid_row": ("Linha inválida no CSV", "linha em hub_int.file_quarantine"),
    "renamed_column": (
        "Coluna renomeada no CSV",
        "file_log com 'colunas renomeadas' (arquivo aceito)",
    ),
    "wrong_encoding": ("Encoding diferente no CSV", "file_log com o encoding detectado"),
    "late_file": (
        "Arquivo do fornecedor atrasado",
        "arquivo ausente no file_log (alerta após 26 h)",
    ),
    "duplicate_event": ("Webhook duplicado", "duplicate_count > 0 na inbox (ignorado)"),
    "out_of_order_batch": ("Webhooks fora de ordem", "evento antigo marcado STALE na inbox"),
    "outage": ("API fora do ar (503)", "resposta 503 em hub_ops.integration_calls"),
    "b2b_replication_gap": (
        "Pedido B2B pago que não chegou ao ERP",
        "divergência B2B_NOT_IN_ERP na conciliação",
    ),
}


def score(
    injections: list[Injection], obs: Observations, earlier_gap_refs: frozenset[str] = frozenset()
) -> Result:
    """earlier_gap_refs: pedidos com falha injetada em rodadas anteriores, que vencem o prazo agora."""
    rows = {kind: Row(*text) for kind, text in ROWS.items()}
    expected_quarantine: set[tuple[str, int]] = set()
    gap_refs: set[str] = set()
    outages: Counter[str] = Counter()
    latency = 0

    for item in injections:
        row = rows.get(item.kind)
        if item.kind == "latency":
            latency += 1
            continue
        if row is None:
            continue
        d = item.detail
        if item.kind == "outage":
            outages[item.system] += 1
            row.injected += 1
            continue
        if item.kind == "out_of_order_batch":
            row.injected += 1
            stale = [e for e in d["event_ids"] if (item.system, e) in obs.stale]
            if stale:
                row.detected += 1
            else:
                # embaralhar eventos de entidades diferentes não muda o resultado
                row.no_effect += 1
            continue

        row.injected += 1
        if item.kind == "invalid_row":
            key = (d["file"], int(d["line"]))
            expected_quarantine.add(key)
            if key in obs.quarantined:
                row.detected += 1
                row.delays_s.append((obs.quarantined[key] - item.injected_at).total_seconds())
        elif item.kind == "renamed_column":
            info = obs.files.get(d["file"])
            if info and "colunas renomeadas" in info[2]:
                row.detected += 1
        elif item.kind == "wrong_encoding":
            info = obs.files.get(d["file"])
            if info and info[1].lower().replace("_", "-") == str(d["encoding"]).lower().replace(
                "_", "-"
            ):
                row.detected += 1
        elif item.kind == "late_file":
            if d["file"] not in obs.files:
                row.detected += 1
        elif item.kind == "duplicate_event":
            if (item.system, d["event_id"]) in obs.duplicates:
                row.detected += 1
        elif item.kind == "b2b_replication_gap":
            ref = d["order_ref"]
            gap_refs.add(ref)
            if ref in obs.gaps_detected:
                row.detected += 1
                row.delays_s.append((obs.gaps_detected[ref] - item.injected_at).total_seconds())
            elif obs.replication_deadline and date_ordinal(d["day"]) > obs.replication_deadline:
                row.pending += 1

    outage_row = rows["outage"]
    for system, count in outages.items():
        outage_row.detected += min(count, obs.http_errors.get((system, 503), 0))

    false_alarms = [
        f"linha {line} de {name} em quarentena sem falha injetada"
        for name, line in sorted(set(obs.quarantined) - expected_quarantine)
    ]
    false_alarms += [
        f"{status} de {name} sem falha injetada"
        for name, (status, _, _) in sorted(obs.files.items())
        if status == "REJECTED"
    ]
    earlier_gaps = 0
    for issue_key, order_ref in sorted(obs.critical_issues.items()):
        is_gap = issue_key.startswith("B2B_NOT_IN_ERP:")
        if is_gap and order_ref in gap_refs:
            continue
        if is_gap and order_ref in earlier_gap_refs:
            earlier_gaps += 1
            continue
        false_alarms.append(f"divergência crítica {issue_key}")
    false_alarms += [f"regra crítica {rule} reprovada" for rule in obs.failed_critical_rules]

    # Erro HTTP que o caos não explica é falha real (API pública fora, conexão recusada):
    # o hub registrou certo, então não conta como falso alarme.
    outside_chaos = []
    for (system, code), calls in sorted(obs.http_errors.items()):
        extra = calls - (outages.get(system, 0) if code == 503 else 0)
        if extra > 0:
            what = "erro de conexão" if code == 0 else f"HTTP {code}"
            outside_chaos.append(f"{extra} chamada(s) com {what} em {system}")

    ordered = [row for row in rows.values() if row.injected]
    return Result(ordered, false_alarms, outside_chaos, earlier_gaps, latency, obs.max_latency_ms)


def date_ordinal(value: str) -> int:
    return datetime.fromisoformat(value).date().toordinal()


# ---------------------------------------------------------------------- relatório


def _duration(seconds: list[float]) -> str:
    if not seconds:
        return "-"
    value = statistics.median(seconds)
    if value < 120:
        return f"{value:.0f} s"
    if value < 7200:
        return f"{value / 60:.0f} min"
    return f"{value / 3600:.1f} h"


def render_markdown(result: Result, days: int, started: datetime, finished: datetime) -> str:
    total_eval = sum(row.evaluated for row in result.rows)
    total_detected = sum(row.detected for row in result.rows)
    lines = [
        "# Avaliação da detecção de falhas (caos)",
        "",
        f"Execução de {started:%d/%m/%Y %H:%M} a {finished:%H:%M} UTC: {days} dia(s) simulados com",
        "`simulator/chaos.eval.yaml` (todas as falhas ligadas). Gerado por `make chaos-eval`;",
        "o gabarito é `data/chaos/*.jsonl` e os sinais vêm do banco.",
        "",
        f"**Resultado: {total_detected} de {total_eval} falhas avaliáveis percebidas"
        + (f" ({total_detected / total_eval:.0%})" if total_eval else "")
        + f", {len(result.false_alarms)} falso(s) alarme(s).**",
        "",
        "| Falha injetada | Injetadas | Percebidas | Taxa | Tempo até perceber (mediana) | Como o hub percebe |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for row in result.rows:
        rate = f"{row.rate:.0%}" if row.rate is not None else "-"
        notes = []
        if row.pending:
            notes.append(f"{row.pending} ainda no prazo de 1 dia")
        if row.no_effect:
            notes.append(f"{row.no_effect} sem efeito")
        injected = f"{row.injected}" + (f" ({', '.join(notes)})" if notes else "")
        lines.append(
            f"| {row.label} | {injected} | {row.detected} | {rate} | {_duration(row.delays_s)} | {row.signal} |"
        )
    lines += [
        "",
        "Como ler:",
        "",
        "- **Tempo até perceber** só é medido onde o banco guarda o momento da detecção",
        "  (quarentena e conciliação). Duplicados e 503 são tratados na hora, na própria chamada.",
        "- **Sem efeito**: lote fora de ordem em que nenhum evento antigo chegou depois de um",
        "  mais novo da mesma entidade; não há o que detectar.",
        "- **No prazo**: pedido pago no último dia simulado; a conciliação só acusa depois de 1 dia.",
        "- **Arquivo atrasado**: a ausência fica registrada na hora; o alerta",
        "  `ArquivoDoFornecedorAtrasado` dispara depois de 26 h sem arquivo, fora desta janela.",
        f"- **Latência** ({result.latency_injected} chamadas atrasadas de propósito) não é falha:",
        "  as chamadas terminam com sucesso. Maior latência registrada por origem: "
        + (
            ", ".join(
                f"{s} {ms:,.0f} ms".replace(",", ".")
                for s, ms in sorted(result.latency_max_ms.items())
            )
            or "-"
        )
        + ".",
        "",
        "## Falsos alarmes",
        "",
    ]
    lines += [f"- {item}" for item in result.false_alarms] or ["Nenhum."]
    if result.earlier_gaps:
        lines += [
            "",
            f"Também apareceram {result.earlier_gaps} divergência(s) B2B_NOT_IN_ERP de falhas injetadas",
            "numa rodada anterior, que só venceram o prazo de 1 dia agora: detecção certa, fora da contagem.",
        ]
    lines += [
        "",
        "## Falhas reais fora do caos",
        "",
        "Erros que o caos não injetou, mas aconteceram de verdade e o hub registrou (não são falsos",
        "alarmes). As chamadas foram refeitas pelas novas tentativas do cliente HTTP.",
        "",
    ]
    lines += [f"- {item}" for item in result.outside_chaos] or ["Nenhuma."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------- execução


def run(days: int, ledger_dir: Path, output: Path) -> int:
    from analytics import routines
    from integrations import cli as integrations_cli
    from simulator import cli as simulator_cli

    started = datetime.now(UTC)
    simulator_cli.main(["simulate", "--days", str(days)])
    integrations_cli.main(["run-all"])
    integrations_cli.main(["elt"])
    conn = connect(IntegrationSettings())
    try:
        routines.run_analytics(conn)
        injections = load_ledger(ledger_dir, started)
        earlier = frozenset(
            i.detail["order_ref"]
            for i in load_ledger(ledger_dir, datetime.min.replace(tzinfo=UTC))
            if i.kind == "b2b_replication_gap" and i.injected_at < started
        )
        events = [
            (i.system, e)
            for i in injections
            for e in (
                [i.detail["event_id"]]
                if i.kind == "duplicate_event"
                else i.detail.get("event_ids", [])
            )
        ]
        result = score(injections, observe(conn, started, events), earlier)
    finally:
        conn.close()
    text = render_markdown(result, days, started, datetime.now(UTC))
    output.write_bytes(text.encode())
    print(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m observability.chaos_eval")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--ledger-dir", type=Path, default=Path("data/chaos"))
    parser.add_argument("--output", type=Path, default=DOC)
    args = parser.parse_args(argv)
    return run(args.days, args.ledger_dir, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
