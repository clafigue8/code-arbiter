"""Prepara un espacio de trabajo aislado por candidato y ejecuta los checks deterministas (coste 0)."""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Check

IGNORED = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
TEXT_EXT = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".rb", ".php", ".swift", ".sh", ".sql", ".html", ".css", ".toml", ".yaml", ".yml", ".json", ".md", ".txt",
}


@dataclass
class CheckResult:
    name: str
    passed: bool
    weight: float
    required: bool
    returncode: int
    seconds: float
    output: str


@dataclass
class Candidate:
    label: str
    source: Path
    workspace: Path | None = None
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def disqualified(self) -> bool:
        return any(c.required and not c.passed for c in self.checks)

    @property
    def static_score(self) -> float:
        """0-10 según el peso de los checks que pasan. Sin checks = 10 (neutral)."""
        total = sum(c.weight for c in self.checks)
        if total == 0:
            return 10.0
        return round(10 * sum(c.weight for c in self.checks if c.passed) / total, 2)


def prepare(candidate: Candidate, base: Path, overlay: Path | None) -> Path:
    ws = base / candidate.label
    if ws.exists():
        shutil.rmtree(ws)
    if candidate.source.is_dir():
        shutil.copytree(candidate.source, ws, ignore=shutil.ignore_patterns(*IGNORED))
    else:
        ws.mkdir(parents=True)
        shutil.copy2(candidate.source, ws / candidate.source.name)
    if overlay:
        # Tests "ocultos" del usuario: se copian encima, el candidato no puede reescribirlos.
        shutil.copytree(overlay, ws, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*IGNORED))
    candidate.workspace = ws
    return ws


def run_checks(candidate: Candidate, checks: list[Check]) -> None:
    assert candidate.workspace is not None
    for chk in checks:
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                chk.cmd, shell=True, cwd=candidate.workspace, capture_output=True, text=True, timeout=chk.timeout
            )
            rc, out = proc.returncode, (proc.stdout + proc.stderr)
        except subprocess.TimeoutExpired as e:
            rc, out = -1, f"TIMEOUT tras {chk.timeout}s\n{(e.stdout or '')!s}"
        candidate.checks.append(
            CheckResult(
                name=chk.name,
                passed=rc == 0,
                weight=chk.weight,
                required=chk.required,
                returncode=rc,
                seconds=round(time.monotonic() - t0, 2),
                output=out[-4000:],
            )
        )


def collect_code(root: Path, max_chars: int, exclude: Path | None = None) -> str:
    """Concatena los archivos de texto del candidato para el revisor (truncado a max_chars)."""
    parts: list[str] = []
    used = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file() or any(part in IGNORED for part in p.parts):
            continue
        if p.suffix.lower() not in TEXT_EXT:
            continue
        if exclude and _is_relative_to(p, exclude):
            continue
        rel = p.relative_to(root)
        body = p.read_text(encoding="utf-8", errors="replace")
        chunk = f"===== {rel} =====\n{body}\n"
        if used + len(chunk) > max_chars:
            parts.append(f"===== [TRUNCADO: quedan archivos sin mostrar, límite {max_chars} chars] =====\n")
            break
        parts.append(chunk)
        used += len(chunk)
    return "".join(parts)


def _is_relative_to(p: Path, base: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False
