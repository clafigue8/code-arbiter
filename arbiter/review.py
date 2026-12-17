"""Prompts y parseo para el revisor (barato) y el auditor (de pago)."""

from __future__ import annotations

from dataclasses import dataclass, field

CRITERIA = {
    "correctness": "¿Hace lo que pide la tarea? Bugs, casos borde, errores lógicos.",
    "task_fit": "¿Cumple TODOS los requisitos de la tarea sin inventar alcance?",
    "architecture": "Separación de responsabilidades, acoplamiento, encaje en un proyecto que va a crecer.",
    "maintainability": "Legibilidad, nombres, duplicación, facilidad de cambio.",
    "security": "Entradas no validadas, inyección, secretos, manejo de errores peligroso.",
}

REVIEWER_SYSTEM = """Eres un revisor de código senior y estricto. Evalúas UN candidato contra una tarea.
No reescribas el código. Responde SOLO con un objeto JSON, sin texto adicional, con esta forma:
{
  "scores": {"correctness": 0-10, "task_fit": 0-10, "architecture": 0-10, "maintainability": 0-10, "security": 0-10},
  "critical_issues": ["problemas que impiden aceptar el código (vacío si no hay)"],
  "issues": ["problemas menores"],
  "summary": "2-3 frases"
}
Criterios:
""" + "\n".join(f"- {k}: {v}" for k, v in CRITERIA.items())

AUDITOR_SYSTEM = """Eres el auditor final (arquitecto / project manager técnico). Varios candidatos generados por
modelos distintos intentan resolver la misma tarea. Ya tienes los resultados de checks automáticos y de un
revisor más barato, que puede equivocarse. Tu trabajo: decidir cuál promover, o ninguno.
Piensa en el proyecto a largo plazo, no solo en si pasa los tests.
Responde SOLO con un objeto JSON:
{
  "winner": "<label del candidato o null si ninguno es aceptable>",
  "confidence": 0-10,
  "scores": {"<label>": 0-10, ...},
  "reasoning": "por qué",
  "required_fixes": ["cambios necesarios antes de mergear el ganador (vacío si ninguno)"],
  "reviewer_disagreements": ["dónde el revisor barato se equivocó, si aplica"]
}"""


@dataclass
class Review:
    provider: str
    scores: dict[str, float] = field(default_factory=dict)
    critical_issues: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    summary: str = ""
    cost_usd: float = 0.0
    error: str | None = None

    @property
    def score(self) -> float | None:
        keys = [k for k in CRITERIA if k in self.scores]
        if not keys:
            return None
        # correctness pesa doble: un código bonito que no funciona no sirve.
        w = {k: (2 if k == "correctness" else 1) for k in keys}
        weighted = sum(self.scores[k] * w[k] for k in keys)
        return round(_clamp(weighted / sum(w.values())), 2)


@dataclass
class AuditVerdict:
    provider: str
    winner: str | None
    confidence: float
    scores: dict[str, float]
    reasoning: str
    required_fixes: list[str]
    reviewer_disagreements: list[str]
    cost_usd: float = 0.0


def _clamp(x: float) -> float:
    return max(0.0, min(10.0, x))


def format_checks(checks) -> str:
    if not checks:
        return "(sin checks configurados)"
    lines = []
    for c in checks:
        status = "PASS" if c.passed else "FAIL"
        req = " [obligatorio]" if c.required else ""
        lines.append(f"- {c.name}{req}: {status} (rc={c.returncode})")
        if not c.passed and c.output.strip():
            lines.append("  salida (final):\n" + "\n".join("    " + l for l in c.output.strip().splitlines()[-25:]))
    return "\n".join(lines)


def reviewer_prompt(task: str, label: str, code: str, checks) -> str:
    return (
        f"## Tarea\n{task.strip()}\n\n"
        f"## Candidato: {label}\n{code}\n\n"
        f"## Resultados de checks automáticos\n{format_checks(checks)}\n"
    )


def parse_review(provider: str, data: dict, cost: float) -> Review:
    raw = data.get("scores") or {}
    scores = {}
    for k in CRITERIA:
        if k in raw:
            try:
                scores[k] = _clamp(float(raw[k]))
            except (TypeError, ValueError):
                pass
    return Review(
        provider=provider,
        scores=scores,
        critical_issues=[str(x) for x in data.get("critical_issues") or [] if str(x).strip()],
        issues=[str(x) for x in data.get("issues") or []],
        summary=str(data.get("summary", "")),
        cost_usd=cost,
    )


def auditor_prompt(task: str, candidates: list[dict]) -> str:
    out = [f"## Tarea\n{task.strip()}\n"]
    for c in candidates:
        out.append(
            f"\n## Candidato: {c['label']}\n"
            f"Puntaje checks: {c['static_score']}/10 | Puntaje revisor: {c['review_score']}\n"
            f"Checks:\n{c['checks_text']}\n"
            f"Revisor dijo: {c['review_summary']}\n"
            f"Problemas críticos según revisor: {c['critical'] or 'ninguno'}\n"
            f"### Código\n{c['code']}\n"
        )
    return "".join(out)


def parse_audit(provider: str, data: dict, labels: list[str], cost: float) -> AuditVerdict:
    winner = data.get("winner")
    if winner in ("", "null", "none", "None"):
        winner = None
    if winner is not None and winner not in labels:
        winner = None
    scores = {}
    for k, v in (data.get("scores") or {}).items():
        try:
            scores[str(k)] = _clamp(float(v))
        except (TypeError, ValueError):
            pass
    try:
        conf = _clamp(float(data.get("confidence", 0)))
    except (TypeError, ValueError):
        conf = 0.0
    return AuditVerdict(
        provider=provider,
        winner=winner,
        confidence=conf,
        scores=scores,
        reasoning=str(data.get("reasoning", "")),
        required_fixes=[str(x) for x in data.get("required_fixes") or []],
        reviewer_disagreements=[str(x) for x in data.get("reviewer_disagreements") or []],
        cost_usd=cost,
    )
