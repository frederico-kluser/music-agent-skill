"""Acesso aos recursos que acompanham o pacote instalado.

Regra de ouro: a CLI instalada **não** pode depender do diretório corrente nem
da pasta ``assets/`` do repositório. Tudo o que é necessário em runtime
(biblioteca de prompts, templates de engine, blueprints de exemplo) vive em
``music_agent/data/`` e é lido por :mod:`importlib.resources`, que funciona em
checkout, instalação editável e wheel não editável.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any, Iterable

from .errors import ResourceError

_PACKAGE = "music_agent"


def data_root() -> Path:
    """Diretório ``data`` da instalação atual (ou do checkout)."""
    try:
        root = resources.files(_PACKAGE) / "data"  # type: ignore[attr-defined]
        path = Path(str(root))
        if path.exists():
            return path
    except (ModuleNotFoundError, TypeError, ValueError):
        # sem importlib.resources para o subpacote: usa o caminho local
        pass
    fallback = Path(__file__).resolve().parent / "data"
    if fallback.exists():
        return fallback
    raise ResourceError(
        "recursos empacotados ausentes; instale o pacote ou rode a partir do checkout",
        hint="python -m pip install . (inclui music_agent/data)",
    )


def read_text(relative: str) -> str:
    path = data_root() / relative
    if not path.is_file():
        raise ResourceError(f"recurso ausente: {relative}", hint="reinstale o pacote")
    return path.read_text(encoding="utf-8")


def read_json(relative: str) -> Any:
    try:
        return json.loads(read_text(relative))
    except json.JSONDecodeError as exc:
        raise ResourceError(f"recurso corrompido: {relative}", hint=str(exc)) from exc


def list_relatives(relative: str, pattern: str = "*") -> list[str]:
    directory = data_root() / relative
    if not directory.is_dir():
        return []
    return sorted(path.name for path in directory.glob(pattern) if path.is_file())


def prompt_library() -> list[dict[str, Any]]:
    """Carrega ``data/prompts/library.json`` validando os campos usados."""
    raw = read_json("prompts/library.json")
    if isinstance(raw, dict):
        version = raw.get("version")
        if version not in (1, 2):
            raise ResourceError(f"versão de biblioteca desconhecida: {version!r}")
        raw = raw.get("prompts")
    if not isinstance(raw, list) or not raw:
        raise ResourceError("biblioteca de prompts vazia ou inválida")
    library: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ResourceError(f"prompt #{index} não é objeto")
        prompt_id = str(item.get("id") or "").strip()
        if not prompt_id or prompt_id in seen:
            raise ResourceError(f"prompt #{index} sem id único ({prompt_id!r})")
        seen.add(prompt_id)
        for required in ("symbolic_prompt", "title", "style"):
            if not str(item.get(required) or "").strip():
                raise ResourceError(f"prompt {prompt_id!r} sem {required}")
        beat_unit = int(item.get("beat_unit", 4) or 4)
        if beat_unit not in (2, 4, 8, 16):
            raise ResourceError(f"prompt {prompt_id!r}: beat_unit inválido {beat_unit}")
        item.setdefault("beat_unit", beat_unit)
        item.setdefault("loop_type", "loop")
        item.setdefault("intro_bars", 0)
        item.setdefault("loop_bars", 8)
        library.append(item)
    return library


def engine_template(name: str) -> str:
    name = (name or "").strip().lower()
    if name not in ("godot", "unity", "rpgmaker", "unreal"):
        raise ResourceError(f"template de engine desconhecido: {name!r}")
    return read_text(f"engine-templates/{name}.md")


def blueprint_path(name: str) -> Path:
    path = data_root() / "blueprints" / name
    if not path.is_file():
        raise ResourceError(f"blueprint de exemplo ausente: {name}")
    return path


def blueprint_examples() -> list[str]:
    return list_relatives("blueprints", "*.json")


def iter_runtime_files() -> Iterable[Path]:
    root = data_root()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path


def installed_package_root() -> Path:
    return Path(__file__).resolve().parent


def repository_root() -> Path | None:
    """Raiz do repositório quando a skill roda de um checkout; senão ``None``."""
    package_root = Path(__file__).resolve().parent
    for parent in Path(__file__).resolve().parents:
        if (
            (parent / "scripts" / "music_agent").resolve() == package_root
            and (parent / "SKILL.md").is_file()
            and (parent / "pyproject.toml").is_file()
        ):
            return parent
    return None


__all__ = [
    "blueprint_examples",
    "blueprint_path",
    "data_root",
    "engine_template",
    "installed_package_root",
    "iter_runtime_files",
    "list_relatives",
    "prompt_library",
    "read_json",
    "read_text",
    "repository_root",
]
