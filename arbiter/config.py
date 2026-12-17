"""Carga y valida arbiter.toml (solo stdlib: tomllib)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Provider:
    name: str
    base_url: str
    model: str
    api_key_env: str = ""
    input_usd_per_mtok: float = 0.0
    output_usd_per_mtok: float = 0.0
    timeout: int = 600
    temperature: float = 0.1
    max_tokens: int = 4096

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "") if self.api_key_env else ""

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.input_usd_per_mtok + completion_tokens * self.output_usd_per_mtok) / 1_000_000


@dataclass
class Check:
    name: str
    cmd: str
    weight: float = 1.0
    required: bool = False
    timeout: int = 300


@dataclass
class Scoring:
    static_weight: float = 0.4
    review_weight: float = 0.6
    promote_threshold: float = 7.0  # escala 0-10
    tie_margin: float = 0.5
    max_code_chars: int = 60_000
    escalate_on_critical: bool = True


@dataclass
class Budget:
    monthly_usd: float = 5.0
    ledger: str = ".arbiter/ledger.jsonl"


@dataclass
class Config:
    providers: dict[str, Provider] = field(default_factory=dict)
    reviewers: list[str] = field(default_factory=list)
    auditor: str | None = None
    checks: list[Check] = field(default_factory=list)
    scoring: Scoring = field(default_factory=Scoring)
    budget: Budget = field(default_factory=Budget)
    root: Path = Path(".")

    def provider(self, name: str) -> Provider:
        if name not in self.providers:
            raise KeyError(f"Proveedor '{name}' no definido en [providers]")
        return self.providers[name]


def load_config(path: str | Path) -> Config:
    path = Path(path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))

    providers = {
        name: Provider(name=name, **values) for name, values in data.get("providers", {}).items()
    }
    roles = data.get("roles", {})
    reviewers = roles.get("reviewers", roles.get("reviewer", []))
    if isinstance(reviewers, str):
        reviewers = [reviewers]
    auditor = roles.get("auditor") or None

    for name in [*reviewers, *([auditor] if auditor else [])]:
        if name not in providers:
            raise ValueError(f"[roles] referencia al proveedor '{name}', que no existe en [providers]")

    cfg = Config(
        providers=providers,
        reviewers=list(reviewers),
        auditor=auditor,
        checks=[Check(**c) for c in data.get("checks", [])],
        scoring=Scoring(**data.get("scoring", {})),
        budget=Budget(**data.get("budget", {})),
        root=path.parent.resolve(),
    )
    total = cfg.scoring.static_weight + cfg.scoring.review_weight
    if total <= 0:
        raise ValueError("static_weight + review_weight debe ser > 0")
    return cfg
