#!/usr/bin/env python3
"""Exemplo programático: gera uma trilha completa sem passar pela CLI.

Uso:
    python examples/generate_theme.py                 # offline, sem chave, US$ 0
    OPENROUTER_API_KEY=... python examples/generate_theme.py --online
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from music_agent import pipeline  # noqa: E402
from music_agent.pipeline import RunOptions  # noqa: E402

DESCRIPTION = (
    "Tema de exploração para uma vila costeira pacífica que guarda ruínas antigas no subsolo, "
    "SNES 16-bit, melancólico e maravilhoso, com camadas adaptativas"
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Exemplo programático da music-agent-skill")
    parser.add_argument("--online", action="store_true", help="usa OpenRouter (custa ~US$ 0,03–0,20)")
    parser.add_argument("--out", default=str(REPO_ROOT / "output" / "exemplo"))
    parser.add_argument("--engine", default="godot", choices=["godot", "unity", "rpgmaker", "unreal", "all"])
    parser.add_argument("--budget-usd", type=float, default=0.25)
    args = parser.parse_args()

    options = RunOptions(
        offline=not args.online,
        out_dir=Path(args.out),
        engine=args.engine,
        stems=True,
        max_revisions=2,
        budget_usd=None if not args.online else args.budget_usd,
    )
    manifest = pipeline.theme(DESCRIPTION, options)
    run_dir = Path(manifest["run_dir"])
    print(f"Título     : {manifest['title']}")
    print(f"Modo       : {manifest['mode']}")
    print(f"Status     : {manifest['status']}")
    print(f"WAV        : {run_dir / manifest['files']['wav']}")
    print(f"OGG        : {run_dir / manifest['files']['ogg'] if manifest['files'].get('ogg') else '-'}")
    print(f"Loop       : {manifest['loop']}")
    print(f"Validação  : {manifest['validation']['score']}")
    print(f"Crítica    : {(manifest.get('critique') or {}).get('score_1_to_10')}/10")
    print(f"Custo      : US$ {manifest['usage']['cost_usd']:.4f} (estimado {manifest['usage'].get('assumed_usd', 0):.4f})")
    print(f"Manifesto  : {run_dir / 'run.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
