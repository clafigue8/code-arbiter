import json
from pathlib import Path

import pytest

from arbiter import llm
from arbiter.cli import main
from arbiter.config import load_config
from arbiter.ledger import Ledger
from arbiter.pipeline import ESCALATION_NEEDED, PROMOTED, REJECTED, run

EX = Path(__file__).resolve().parent.parent / "examples"
TASK = (EX / "task.md").read_text(encoding="utf-8")
GOOD = ("qwen", EX / "candidates" / "qwen-local")
BAD = ("deepseek", EX / "candidates" / "deepseek-go")
OVERLAY = EX / "hidden_tests"


def write_cfg(tmp_path: Path, *, reviewers=("cheap",), auditor="paid", budget=1.0,
              auditor_price=10.0, extra_scoring="") -> Path:
    cfg = f"""
[budget]
monthly_usd = {budget}
ledger = "ledger.jsonl"

[scoring]
promote_threshold = 7.0
tie_margin = 0.5
{extra_scoring}

[[checks]]
name = "tests"
cmd = "python -m pytest -q -p no:cacheprovider"
weight = 3
required = true

[providers.cheap]
base_url = "http://localhost:1/v1"
model = "x"

[providers.paid]
base_url = "http://localhost:2/v1"
model = "y"
input_usd_per_mtok = {auditor_price}
output_usd_per_mtok = {auditor_price}
max_tokens = 1000

[roles]
reviewers = {json.dumps(list(reviewers))}
{f'auditor = "{auditor}"' if auditor else ""}
"""
    p = tmp_path / "arbiter.toml"
    p.write_text(cfg, encoding="utf-8")
    return p


class FakeChat:
    """Simula los modelos: el revisor devuelve puntajes por candidato, el auditor un veredicto."""

    def __init__(self, review_scores: dict[str, float], audit: dict | None = None, critical=None):
        self.review_scores = review_scores
        self.audit = audit
        self.critical = critical or {}
        self.calls: list[str] = []

    def __call__(self, provider, system, user):
        self.calls.append(provider.name)
        if "auditor final" in system:
            text = "<think>hmm</think>```json\n" + json.dumps(self.audit) + "\n```"
            return llm.LLMResult(text, 1000, 200, provider.cost(1000, 200))
        label = next(l for l in self.review_scores if f"## Candidato: {l}\n" in user)
        s = self.review_scores[label]
        data = {"scores": {k: s for k in ["correctness", "task_fit", "architecture", "maintainability", "security"]},
                "critical_issues": self.critical.get(label, []), "issues": [], "summary": f"review {label}"}
        return llm.LLMResult("Aquí va:\n" + json.dumps(data), 500, 100, provider.cost(500, 100))


def test_checks_only_disqualifies_buggy_candidate(tmp_path):
    cfg = load_config(write_cfg(tmp_path, reviewers=(), auditor=None))
    r = run(cfg, TASK, [GOOD, BAD], overlay=OVERLAY, promote_dir=tmp_path / "promoted",
            state_dir=tmp_path / ".arbiter")
    by = {c.label: c for c in r.results}
    assert not by["qwen"].candidate.disqualified
    assert by["deepseek"].candidate.disqualified
    assert r.decision == PROMOTED and r.winner == "qwen"
    assert (r.promoted_path / "duration.py").exists()
    # los tests ocultos no se copian al resultado promovido
    assert not (r.promoted_path / "test_duration.py").exists()


def test_all_fail_is_rejected_without_spending(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    fake = FakeChat({})
    r = run(cfg, TASK, [BAD], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert r.decision == REJECTED
    assert fake.calls == []


def test_good_review_promotes_without_auditor(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    fake = FakeChat({"qwen": 9})
    r = run(cfg, TASK, [GOOD, BAD], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert r.decision == PROMOTED and r.winner == "qwen"
    assert "paid" not in fake.calls  # el modelo caro no se tocó
    assert r.escalation_reasons == []


def test_low_score_escalates_and_auditor_decides(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    fake = FakeChat({"qwen": 4}, audit={"winner": "qwen", "confidence": 8, "scores": {"qwen": 7.5},
                                         "reasoning": "ok", "required_fixes": ["docstring"]})
    r = run(cfg, TASK, [GOOD], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert any("umbral" in x for x in r.escalation_reasons)
    assert r.audit and r.audit.winner == "qwen"
    assert r.decision == PROMOTED
    assert r.cost_usd > 0
    led = Ledger(tmp_path / "ledger.jsonl", 1.0)
    assert {e["role"] for e in led.entries()} == {"reviewer", "auditor"}


def test_auditor_can_reject(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    fake = FakeChat({"qwen": 9}, critical={"qwen": ["inyección SQL"]},
                    audit={"winner": None, "confidence": 9, "scores": {}, "reasoning": "no"})
    r = run(cfg, TASK, [GOOD], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert r.decision == REJECTED


def test_budget_blocks_auditor(tmp_path):
    cfg = load_config(write_cfg(tmp_path, budget=0.0001, auditor_price=1000))
    fake = FakeChat({"qwen": 3})
    r = run(cfg, TASK, [GOOD], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert r.decision == ESCALATION_NEEDED
    assert "presupuesto" in r.audit_skipped_reason
    assert "paid" not in fake.calls


def test_tie_escalates(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    other = tmp_path / "qwen2"
    other.mkdir()
    (other / "duration.py").write_text((GOOD[1] / "duration.py").read_text())
    fake = FakeChat({"qwen": 8, "qwen2": 8},
                    audit={"winner": "qwen2", "confidence": 6, "scores": {}, "reasoning": "más simple"})
    r = run(cfg, TASK, [GOOD, ("qwen2", other)], overlay=OVERLAY, state_dir=tmp_path / ".arbiter", chat=fake)
    assert any("empate" in x for x in r.escalation_reasons)
    assert r.winner == "qwen2"


def test_extract_json_variants():
    assert llm.extract_json('bla {"a": {"b": "}"}} fin') == {"a": {"b": "}"}}
    assert llm.extract_json("<think>{no}</think>\n```json\n{\"x\": 1}\n```") == {"x": 1}
    with pytest.raises(ValueError):
        llm.extract_json("sin json")


def test_cli_exit_codes(tmp_path, capsys):
    cfgp = write_cfg(tmp_path, reviewers=(), auditor=None)
    code = main(["-c", str(cfgp), "eval", "-t", str(EX / "task.md"), "--overlay", str(OVERLAY),
                 "--promote-dir", str(tmp_path / "p"), "-q", f"qwen={GOOD[1]}", f"ds={BAD[1]}"])
    assert code == 0
    assert capsys.readouterr().out.startswith("PROMOTED qwen")
    code = main(["-c", str(cfgp), "eval", "-t", "texto", "--overlay", str(OVERLAY), "--no-promote", "-q",
                 f"ds={BAD[1]}"])
    assert code == 1
