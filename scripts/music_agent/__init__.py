"""music-agent-skill — composição e geração de músicas de games via OpenRouter.

Pacote interno da skill. Ponto de entrada público: ``scripts/music.py``.
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

__version__ = "0.1.2"  # x-release-please-version

# Raiz do repositório/skill quando existe (checkout); em wheel instalado a raiz
# é o próprio pacote e os documentos podem não acompanhar o console script.
_PACKAGE_ROOT = Path(__file__).resolve().parent
_REPO_ROOT: Path | None = None
for _parent in Path(__file__).resolve().parents:
    if (
        (_parent / "scripts" / "music_agent") == _PACKAGE_ROOT
        and (_parent / "SKILL.md").is_file()
        and (_parent / "pyproject.toml").is_file()
    ):
        _REPO_ROOT = _parent
        break
SKILL_ROOT = _REPO_ROOT or _PACKAGE_ROOT
ASSETS_DIR = (SKILL_ROOT / "assets") if (SKILL_ROOT / "assets").is_dir() else (_PACKAGE_ROOT / "data")
REFERENCES_DIR = (SKILL_ROOT / "references") if (SKILL_ROOT / "references").is_dir() else _PACKAGE_ROOT
DEFAULT_OUTPUT_DIR = Path.cwd() / "output"

APP_URL = os.environ.get("OPENROUTER_APP_URL", "https://github.com/frederico-kluser/music-agent-skill")
APP_TITLE = os.environ.get("OPENROUTER_APP_TITLE", "music-agent-skill")
OPENROUTER_BASE = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")

MANIFEST_VERSION = 2
STATE_VERSION = 2


def _platform_config_dir() -> Path:
    if os.environ.get("MUSIC_AGENT_CONFIG_DIR"):
        return Path(os.environ["MUSIC_AGENT_CONFIG_DIR"]).expanduser()
    if platform.system() == "Windows":
        base = os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        return Path(base) / "music-agent-skill"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "music-agent-skill"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "music-agent-skill"


def _platform_state_dir() -> Path:
    if os.environ.get("MUSIC_AGENT_STATE_DIR"):
        return Path(os.environ["MUSIC_AGENT_STATE_DIR"]).expanduser()
    if platform.system() == "Windows":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "music-agent-skill" / "state"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "music-agent-skill" / "state"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "music-agent-skill"


def config_dir() -> Path:
    return _platform_config_dir()


def state_dir() -> Path:
    return _platform_state_dir()


def ensure_state_dir() -> Path:
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def python_ok() -> bool:
    return sys.version_info >= (3, 10)


def mask_secret(secret: str) -> str:
    """Mascara um segredo para logs: nunca expõe o valor completo."""
    if not secret:
        return ""
    if len(secret) <= 12:
        return "*" * len(secret)
    return f"{secret[:9]}...{secret[-4:]}"
