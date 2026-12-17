"""Orquesta: checks (gratis) -> revisores (baratos) -> auditor (de pago, solo si hace falta) -> promoción."""

from __future__ import annotations

import os
import shutil
import statistics
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import llm
from .config import Config
from .ledger import Ledger
from .review import (
    AUDITOR_SYSTEM, REVIEWER_SYSTEM, AuditVerdict, Review, auditor_prompt, format_checks,
    parse_audit, parse_review, reviewer_prompt,
)
from .workspace import Candidate, collect_code, prepare, run_checks

PROMOTED, REJECTED, ESCALATION_NEEDED = "PROMOTED", "REJECTED", "ESCALATION_NEEDED"
DISAGREEMENT_SPREAD = 2.5

ChatFn = Callable[..., llm.LLMResult]


@dataclass
class CandidateResult:
    candidate: Candidate
    code: str
    reviews: list[Review] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.candidate.label

    @property
    def review_score(self) -> float | None:
        vals = [r.score for r in self.reviews if r.score is not None]
        return round(statistics.mean(vals), 2) if vals else None

    @property
    def review_spread(self) -> float:
        vals = [r.score for r in self.reviews if r.score is not None]
        return max(vals) - min(vals) if len(vals) > 1 else 0.0

    @property
    def critical_issues(self) -> list[str]:
        return [i for r in self.reviews for i in r.critical_issues]

    def final_score(self, sw: float, rw: float) -> float:
        if self.candidate.disqualified:
            return 0.0
        rs = self.review_score
        if rs is None:
            return self.candidate.static_score
        return round((sw * self.candidate.static_score + rw * rs) / (sw + rw), 2)


@dataclass
class RunResult:
    run_id: str
    task: str
    results: list[CandidateResult]
    ranking: list[tuple[str, float]]
    decision: str
    winner: str | None
    escalation_reasons: list[str]
    audit: AuditVerdict | None
    audit_skipped_reason: str | None
    promoted_path: Path | None
    run_dir: Path
    cost_usd: float
    notes: list[str] = field(default_factory=list)


def run(
    cfg: Config,
    task: str,
    candidates: list[tuple[str, Path]],
    *,
    overlay: Path | None = None,
    promote_dir: Path | None = None,
    use_review: bool = True,
    audit_mode: str = "auto",  # auto | always | never
    state_dir: Path | None = None,
    chat: ChatFn = llm.chat,
) -> RunResult:
    if not candidates:
        raise ValueError("Se necesita al menos un candidato")
    labels = [l for l, _ in candidates]
    if len(set(labels)) != len(labels):
        raise ValueError("Las etiquetas de candidatos deben ser únicas")

    state_dir = state_dir or (cfg.root / ".arbiter")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_dir = state_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    # Workspaces fuera del repo: así ningún pyproject/conftest padre contamina los checks.
    ws_base = Path(tempfile.mkdtemp(prefix=f"arbiter-{run_id}-"))
    try:
        return _run(cfg, task, candidates, overlay, promote_dir, use_review, audit_mode, chat,
                    run_id, run_dir, ws_base)
    finally:
        if not os.environ.get("ARBITER_KEEP_WS"):
            shutil.rmtree(ws_base, ignore_errors=True)


