"""Avaliação da busca: perguntas com a categoria esperada, acerto entre os 3 primeiros."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ai_ready.search import Match

# Perguntas como um comprador de farmácia escreveria, e a categoria que deveria aparecer.
QUESTIONS: tuple[tuple[str, str], ...] = (
    ("dipirona", "ANALGESICO"),
    ("remédio para dor de cabeça", "ANALGESICO"),
    ("antibiótico para infecção", "ANTIBIOTICO"),
    ("amoxicilina", "ANTIBIOTICO"),
    ("pressão alta", "ANTI_HIPERTENSIVO"),
    ("losartana", "ANTI_HIPERTENSIVO"),
    ("colesterol alto", "HIPOLIPEMIANTE"),
    ("diabetes", "ANTIDIABETICO"),
    ("falta de ar e asma", "BRONCODILATADOR"),
    ("azia e gastrite", "ANTIULCEROSO"),
    ("alergia e rinite", "ANTIALERGICO"),
    ("ansiedade e insônia", "ANSIOLITICO"),
    ("luva de procedimento", "MATERIAL_HOSPITALAR"),
    ("vitamina", "SUPLEMENTO"),
    ("soro na veia", "SOLUCAO_PARENTERAL"),
    ("trombose", "ANTICOAGULANTE"),
)


@dataclass(frozen=True, slots=True)
class Outcome:
    question: str
    expected: str
    found: tuple[str, ...]

    @property
    def hit(self) -> bool:
        return self.expected in self.found


def evaluate(
    search: Callable[[str], list[Match]], questions: tuple[tuple[str, str], ...] = QUESTIONS
) -> list[Outcome]:
    return [Outcome(q, expected, tuple(m.category for m in search(q))) for q, expected in questions]


def render_markdown(outcomes: list[Outcome], model: str) -> str:
    hits = sum(o.hit for o in outcomes)
    lines = [
        "# Avaliação da busca por similaridade",
        "",
        f"Gerado por `make ai-eval` com o modelo `{model}`. Acerto = a categoria esperada",
        "aparece entre os 3 primeiros resultados.",
        "",
        f"**{hits} de {len(outcomes)} perguntas ({hits / len(outcomes):.0%}).**",
        "",
        "| Pergunta | Esperado | Encontrado (3 primeiros) | Acertou |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {o.question} | {o.expected} | {', '.join(o.found)} | {'sim' if o.hit else 'não'} |"
        for o in outcomes
    ]
    return "\n".join(lines) + "\n"
