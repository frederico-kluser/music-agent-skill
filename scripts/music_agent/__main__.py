"""Permite ``python -m music_agent`` a partir do diretório ``scripts/``."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