def _run(cfg, task, candidates, overlay, promote_dir, use_review, audit_mode, chat,
         run_id, run_dir, ws_base) -> RunResult:
    ledger = Ledger(_resolve(cfg.root, cfg.budget.ledger), cfg.budget.monthly_usd)
    sc = cfg.scoring
    notes: list[str] = []
    spent = 0.0

    # 1) Checks deterministas (coste 0)
    results: list[CandidateResult] = []
    for label, src in candidates:
        cand = Candidate(label=label, source=src.resolve())
        prepare(cand, ws_base, overlay)
        run_checks(cand, cfg.checks)
        # El revisor ve el código del candidato original, no los tests ocultos del overlay.
        if cand.source.is_dir():
            code = collect_code(cand.source, sc.max_code_chars)
        else:
            body = cand.source.read_text(encoding="utf-8", errors="replace")[: sc.max_code_chars]
            code = f"===== {cand.source.name} =====\n{body}\n"
        results.append(CandidateResult(candidate=cand, code=code))

    viable = [r for r in results if not r.candidate.disqualified]

    # 2) Revisores baratos (solo candidatos que pasan los checks obligatorios)
    if use_review and cfg.reviewers:
        for r in viable:
            for name in cfg.reviewers:
                prov = cfg.provider(name)
                prompt = reviewer_prompt(task, r.label, r.code, r.candidate.checks)
                est = prov.cost(len(REVIEWER_SYSTEM + prompt) // 4, prov.max_tokens)
                if est > 0 and not ledger.can_spend(est):
                    notes.append(f"Revisor {name} omitido para {r.label}: presupuesto insuficiente")
                    continue
                try:
                    res = chat(prov, REVIEWER_SYSTEM, prompt)
                    spent += res.cost_usd
                    ledger.record(run_id=run_id, provider=name, role="reviewer", candidate=r.label,
                                  prompt_tokens=res.prompt_tokens, completion_tokens=res.completion_tokens,
                                  cost_usd=res.cost_usd)
                    r.reviews.append(parse_review(name, llm.extract_json(res.text), res.cost_usd))
                except (llm.LLMError, ValueError) as e:
                    r.reviews.append(Review(provider=name, error=str(e)))
                    notes.append(f"Revisor {name} falló en {r.label}: {e}")
    elif use_review:
        notes.append("No hay revisores configurados en [roles]; solo se usan los checks")

    ranking = sorted(((r.label, r.final_score(sc.static_weight, sc.review_weight)) for r in results),
                     key=lambda x: x[1], reverse=True)
    by_label = {r.label: r for r in results}

    # 3) ¿Hay que escalar?
    reasons: list[str] = []
    if not viable:
        reasons_text = "Todos los candidatos fallaron un check obligatorio"
        return _finish(cfg, run_id, task, results, ranking, REJECTED, None, [reasons_text], None,
                       "nada que auditar", None, run_dir, spent, notes)

    best_label, best_score = next((l, s) for l, s in ranking if not by_label[l].candidate.disqualified)
    best = by_label[best_label]
    viable_ranked = [(l, s) for l, s in ranking if not by_label[l].candidate.disqualified]

    if audit_mode == "always":
        reasons.append("auditoría forzada (--audit always)")
    if best_score < sc.promote_threshold:
        reasons.append(f"mejor puntaje {best_score} < umbral {sc.promote_threshold}")
    if len(viable_ranked) > 1 and viable_ranked[0][1] - viable_ranked[1][1] < sc.tie_margin:
        reasons.append(f"empate técnico entre {viable_ranked[0][0]} y {viable_ranked[1][0]} "
                       f"(diferencia < {sc.tie_margin})")
    if sc.escalate_on_critical and best.critical_issues:
        reasons.append(f"el revisor marcó problemas críticos en {best_label}")
    if any(r.review_spread >= DISAGREEMENT_SPREAD for r in viable):
        reasons.append("los revisores no coinciden entre sí")
    if use_review and cfg.reviewers and all(rv.score is None for r in viable for rv in r.reviews):
        reasons.append("ningún revisor produjo una evaluación válida")

    # 4) Auditor de pago
    audit: AuditVerdict | None = None
    skipped: str | None = None
    if reasons:
        if audit_mode == "never":
            skipped = "auditoría desactivada (--audit never)"
        elif not cfg.auditor:
            skipped = "no hay auditor configurado en [roles]"
        else:
            prov = cfg.provider(cfg.auditor)
            payload = [{
                "label": r.label, "static_score": r.candidate.static_score, "review_score": r.review_score,
                "checks_text": format_checks(r.candidate.checks),
                "review_summary": " | ".join(rv.summary for rv in r.reviews if rv.summary) or "(sin revisión)",
                "critical": "; ".join(r.critical_issues), "code": r.code,
            } for r in viable]
            prompt = auditor_prompt(task, payload)
            est = prov.cost(len(AUDITOR_SYSTEM + prompt) // 4, prov.max_tokens)
            if not ledger.can_spend(est):
                skipped = (f"presupuesto insuficiente: estimado ${est:.4f}, quedan ${ledger.remaining():.4f} "
                           f"de ${cfg.budget.monthly_usd} este mes")
            else:
                try:
                    res = chat(prov, AUDITOR_SYSTEM, prompt)
                    spent += res.cost_usd
                    ledger.record(run_id=run_id, provider=cfg.auditor, role="auditor", candidate="*",
                                  prompt_tokens=res.prompt_tokens, completion_tokens=res.completion_tokens,
                                  cost_usd=res.cost_usd)
                    audit = parse_audit(cfg.auditor, llm.extract_json(res.text), [r.label for r in viable],
                                        res.cost_usd)
                except (llm.LLMError, ValueError) as e:
                    skipped = f"el auditor falló: {e}"

    # 5) Decisión
    if audit is not None:
        decision, winner = (PROMOTED, audit.winner) if audit.winner else (REJECTED, None)
    elif reasons:
        decision, winner = ESCALATION_NEEDED, None
    else:
        decision, winner = PROMOTED, best_label

    promoted_path = None
    if decision == PROMOTED and winner and promote_dir:
        promoted_path = _promote(by_label[winner].candidate, promote_dir, run_id)

    return _finish(cfg, run_id, task, results, ranking, decision, winner, reasons, audit, skipped,
                   promoted_path, run_dir, spent, notes)


def _finish(cfg, run_id, task, results, ranking, decision, winner, reasons, audit, skipped,
            promoted_path, run_dir, spent, notes) -> RunResult:
    return RunResult(
        run_id=run_id, task=task, results=results, ranking=ranking, decision=decision, winner=winner,
        escalation_reasons=reasons, audit=audit, audit_skipped_reason=skipped if reasons else None,
        promoted_path=promoted_path, run_dir=run_dir, cost_usd=round(spent, 6), notes=notes,
    )


def _promote(cand: Candidate, promote_dir: Path, run_id: str) -> Path:
    dest = promote_dir / f"{run_id}-{cand.label}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if cand.source.is_dir():
        shutil.copytree(cand.source, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
    else:
        dest.mkdir()
        shutil.copy2(cand.source, dest / cand.source.name)
    return dest


def _resolve(root: Path, p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else root / path
