"""Utilitários partilhados pelos testes da music-agent-skill."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def load_example_blueprint(name: str = "example-nes-boss.json") -> dict:
    path = REPO_ROOT / "assets" / "blueprints" / name
    return json.loads(path.read_text(encoding="utf-8"))


class TempDirTestCase(unittest.TestCase):
    """Caso de teste com diretório temporário próprio."""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory(prefix="music-agent-test-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        super().tearDown()
