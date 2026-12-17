"""Informe Markdown + JSON de una ejecución."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .config import Config
from .pipeline import RunResult

ICON = {"PROMOTED": "✅", "REJECTED": "❌", "ESCALATION_NEEDED": "⚠️"}


def to_markdown(cfg: Config, r: RunResult) -> str:
    sc = cfg.scoring
    by = {c.label: c for c in r.results}
    out = [f"# code-arbiter · {r.run_id}", "",
           f"**Decisión:** {ICON.get(r.decision, '')} {r.decision}" + (f" → `{r.winner}`" if r.winner else ""),
           f"**Coste de esta evaluación:** ${r.cost_usd:.4f}", ""]
    if r.promoted_path:
        out += [f"**Promovido a:** `{r.promoted_path}`", ""]

    out += ["## Ranking", "",
            "| # | Candidato | Checks | Revisor | Final | Estado |",
            "|---|---|---|---|---|---|"]
    for i, (label, score) in enumerate(r.ranking, 1):
        c = by[label]
        rs = "—" if c.review_score is None else f"{c.review_score}"
        state = "descalificado" if c.candidate.disqualified else "ok"
        out.append(f"| {i} | `{label}` | {c.candidate.static_score} | {rs} | **{score}** | {state} |")
    out += ["", f"_Final = {sc.static_weight}·checks + {sc.review_weight}·revisor (normalizado). "
                f"Umbral de promoción: {sc.promote_threshold}._", ""]

    if r.escalation_reasons:
        out += ["## Escalamiento", ""] + [f"- {x}" for x in r.escalation_reasons]
        if r.audit_skipped_reason:
            out += ["", f"**Auditor no ejecutado:** {r.audit_skipped_reason}"]
        out.append("")

    if r.audit:
        a = r.audit
        out += [f"## Veredicto del auditor ({a.provider})", "",
                f"- Ganador: `{a.winner}`  ·  confianza {a.confidence}/10  ·  coste ${a.cost_usd:.4f}",
                f"- Puntajes: " + ", ".join(f"`{k}` {v}" for k, v in a.scores.items()), "",
                a.reasoning, ""]
        if a.required_fixes:
            out += ["**Arreglos requeridos antes de mergear:**"] + [f"- {x}" for x in a.required_fixes] + [""]
        if a.reviewer_disagreements:
            out += ["**Donde el revisor barato se equivocó:**"] + [f"- {x}" for x in a.reviewer_disagreements] + [""]

    out += ["## Detalle por candidato", ""]
    for c in r.results:
        out += [f"### `{c.label}`", "", f"Fuente: `{c.candidate.source}`", ""]
        for chk in c.candidate.checks:
            mark = "✅" if chk.passed else "❌"
            req = " (obligatorio)" if chk.required else ""
            out.append(f"- {mark} **{chk.name}**{req} · {chk.seconds}s")
            if not chk.passed and chk.output.strip():
                tail = "\n".join(chk.output.strip().splitlines()[-15:])
                out += ["", "```", tail, "```"]
        for rv in c.reviews:
            out += ["", f"**Revisión de {rv.provider}**" + (f" · {rv.score}/10" if rv.score is not None else "")]
            if rv.error:
                out.append(f"- error: {rv.error}")
                continue
            out.append(f"- " + ", ".join(f"{k}: {v}" for k, v in rv.scores.items()))
            if rv.summary:
                out.append(f"- {rv.summary}")
            for x in rv.critical_issues:
                out.append(f"- 🔴 {x}")
            for x in rv.issues:
                out.append(f"- {x}")
        out.append("")

    if r.notes:
        out += ["## Notas", ""] + [f"- {n}" for n in r.notes] + [""]
    return "\n".join(out)


def to_json(r: RunResult) -> dict:
    return {
        "run_id": r.run_id,
        "decision": r.decision,
        "winner": r.winner,
        "ranking": [{"label": l, "score": s} for l, s in r.ranking],
        "escalation_reasons": r.escalation_reasons,
        "audit_skipped_reason": r.audit_skipped_reason,
        "audit": asdict(r.audit) if r.audit else None,
        "promoted_path": str(r.promoted_path) if r.promoted_path else None,
        "cost_usd": r.cost_usd,
        "candidates": [
            {
                "label": c.label,
                "source": str(c.candidate.source),
                "disqualified": c.candidate.disqualified,
                "static_score": c.candidate.static_score,
                "review_score": c.review_score,
                "checks": [{k: v for k, v in asdict(x).items() if k != "output"} for x in c.candidate.checks],
                "reviews": [asdict(rv) | {"score": rv.score} for rv in c.reviews],
            }
            for c in r.results
        ],
        "notes": r.notes,
    }


def write(cfg: Config, r: RunResult) -> tuple[Path, Path]:
    md = r.run_dir / "report.md"
    js = r.run_dir / "result.json"
    md.write_text(to_markdown(cfg, r), encoding="utf-8")
    js.write_text(json.dumps(to_json(r), indent=2, ensure_ascii=False), encoding="utf-8")
    if r.promoted_path:
        (r.promoted_path / "ARBITER_REPORT.md").write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
    return md, js
