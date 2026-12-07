#!/usr/bin/env python3
"""Ponto de entrada da music-agent-skill.

Uso:
    python scripts/music.py <comando> [flags]
    python scripts/music.py --help
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


def _bootstrap() -> int:
    try:
        from music_agent.cli import main
    except ModuleNotFoundError as exc:
        missing = getattr(exc, "name", "") or str(exc)
        if "numpy" in missing:
            print(
                "Erro: NumPy não está instalado — Solução: pip install numpy "
                "(a skill precisa de NumPy para a síntese DSP).",
                file=sys.stderr,
            )
            return 3
        print(f"Erro: falha ao importar a skill ({missing}) — Solução: rode a partir da raiz do repositório.", file=sys.stderr)
        return 3
    return int(main())


if __name__ == "__main__":
    raise SystemExit(_bootstrap())
