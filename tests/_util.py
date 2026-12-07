"""Utilitários partilhados pelos testes da music-agent-skill."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
DATA_DIR = SCRIPTS_DIR / "music_agent" / "data"
MUSIC = SCRIPTS_DIR / "music.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def load_example_blueprint(name: str = "example-nes-boss.json") -> dict:
    path = DATA_DIR / "blueprints" / name
    return json.loads(path.read_text(encoding="utf-8"))


def copy_example_blueprint(name: str, destination: Path) -> Path:
    path = DATA_DIR / "blueprints" / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(path.read_bytes())
    return destination


def run_cli(
    *args: str,
    timeout: int = 300,
    env_extra: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    """Roda a CLI com HOME/estado isolados (nunca lê credenciais reais)."""
    with tempfile.TemporaryDirectory(prefix="music-agent-cli-home-") as home:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["HOME"] = home
        env["USERPROFILE"] = home
        env["MUSIC_AGENT_STATE_DIR"] = str(Path(home) / "state")
        env["MUSIC_AGENT_CONFIG_DIR"] = str(Path(home) / "config")
        for key in ("OPENROUTER_API_KEY", "OPENROUTER_KEY", "OPENROUTER_KEY_FILE"):
            env.pop(key, None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(MUSIC), *args],
            cwd=str(cwd or REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )


def cli_json(*args: str, timeout: int = 300, env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    result = run_cli(*args, timeout=timeout, env_extra=env_extra)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"stdout não é JSON ({exc}).\nstdout={result.stdout[:2000]}\nstderr={result.stderr[:2000]}"
        ) from exc
    return result.returncode, payload


class TempDirTestCase(unittest.TestCase):
    """Caso de teste com diretório temporário próprio e estado isolado."""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory(prefix="music-agent-test-")
        self.tmp = Path(self._tmp.name)
        self._old_env = {
            key: os.environ.get(key)
            for key in ("MUSIC_AGENT_STATE_DIR", "MUSIC_AGENT_CONFIG_DIR", "HOME")
        }
        os.environ["MUSIC_AGENT_STATE_DIR"] = str(self.tmp / "state")
        os.environ["MUSIC_AGENT_CONFIG_DIR"] = str(self.tmp / "config")

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
        super().tearDown()
