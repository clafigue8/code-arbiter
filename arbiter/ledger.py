"""Registro de gasto (JSONL) y control de presupuesto mensual."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class Ledger:
    def __init__(self, path: Path, monthly_usd: float):
        self.path = path
        self.monthly_usd = monthly_usd

    def record(self, *, run_id: str, provider: str, role: str, candidate: str,
               prompt_tokens: int, completion_tokens: int, cost_usd: float) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "run_id": run_id, "provider": provider, "role": role, "candidate": candidate,
            "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
            "cost_usd": round(cost_usd, 6),
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def month_spent(self, month: str | None = None) -> float:
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        return round(sum(e.get("cost_usd", 0.0) for e in self.entries() if e.get("ts", "").startswith(month)), 6)

    def remaining(self) -> float:
        return round(self.monthly_usd - self.month_spent(), 6)

    def can_spend(self, estimate_usd: float) -> bool:
        return self.remaining() >= estimate_usd
