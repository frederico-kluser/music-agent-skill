"""Catálogo de modelos e resolução de papéis (director, composer, crítico, neural).

Os slugs padrão foram verificados ao vivo no catálogo do OpenRouter em 2026-12.
O catálogo é cacheado por 6 h no state dir; ``--refresh`` força atualização.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Iterable

from . import ensure_state_dir
from .openrouter import OpenRouterClient, OpenRouterError

CACHE_TTL_SECONDS = 6 * 3600

#: Papéis do pipeline -> modelos preferidos (do mais capaz para o mais barato).
ROLE_MODELS: dict[str, list[str]] = {
    "director": [
        "anthropic/claude-sonnet-5.5",
        "google/gemini-4-neon",
        "openai/gpt-5-mini",
        "deepseek/deepseek-v4.1-flash-1017",
    ],
    "composer": [
        "anthropic/claude-sonnet-5.5",
        "google/gemini-4-neon",
        "deepseek/deepseek-v4.1-flash-1017",
        "openai/gpt-5-mini",
    ],
    "budget": [
        "deepseek/deepseek-v4.1-flash-1017",
        "openai/gpt-5-mini",
        "google/gemini-3.8-flash",
    ],
    "critic": [
        "google/gemini-3.8-flash",
        "google/gemini-3.1-pro-preview",
        "google/gemini-4-neon",
    ],
    "critic_pro": [
        "google/gemini-3.1-pro-preview",
        "google/gemini-4-neon",
        "google/gemini-3.8-flash",
    ],
    "neural": [
        "google/lyria-3-pro-preview",
        "google/lyria-3-clip-preview",
    ],
    "neural_clip": [
        "google/lyria-3-clip-preview",
        "google/lyria-3-pro-preview",
    ],
}

ROLE_ALIASES: dict[str, str] = {
    "diretor": "director",
    "director": "director",
    "compositor": "composer",
    "composer": "composer",
    "economico": "budget",
    "budget": "budget",
    "critico": "critic",
    "critic": "critic",
    "critic_pro": "critic_pro",
    "neural": "neural",
    "lyria": "neural",
    "lyria-pro": "neural",
    "lyria-clip": "neural_clip",
}

ROLE_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "director": {"structured_outputs": True},
    "composer": {"structured_outputs": True},
    "budget": {"structured_outputs": True},
    "critic": {"audio_input": True, "structured_outputs": True},
    "critic_pro": {"audio_input": True, "structured_outputs": True},
    "neural": {"audio_output": True},
    "neural_clip": {"audio_output": True},
}

ROLE_DESCRIPTIONS: dict[str, str] = {
    "director": "Diretor musical: transforma a cena num MusicalBrief tipado",
    "composer": "Compositor: escreve o CompositionBlueprint (partitura JSON)",
    "budget": "Compositor económico para variações em lote",
    "critic": "Crítico multimodal: escuta o WAV e devolve correções",
    "critic_pro": "Crítico de máxima percepção musical",
    "neural": "Gerador neural Lyria 3 Pro (faixa completa)",
    "neural_clip": "Gerador neural Lyria 3 Clip (30 s)",
}

#: Preços de referência (USD por 1M tokens) quando o catálogo live não está disponível.
STATIC_PRICING: dict[str, tuple[float, float]] = {
    "anthropic/claude-sonnet-5.5": (2.0, 10.0),
    "anthropic/claude-opus-5": (5.0, 25.0),
    "google/gemini-4-neon": (3.0, 15.0),
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemini-3.1-pro-preview": (2.0, 12.0),
    "deepseek/deepseek-v4.1-flash-1017": (0.02, 0.2),
    "openai/gpt-5-mini": (0.25, 2.0),
    "google/lyria-3-pro-preview": (0.08, 0.08),
    "google/lyria-3-clip-preview": (0.04, 0.04),
}


def _cache_path() -> Path:
    return ensure_state_dir() / "models.json"


def load_catalog_cache() -> dict[str, Any] | None:
    path = _cache_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or "models" not in data:
        return None
    return data


def save_catalog_cache(models: Iterable[dict[str, Any]]) -> None:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "fetched_at": time.time(), "models": list(models)}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def fetch_catalog(client: OpenRouterClient, *, force: bool = False, ttl: int = CACHE_TTL_SECONDS) -> list[dict[str, Any]]:
    cache = load_catalog_cache()
    if cache and not force and time.time() - float(cache.get("fetched_at", 0)) < ttl:
        return list(cache["models"])
    try:
        models = client.models()
        save_catalog_cache(models)
        return models
    except OpenRouterError:
        if cache:
            return list(cache["models"])
        raise


def catalog_index(models: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {model.get("id", ""): model for model in models}


def _architecture(model: dict[str, Any]) -> dict[str, Any]:
    return model.get("architecture") or {}


def input_modalities(model: dict[str, Any]) -> list[str]:
    return list(_architecture(model).get("input_modalities") or [])


def output_modalities(model: dict[str, Any]) -> list[str]:
    return list(_architecture(model).get("output_modalities") or [])


def supports(model: dict[str, Any], capability: str) -> bool:
    params = model.get("supported_parameters") or []
    if capability == "structured_outputs":
        return "structured_outputs" in params or "response_format" in params
    if capability == "audio_input":
        return "audio" in input_modalities(model)
    if capability == "audio_output":
        return "audio" in output_modalities(model)
    if capability == "image_input":
        return "image" in input_modalities(model)
    return capability in params


def pricing_1m(model: dict[str, Any] | None) -> tuple[float, float]:
    if not model:
        return (0.0, 0.0)
    pricing = model.get("pricing") or {}
    try:
        prompt = float(pricing.get("prompt") or 0.0) * 1_000_000
        completion = float(pricing.get("completion") or 0.0) * 1_000_000
    except (TypeError, ValueError):
        return (0.0, 0.0)
    return (round(prompt, 4), round(completion, 4))


def static_pricing(model_id: str) -> tuple[float, float]:
    return STATIC_PRICING.get(model_id, (0.0, 0.0))


def resolve_role(
    role: str,
    *,
    override: str | None = None,
    client: OpenRouterClient | None = None,
    models: list[dict[str, Any]] | None = None,
    offline: bool = False,
) -> dict[str, Any]:
    """Escolhe o modelo de um papel e devolve a cadeia de fallback."""
    key = ROLE_ALIASES.get((role or "").strip().lower(), (role or "").strip().lower())
    if key not in ROLE_MODELS:
        raise ValueError(f"papel desconhecido: {role!r} (use: {', '.join(sorted(ROLE_MODELS))})")
    if client is not None and not offline and models is None:
        try:
            models = fetch_catalog(client)
        except OpenRouterError:
            models = None
    index = catalog_index(models or [])
    requirements = ROLE_REQUIREMENTS.get(key, {})
    chain = [override] if override else list(ROLE_MODELS[key])
    resolved: list[dict[str, Any]] = []
    for model_id in chain:
        info = index.get(model_id)
        available = info is not None
        missing: list[str] = []
        if info is not None:
            for capability in requirements:
                if not supports(info, capability):
                    missing.append(capability)
        price_in, price_out = pricing_1m(info) if info else static_pricing(model_id)
        resolved.append(
            {
                "model": model_id,
                "available": available and not missing,
                "missing_capabilities": missing,
                "pricing_in_1m": price_in,
                "pricing_out_1m": price_out,
                "context_length": (info or {}).get("context_length"),
                "input_modalities": input_modalities(info) if info else [],
                "output_modalities": output_modalities(info) if info else [],
            }
        )
    usable = [item for item in resolved if item["available"]]
    chosen = usable[0] if usable else (resolved[0] if resolved else None)
    return {
        "role": key,
        "description": ROLE_DESCRIPTIONS.get(key, ""),
        "requirements": requirements,
        "chosen": chosen["model"] if chosen else None,
        "chosen_info": chosen,
        "fallbacks": [item["model"] for item in usable[1:]],
        "chain": resolved,
        "source": "override" if override else ("catalog" if models else "static"),
    }


def discover_by_capability(
    models: list[dict[str, Any]],
    requirements: dict[str, Any],
    *,
    require_free: bool = False,
) -> list[str]:
    """Alternativa dinâmica: modelos que cumprem os requisitos, do mais barato ao mais caro."""
    matches: list[tuple[float, str]] = []
    for model in models:
        model_id = model.get("id", "")
        if ":batch" in model_id or ":free" in model_id:
            continue
        if all(supports(model, capability) for capability in requirements):
            price_in, price_out = pricing_1m(model)
            matches.append((price_in + price_out, model_id))
    matches.sort(key=lambda item: item[0])
    return [model_id for _, model_id in matches[:8]]


def role_table(
    client: OpenRouterClient | None = None,
    *,
    role: str | None = None,
    offline: bool = False,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Tabela pronta para o comando ``models``."""
    roles = [role] if role else ["director", "composer", "budget", "critic", "critic_pro", "neural", "neural_clip"]
    models: list[dict[str, Any]] | None = None
    if client is not None and not offline:
        try:
            models = fetch_catalog(client, force=refresh)
        except OpenRouterError:
            models = None
    table: list[dict[str, Any]] = []
    for item in roles:
        resolved = resolve_role(item, client=client, models=models, offline=offline or models is None)
        table.append(resolved)
    return table


def model_summary(model_id: str, models: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    for model in models:
        if model.get("id") == model_id:
            price_in, price_out = pricing_1m(model)
            return {
                "id": model_id,
                "name": model.get("name"),
                "context_length": model.get("context_length"),
                "pricing_in_1m": price_in,
                "pricing_out_1m": price_out,
                "input_modalities": input_modalities(model),
                "output_modalities": output_modalities(model),
                "supported_parameters": model.get("supported_parameters"),
            }
    return None
