"""CLI: arbiter eval | arbiter budget | arbiter init"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .ledger import Ledger
from .pipeline import ESCALATION_NEEDED, PROMOTED, run
from .report import to_markdown, write

EXIT = {PROMOTED: 0, "REJECTED": 1, ESCALATION_NEEDED: 2}
EXAMPLE_CONFIG = Path(__file__).resolve().parent / "arbiter.example.toml"


def _parse_candidate(s: str) -> tuple[str, Path]:
    if "=" in s:
        label, path = s.split("=", 1)
    else:
        path = s
        label = Path(s).stem
    p = Path(path)
    if not p.exists():
        raise argparse.ArgumentTypeError(f"no existe: {p}")
    return label.strip(), p


def cmd_eval(a: argparse.Namespace) -> int:
    cfg = load_config(a.config)
    task_path = Path(a.task)
    task = task_path.read_text(encoding="utf-8") if task_path.exists() else a.task
    result = run(
        cfg, task, a.candidate,
        overlay=Path(a.overlay) if a.overlay else None,
        promote_dir=None if a.no_promote else Path(a.promote_dir),
        use_review=not a.no_review,
        audit_mode=a.audit,
    )
    md, js = write(cfg, result)
    if a.quiet:
        print(f"{result.decision} {result.winner or '-'} ${result.cost_usd:.4f} {md}")
    else:
        print(to_markdown(cfg, result))
        print(f"\nInforme: {md}\nJSON:    {js}")
    return EXIT[result.decision]


def cmd_budget(a: argparse.Namespace) -> int:
    cfg = load_config(a.config)
    path = Path(cfg.budget.ledger)
    ledger = Ledger(path if path.is_absolute() else cfg.root / path, cfg.budget.monthly_usd)
    spent = ledger.month_spent()
    print(f"Gastado este mes: ${spent:.4f} de ${cfg.budget.monthly_usd:.2f}  (quedan ${ledger.remaining():.4f})")
    per: dict[tuple[str, str], float] = {}
    for e in ledger.entries():
        key = (e.get("provider", "?"), e.get("role", "?"))
        per[key] = per.get(key, 0.0) + e.get("cost_usd", 0.0)
    for (prov, role), cost in sorted(per.items(), key=lambda x: -x[1]):
        print(f"  {prov:<20} {role:<9} ${cost:.4f}")
    return 0


def cmd_init(a: argparse.Namespace) -> int:
    dest = Path(a.config)
    if dest.exists():
        print(f"{dest} ya existe; no lo sobrescribo.", file=sys.stderr)
        return 1
    shutil.copy(EXAMPLE_CONFIG, dest)
    print(f"Creado {dest}. Edita [providers] y [roles].")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="arbiter", description="Evalúa, compara y promueve código.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-c", "--config", default="arbiter.toml")
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("eval", help="evaluar uno o más candidatos")
    e.add_argument("-t", "--task", required=True, help="archivo con la tarea, o el texto directamente")
    e.add_argument("candidate", nargs="+", type=_parse_candidate,
                   help="etiqueta=ruta (archivo o carpeta). Ej: qwen=./out/qwen deepseek=./out/ds")
    e.add_argument("--overlay", help="carpeta con tests/archivos que se copian encima de cada candidato")
    e.add_argument("--promote-dir", default="promoted")
    e.add_argument("--no-promote", action="store_true", help="solo evaluar, no copiar al ganador")
    e.add_argument("--no-review", action="store_true", help="solo checks deterministas (coste 0)")
    e.add_argument("--audit", choices=["auto", "always", "never"], default="auto")
    e.add_argument("-q", "--quiet", action="store_true", help="una línea de salida (para scripts/harness)")
    e.set_defaults(fn=cmd_eval)

    b = sub.add_parser("budget", help="ver gasto del mes")
    b.set_defaults(fn=cmd_budget)

    i = sub.add_parser("init", help="crear arbiter.toml desde el ejemplo")
    i.set_defaults(fn=cmd_init)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
