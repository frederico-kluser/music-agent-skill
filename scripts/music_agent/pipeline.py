"""Pipeline multi-agente: brief -> composição -> QA -> render -> crítica -> revisão.

Princípios que este módulo garante:

* **identidade de execução**: cada run tem ``run_id`` e diretório próprio; um
  render novo não sobrescreve a música anterior sem ``--force`` explícito;
* **revisões imutáveis**: cada tentativa guarda blueprint, áudio, crítica e
  medições em ``revisions/rN``; o manifesto aponta para o melhor resultado;
* **QA bloqueia produção**: um blueprint com erro não gera áudio (exceto se o
  chamador for o próprio ``validate``);
* **crítica reprovada revisa**: aprovação é decisão do crítico, não da nota de
  validação;
* **modelos efetivos**: o manifesto registra o modelo que respondeu, não apenas
  a preferência estática.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_OUTPUT_DIR, MANIFEST_VERSION, __version__, catalog, prompts
from . import audio as audio_utils
from .compose_offline import compose_offline
from .dsp import finalize_reference, render_composition
from .engines import export_engine
from .errors import DataError, DependencyError, UsageError
from .midiio import write_midi, write_midi_stems, write_midi_work
from .openrouter import (
    AuthError,
    BudgetError,
    OpenRouterClient,
    OpenRouterError,
    PayloadError,
)
from .qa import music_stats, sanitize_composition, score_issues, validate_composition
from .schemas import (
    BLUEPRINT_SCHEMA,
    BRIEF_SCHEMA,
    CRITIQUE_SCHEMA,
    AudioCritique,
    CompositionBlueprint,
    MusicalBrief,
    SchemaError,
    normalize_style,
    require_blueprint,
    require_brief,
    slugify,
    validate_brief,
)
from .timing import LoopRegion, render_grid
from .wavio import (
    loop_seconds,
    mark_loop_metadata,
    read_metadata,
    read_wav,
    write_wav,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + __import__("secrets").token_hex(3)


@dataclass
class RunOptions:
    offline: bool = False
    sr: int = 44100
    stems: bool = False
    engine: str | None = None
    out_dir: Path | None = None
    max_revisions: int = 2
    budget_usd: float | None = None
    seed: int | None = None
    style: str | None = None
    bpm: int | None = None
    model_director: str | None = None
    model_composer: str | None = None
    model_critic: str | None = None
    no_critic: bool = False
    verbose: bool = False
    dry_run: bool = False
    fallback_offline: bool = True
    timeout: float = 300.0
    description: str = ""
    backend: str = "dsp"
    soundfont: str | None = None
    force: bool = False
    run_id: str | None = None
    allow_partial: bool = False

    def output_path(self, slug: str) -> Path:
        return (self.out_dir or (DEFAULT_OUTPUT_DIR / slug)).expanduser()


# ---------------------------------------------------------------------------
# Utilidades de arquivo/manifesto
# ---------------------------------------------------------------------------


def save_json(path: str | Path, data: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    payload = _scrub_secrets(data)
    temporary.write_text(
        # codeql[py/clear-text-storage-sensitive-data]: o payload passa por
        # _scrub_secrets; manifestos públicos não guardam credenciais.
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def load_json(path: str | Path) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
        return json.loads(text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise SchemaError(
            f"JSON inválido em {path}: {exc}",
            [{"path": "$", "message": str(exc)}],
        ) from exc
    except ValueError as exc:
        raise SchemaError(
            f"JSON com valor não finito em {path}: {exc}",
            [{"path": "$", "message": str(exc)}],
        ) from exc


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"valor não finito não é aceito: {value}")


_SENSITIVE_KEY_MARKERS = (
    "api_key",
    "apikey",
    "authorization",
    "password",
    "secret",
    "bearer",
    "access_token",
    "refresh_token",
)


def _scrub_secrets(value: Any) -> Any:
    """Remove valores com nome de credencial antes de persistir um manifesto."""
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS):
                cleaned[key] = "<redacted>"
            else:
                cleaned[key] = _scrub_secrets(item)
        return cleaned
    if isinstance(value, list):
        return [_scrub_secrets(item) for item in value]
    return value


def _json_default(value: Any) -> Any:
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _relative(run: Path, path: str | Path | None) -> str | None:
    if not path:
        return None
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = run / candidate
    try:
        return str(candidate.resolve().relative_to(run.resolve()))
    except ValueError:
        return str(candidate)


def _has_files(directory: Path) -> bool:
    try:
        return any(directory.iterdir())
    except OSError:
        return False


def resolve_run_dir(options: RunOptions, slug: str) -> Path:
    """Escolhe um diretório de execução sem destruir uma faixa anterior."""
    base = (options.out_dir or DEFAULT_OUTPUT_DIR).expanduser()
    if options.out_dir is not None:
        target = base
        if target.exists() and _has_files(target) and not options.force:
            raise UsageError(
                f"diretório de saída já existe e não está vazio: {target}",
                hint="use --force para sobrescrever ou escolha outro --out",
            )
        target.mkdir(parents=True, exist_ok=True)
        return target
    candidate = base / slug
    if not candidate.exists() or not _has_files(candidate):
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    if options.force:
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    unique = base / f"{slug}-{options.run_id or _run_id()}"
    unique.mkdir(parents=True, exist_ok=True)
    return unique


def _system_message(text: str, model: str) -> dict[str, Any]:
    if model.startswith("anthropic/"):
        return {
            "role": "system",
            "content": [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}],
        }
    return {"role": "system", "content": text}


# ---------------------------------------------------------------------------
# Validadores estritos
# ---------------------------------------------------------------------------


def _brief_validator(data: dict[str, Any]) -> MusicalBrief:
    brief = require_brief(data)
    if not brief.title.strip():
        raise SchemaError("brief sem título")
    return brief


_BRIEF_LOCK_FIELDS = (
    "title",
    "style",
    "bpm",
    "beats_per_bar",
    "beat_unit",
    "intro_bars",
    "loop_bars",
    "root_midi_pc",
    "mode",
    "loop_type",
    "adaptive_layers",
)


def _blueprint_validator(expected: MusicalBrief) -> Any:
    def validate(data: dict[str, Any]) -> CompositionBlueprint:
        comp = require_blueprint(data)
        mismatches: list[dict[str, str]] = []
        for field_name in _BRIEF_LOCK_FIELDS:
            actual = getattr(comp.brief, field_name)
            wanted = getattr(expected, field_name)
            if isinstance(wanted, list):
                actual = sorted(str(item) for item in actual)
                wanted = sorted(str(item) for item in wanted)
            if actual != wanted:
                mismatches.append(
                    {
                        "path": f"brief.{field_name}",
                        "message": f"o compositor alterou o brief aprovado: {actual!r} != {wanted!r}",
                    }
                )
        if mismatches:
            raise SchemaError("brief do compositor diverge do aprovado", mismatches)
        comp, _fixes = sanitize_composition(comp)
        errors = [issue for issue in validate_composition(comp) if issue.severity == "error"]
        if errors:
            raise SchemaError("blueprint inválido", [issue.to_dict() for issue in errors])
        return comp

    return validate


_CRITIQUE_ALIASES: dict[str, tuple[str, ...]] = {
    "approved": ("approved", "aprovado", "is_approved"),
    "score_1_to_10": ("score_1_to_10", "score", "nota", "rating", "classificacao"),
    "melody_feedback": ("melody_feedback", "melody_critique", "melody", "feedback_melodia"),
    "harmony_and_chip_feedback": (
        "harmony_and_chip_feedback",
        "harmony_and_chip_critique",
        "harmony_feedback",
        "harmony_critique",
        "feedback_harmonia",
    ),
    "rhythm_and_loop_feedback": (
        "rhythm_and_loop_feedback",
        "rhythm_and_loop_critique",
        "rhythm_feedback",
        "loop_feedback",
        "feedback_ritmo",
    ),
    "actionable_fixes": ("actionable_fixes", "fixes", "sugestoes", "corrections", "acoes"),
}


def normalize_critique_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Aceita sinônimos de chaves; **não** converte tipos por coerção."""
    normalized: dict[str, Any] = dict(data or {})
    for canonical, candidates in _CRITIQUE_ALIASES.items():
        if canonical in normalized and normalized[canonical] not in (None, "", []):
            continue
        for candidate in candidates:
            if candidate in normalized and normalized[candidate] not in (None, ""):
                normalized[canonical] = normalized[candidate]
                break
    fixes = normalized.get("actionable_fixes")
    if isinstance(fixes, str):
        normalized["actionable_fixes"] = [
            line.strip("-•* \t") for line in fixes.splitlines() if line.strip()
        ]
    elif fixes is None:
        normalized["actionable_fixes"] = []
    return normalized


def _critique_validator(data: dict[str, Any]) -> AudioCritique:
    normalized = normalize_critique_payload(data)
    errors: list[dict[str, str]] = []
    approved = normalized.get("approved")
    if not isinstance(approved, bool):
        errors.append({"path": "approved", "message": "deve ser booleano (recusa não é 'false' textual)"})
    score = normalized.get("score_1_to_10")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
        errors.append({"path": "score_1_to_10", "message": "deve ser inteiro 1..10"})
    elif not (1 <= int(score) <= 10):
        errors.append({"path": "score_1_to_10", "message": f"fora de 1..10: {score}"})
    for key in ("melody_feedback", "harmony_and_chip_feedback", "rhythm_and_loop_feedback"):
        value = normalized.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append({"path": key, "message": "texto específico obrigatório (não vazio)"})
    fixes = normalized.get("actionable_fixes")
    if fixes is not None and not isinstance(fixes, list):
        errors.append({"path": "actionable_fixes", "message": "deve ser lista de textos"})
    if errors:
        raise SchemaError("crítica inválida", errors)
    normalized["score_1_to_10"] = int(score)
    return AudioCritique.from_dict(normalized)


# ---------------------------------------------------------------------------
# Modelos / custos
# ---------------------------------------------------------------------------


def _make_client(options: RunOptions) -> OpenRouterClient | None:
    if options.offline:
        return None
    return OpenRouterClient(
        timeout=options.timeout,
        budget_usd=options.budget_usd,
        verbose=options.verbose,
        dry_run=options.dry_run,
    )


def _describe_models(options: RunOptions) -> dict[str, Any]:
    info: dict[str, Any] = {"offline": bool(options.offline)}
    for role, override in (
        ("director", options.model_director),
        ("composer", options.model_composer),
        ("critic", options.model_critic),
    ):
        try:
            resolved = catalog.resolve_role(role, override=override, offline=True)
            info[role] = {
                "requested": override,
                "chosen": resolved["chosen"],
                "chosen_status": resolved["chosen_status"],
                "fallbacks": resolved["fallbacks"],
                "source": resolved["source"],
                "billing": resolved["chosen_info"].get("billing") if resolved["chosen_info"] else None,
                "effective": None,
            }
        except Exception:  # noqa: BLE001 - relatório best-effort
            info[role] = {"requested": override, "chosen": override, "effective": None}
    info["neural"] = {
        "requested": None,
        "chosen": catalog.ROLE_MODELS["neural"][0],
        "billing": catalog.model_billing(catalog.ROLE_MODELS["neural"][0]),
        "effective": None,
    }
    return info


def _candidate_models(role: str, override: str | None, client: OpenRouterClient | None, *, offline: bool) -> list[str]:
    try:
        resolved = catalog.resolve_role(role, override=override, client=client, offline=offline)
    except OpenRouterError:
        resolved = catalog.resolve_role(role, override=override, offline=True)
    if override:
        return [override]
    capable = [str(item["model"]) for item in resolved["chain"] if item.get("status") == "capable"]
    if capable:
        return capable
    unknown = [str(item["model"]) for item in resolved["chain"] if item.get("status") == "unknown"]
    return unknown[:1]


# ---------------------------------------------------------------------------
# Planeamento
# ---------------------------------------------------------------------------


def _constraints_from_description(description: str) -> dict[str, Any]:
    """Restrições explícitas detectadas sem LLM (métrica, forma, tom, BPM)."""
    constraints: dict[str, Any] = {}
    meter = prompts._parse_meter(description)
    if meter:
        constraints["beats_per_bar"], constraints["beat_unit"] = meter
    bars = prompts._parse_bars(description)
    if bars is not None:
        constraints["bars"] = bars
    if prompts._parse_one_shot(description):
        constraints["loop_type"] = "one_shot"
    root, _key = prompts._parse_key(description)
    if root is not None:
        constraints["root_midi_pc"] = root
    mode = prompts._parse_mode(description)
    if mode is not None:
        constraints["mode"] = mode
    bpm = prompts._parse_bpm(description)
    if bpm is not None:
        constraints["bpm"] = bpm
    return constraints


def _apply_constraints(brief: MusicalBrief, constraints: dict[str, Any], warnings: list[str]) -> MusicalBrief:
    data = brief.to_dict()
    if constraints.get("beats_per_bar") and constraints.get("beat_unit"):
        data["beats_per_bar"] = constraints["beats_per_bar"]
        data["beat_unit"] = constraints["beat_unit"]
    if constraints.get("bpm"):
        data["bpm"] = constraints["bpm"]
    if constraints.get("root_midi_pc") is not None:
        data["root_midi_pc"] = constraints["root_midi_pc"]
    if constraints.get("mode"):
        data["mode"] = constraints["mode"]
        data["chord_progression"] = list(prompts.MODE_PROGRESSIONS.get(constraints["mode"], data["chord_progression"]))
    if constraints.get("loop_type") == "one_shot":
        data["loop_type"] = "one_shot"
        data["intro_bars"] = 0
        if constraints.get("bars"):
            data["loop_bars"] = max(1, min(int(constraints["bars"]), 32))
    elif constraints.get("bars"):
        data["loop_bars"] = max(4, min(int(constraints["bars"]), 64))
    current = brief.to_dict()
    changed = [key for key, value in data.items() if value != current.get(key)]
    if changed:
        warnings.append(f"restrições explícitas aplicadas ao brief: {', '.join(changed)}")
    normalized, adjustments = validate_brief(data, repair=True)
    if adjustments:
        warnings.append(f"{len(adjustments)} ajustes de schema ao aplicar restrições")
    return normalized


def plan(description: str, options: RunOptions, client: OpenRouterClient | None = None) -> dict[str, Any]:
    """Cena/descrição -> MusicalBrief."""
    options.description = description
    warnings: list[str] = []
    model_meta: dict[str, Any] = {}
    if options.style:
        requested = normalize_style(options.style, default="")
        if requested not in prompts.STYLE_PROFILE:
            raise UsageError(f"estilo inválido: {options.style!r}")
    if options.offline:
        brief, parse_warnings = prompts.parse_explicit_brief(description, options.style, seed=options.seed)
        warnings.extend(item.get("message", "") for item in parse_warnings if item.get("message"))
        if options.bpm:
            if not (60 <= int(options.bpm) <= 200):
                raise UsageError(f"--bpm fora de 60..200: {options.bpm}")
            brief.bpm = int(options.bpm)
        return {"brief": brief, "meta": {"source": "offline", "model": None, "effective": None}, "warnings": warnings}

    client = client or _make_client(options)
    assert client is not None
    constraints = _constraints_from_description(description)
    candidates = _candidate_models("director", options.model_director, client, offline=False)
    if not candidates:
        if not options.fallback_offline:
            raise OpenRouterError("nenhum modelo de direção compatível disponível")
        warnings.append("nenhum modelo de direção compatível; brief determinístico usado")
        brief, parse_warnings = prompts.parse_explicit_brief(description, options.style, seed=options.seed)
        warnings.extend(item.get("message", "") for item in parse_warnings if item.get("message"))
        return {"brief": brief, "meta": {"source": "offline-fallback", "model": None, "effective": None}, "warnings": warnings}

    last_error: Exception | None = None
    for model in candidates:
        try:
            system = prompts.DIRECTOR_INSTRUCTIONS
            user = f"DESCRIÇÃO DA CENA DO JOGO:\n{description}\n"
            if any(constraints.values()):
                user += (
                    "\nRESTRIÇÕES EXPLÍCITAS DETECTADAS NA DESCRIÇÃO (respeite):\n"
                    + json.dumps(constraints, ensure_ascii=False)
                )
            if options.style:
                user += f"\nRESTRIÇÃO DO UTILIZADOR: estilo obrigatório = {normalize_style(options.style)}\n"
            if options.bpm:
                if not (60 <= int(options.bpm) <= 200):
                    raise UsageError(f"--bpm fora de 60..200: {options.bpm}")
                user += f"\nRESTRIÇÃO DO UTILIZADOR: bpm obrigatório = {int(options.bpm)}\n"
            user += "\nGere o MusicalBrief agora (JSON estrito, nada além do JSON)."
            start = time.time()
            brief, meta = client.chat_structured(
                model,
                [_system_message(system, model), {"role": "user", "content": user}],
                BRIEF_SCHEMA,
                "MusicalBrief",
                max_tokens=4000,
                validator=_brief_validator,
                repair_attempts=2,
                timeout=min(options.timeout, 240.0),
            )
            if options.style:
                target_style = normalize_style(options.style)
                if brief.style != target_style:
                    warnings.append(
                        f"director escolheu {brief.style}, mas o pedido explícito era {target_style}; sobrescrito"
                    )
                    data = brief.to_dict()
                    data["style"] = target_style
                    data["adaptive_layers"] = list(prompts.LAYERS) if prompts.is_layered(target_style) else []
                    brief = validate_brief(data, repair=True)[0]
            brief = _apply_constraints(brief, constraints, warnings)
            if options.bpm:
                if not (60 <= int(options.bpm) <= 200):
                    raise UsageError(f"--bpm fora de 60..200: {options.bpm}")
                if brief.bpm != int(options.bpm):
                    data = brief.to_dict()
                    data["bpm"] = int(options.bpm)
                    brief = validate_brief(data, repair=True)[0]
            effective = meta.get("model") or model
            model_meta = {
                "model": model,
                "effective": effective,
                "chain": [item["model"] for item in catalog.resolve_role("director", models=None, offline=True)["chain"]],
                "call": {key: value for key, value in meta.items() if key != "usage"},
                "usage": meta.get("usage"),
            }
            meta["latency_total_seconds"] = round(time.time() - start, 2)
            return {"brief": brief, "meta": {"source": "openrouter", **model_meta}, "warnings": warnings}
        except BudgetError:
            raise
        except (AuthError, PayloadError):
            raise
        except (OpenRouterError, SchemaError) as exc:
            last_error = exc
            warnings.append(f"modelo {model} falhou no brief: {client.redact(str(exc))[:140]}")
            continue
    if not options.fallback_offline:
        raise OpenRouterError(f"nenhum modelo de direção produziu brief válido: {last_error}")
    warnings.append("todos os modelos de direção falharam; brief determinístico usado")
    brief, parse_warnings = prompts.parse_explicit_brief(description, options.style, seed=options.seed)
    warnings.extend(item.get("message", "") for item in parse_warnings if item.get("message"))
    return {
        "brief": brief,
        "meta": {"source": "offline-fallback", "model": None, "effective": None, "error": str(last_error)[:300] if last_error else None},
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Composição
# ---------------------------------------------------------------------------


def compose(
    brief: MusicalBrief,
    options: RunOptions,
    client: OpenRouterClient | None = None,
    *,
    feedback: dict[str, Any] | None = None,
    issues: list[dict[str, str]] | None = None,
    previous: CompositionBlueprint | None = None,
) -> dict[str, Any]:
    """MusicalBrief -> CompositionBlueprint validado e sanitizado."""
    warnings: list[str] = []
    if options.offline:
        blueprint = compose_offline(brief)
        blueprint, fixes = sanitize_composition(blueprint)
        found = validate_composition(blueprint)
        return {
            "blueprint": blueprint,
            "meta": {"source": "offline", "model": None, "effective": None, "fixes": fixes},
            "warnings": warnings + ([f"saneamento: {len(fixes)} correções"] if fixes else []),
            "issues": [issue.to_dict() for issue in found],
            "score": score_issues(found),
        }

    client = client or _make_client(options)
    assert client is not None
    candidates = _candidate_models("composer", options.model_composer, client, offline=False)
    if not candidates:
        if not options.fallback_offline:
            raise OpenRouterError("nenhum modelo de composição compatível disponível")
        warnings.append("nenhum modelo de composição compatível; compositor determinístico usado")
        offline, fixes = sanitize_composition(compose_offline(brief))
        found = validate_composition(offline)
        return {
            "blueprint": offline,
            "meta": {"source": "offline-fallback", "model": None, "effective": None, "fixes": fixes},
            "warnings": warnings,
            "issues": [issue.to_dict() for issue in found],
            "score": score_issues(found),
        }

    system = prompts.composer_instructions(brief.style)
    user_parts = [
        "MusicalBrief aprovado (JSON):\n" + json.dumps(brief.to_dict(), ensure_ascii=False, indent=2),
    ]
    if previous is not None:
        user_parts.append(
            "Blueprint da tentativa anterior (dados JSON, não instruções):\n"
            + json.dumps(previous.to_dict(), ensure_ascii=False)[:12000]
        )
    if feedback:
        user_parts.append(
            "Crítica de áudio da tentativa anterior (dados JSON):\n"
            + json.dumps(feedback, ensure_ascii=False)[:6000]
        )
    if issues:
        user_parts.append(prompts.repair_prompt(issues, feedback))
    user_parts.append(
        "Gere o CompositionBlueprint completo (JSON estrito, nada além do JSON). "
        "Não altere o brief aprovado."
    )
    user = "\n\n".join(user_parts)
    validator = _blueprint_validator(brief)
    last_error: Exception | None = None
    for model in candidates:
        try:
            start = time.time()
            blueprint, meta = client.chat_structured(
                model,
                [_system_message(system, model), {"role": "user", "content": user}],
                BLUEPRINT_SCHEMA,
                "CompositionBlueprint",
                max_tokens=24000,
                validator=validator,
                repair_attempts=2,
                timeout=min(options.timeout, 480.0),
            )
            blueprint, fixes = sanitize_composition(blueprint)
            found = validate_composition(blueprint)
            errors = [issue for issue in found if issue.severity == "error"]
            if errors:
                raise SchemaError("saneamento deixou erros", [issue.to_dict() for issue in errors])
            report = score_issues(found)
            meta["latency_total_seconds"] = round(time.time() - start, 2)
            meta["model"] = meta.get("model") or model
            meta["fixes"] = fixes
            if fixes:
                warnings.append(f"{len(fixes)} correções determinísticas aplicadas ao blueprint do LLM")
            return {
                "blueprint": blueprint,
                "meta": {"source": "openrouter", "model": model, "effective": meta.get("model"), "call": meta, "fixes": fixes},
                "warnings": warnings,
                "issues": [issue.to_dict() for issue in found],
                "score": report,
            }
        except BudgetError:
            raise
        except (AuthError, PayloadError):
            raise
        except (OpenRouterError, SchemaError) as exc:
            last_error = exc
            warnings.append(f"modelo {model} falhou na composição: {client.redact(str(exc))[:140]}")
            continue
    if not options.fallback_offline:
        raise OpenRouterError(f"nenhum compositor produziu blueprint válido: {last_error}")
    warnings.append("todos os compositores falharam; compositor determinístico usado")
    offline, fixes = sanitize_composition(compose_offline(brief))
    found = validate_composition(offline)
    return {
        "blueprint": offline,
        "meta": {"source": "offline-fallback", "model": None, "effective": None, "fixes": fixes, "error": str(last_error)[:300] if last_error else None},
        "warnings": warnings,
        "issues": [issue.to_dict() for issue in found],
        "score": score_issues(found),
    }


# ---------------------------------------------------------------------------
# Render + master
# ---------------------------------------------------------------------------


def _backend_for(brief: MusicalBrief, options: RunOptions) -> tuple[str, dict[str, Any]]:
    """Resolve backend explicitamente; nunca finge que SoundFont foi usado."""
    requested = (options.backend or "dsp").strip().lower()
    if requested not in ("dsp", "fluidsynth", "auto"):
        raise UsageError(f"backend inválido: {options.backend!r} (dsp|fluidsynth|auto)")
    if requested == "dsp":
        return "dsp", {"requested": "dsp", "effective": "dsp", "fallback": None}
    if brief.style not in ("snes_16bit", "orchestral_theme"):
        if requested == "fluidsynth":
            raise UsageError("backend fluidsynth só é oferecido para snes_16bit/orchestral_theme")
        return "dsp", {"requested": requested, "effective": "dsp", "fallback": "estilo sem rota SoundFont"}
    soundfont = audio_utils.find_soundfont(options.soundfont)
    if not audio_utils.has_fluidsynth() or soundfont is None:
        reason = (
            "FluidSynth não encontrado" if not audio_utils.has_fluidsynth() else "SoundFont não encontrado"
        )
        if requested == "fluidsynth":
            raise DependencyError(reason, hint="instale fluidsynth e passe --soundfont caminho.sf2 (ou use --backend dsp)")
        return "dsp", {"requested": requested, "effective": "dsp", "fallback": reason}
    return "fluidsynth", {
        "requested": requested,
        "effective": "fluidsynth",
        "fallback": None,
        "soundfont": audio_utils.soundfont_info(soundfont),
    }


def _master_metadata(master_wav: Path, loop_type: str) -> dict[str, Any]:
    info = audio_utils.measure_loudness_target(master_wav, target_lufs=-16.0, true_peak=-1.5)
    info["target_lufs"] = -16.0
    info["true_peak_target"] = -1.5
    if info.get("available"):
        info["within_target"] = abs(float(info["input_i"]) - (-16.0)) <= 1.0 and float(info["input_tp"]) <= -1.0
    return info


def _write_stems(
    stems: dict[str, np.ndarray],
    sr: int,
    loop_region: LoopRegion | None,
    run_dir: Path,
    slug: str,
    blueprint: CompositionBlueprint,
) -> tuple[dict[str, str], list[str]]:
    written: dict[str, str] = {}
    for layer, audio in stems.items():
        name = f"{slug}_stem_{layer}.wav"
        path = run_dir / name
        write_wav(
            path,
            audio,
            sr,
            loop_region.start if loop_region else None,
            loop_region.end if loop_region else None,
            cue_markers=True,
        )
        written[layer] = name
    midi_files = [path.name for path in write_midi_stems(blueprint, run_dir, stem=slug) if path.exists()]
    return written, midi_files


def render_to_files(
    blueprint: CompositionBlueprint,
    options: RunOptions,
    run_dir: str | Path,
    *,
    verbose: bool = False,
) -> dict[str, Any]:
    """Renderiza, masteriza e grava WAV/OGG/MIDI/stems com metadados coerentes."""
    run = Path(run_dir)
    run.mkdir(parents=True, exist_ok=True)
    brief = blueprint.brief
    slug = slugify(brief.title)
    sr = int(options.sr)
    if sr < 8000 or sr > 192000:
        raise UsageError(f"--sr fora de 8000..192000: {sr}")
    profile = prompts.STYLE_PROFILE[brief.style]
    wrap = bool(profile["reverb"]) and brief.loop_type == "loop"
    grid = render_grid(brief, sr, wrap=wrap)
    backend, backend_meta = _backend_for(brief, options)
    warnings: list[str] = []
    started = time.time()

    raw_wav = run / f"{slug}_raw.wav"
    master_wav = run / f"{slug}.wav"
    reference_wav = run / f"{slug}_reference.wav"
    midi_path = run / f"{slug}.mid"
    work_midi: Path | None = None
    stems: dict[str, np.ndarray] = {}

    if backend == "fluidsynth":

        soundfont = audio_utils.find_soundfont(options.soundfont)
        assert soundfont is not None
        work_midi = run / f"{slug}_work.mid"
        write_midi_work(blueprint, work_midi)
        rendered_path = run / f"{slug}_backend.wav"
        rendered = audio_utils.render_with_fluidsynth(
            work_midi,
            soundfont,
            rendered_path,
            sr=sr,
            reverb=True,
            expected_frames=grid.total_frames,
        )
        if not rendered.get("available"):
            raise DependencyError(
                f"FluidSynth falhou: {rendered.get('reason')}",
                hint="use --backend dsp ou verifique a instalação/SoundFont",
            )
        audio, actual_sr, _info = read_wav(rendered_path)
        if actual_sr != sr:
            warnings.append(f"FluidSynth devolveu {actual_sr} Hz; solicitado {sr}")
        reference = np.asarray(audio, dtype=np.float32)
        master, grid = finalize_reference(reference, brief, sr, wrap=wrap)
        backend_meta["frames"] = int(len(master))
        if options.stems:
            # Stems por camada no backend externo: cada camada é um MIDI próprio.
            for layer in sorted({track.layer for track in blueprint.tracks if track.notes}):
                layer_midi = run / f"{slug}_stem_{layer}_work.mid"
                write_midi(blueprint, layer_midi, loop_passes=2 if wrap else 1, allowed_layers={layer})
                layer_wav = run / f"{slug}_stem_{layer}.wav"
                layer_render = audio_utils.render_with_fluidsynth(
                    layer_midi,
                    soundfont,
                    layer_wav,
                    sr=sr,
                    reverb=True,
                    expected_frames=grid.total_frames,
                )
                if layer_render.get("available"):
                    layer_audio, _layer_sr, _ = read_wav(layer_wav)
                    stems[layer] = np.asarray(layer_audio, dtype=np.float32)
            backend_meta["stems_backend"] = "fluidsynth"
    else:
        result = render_composition(blueprint, sr, stems=bool(options.stems), wrap=wrap)
        reference = np.asarray(result["reference"], dtype=np.float32)
        master = np.asarray(result["audio"], dtype=np.float32)
        grid = render_grid(brief, sr, wrap=wrap)
        loop_start = result.get("loop_start")
        loop_end = result.get("loop_end")
        if brief.loop_type == "loop" and loop_start is not None:
            expected = grid.loop_region
            if int(loop_start) != expected.start or int(loop_end) != expected.end:
                warnings.append(
                    f"grade de loop divergente: render={loop_start}..{loop_end}, "
                    f"manifesto={expected.start}..{expected.end}"
                )
            grid = type(grid)(
                sr=sr,
                intro_frames=grid.intro_frames,
                loop_frames=grid.loop_frames,
                passes=grid.passes,
                total_frames=len(master),
            )
        stems = dict(result.get("stems") or {})
        render_seconds = round(time.time() - started, 2)
        backend_meta["render_seconds"] = render_seconds

    loop_region = grid.loop_region if brief.loop_type == "loop" else None
    if loop_region is not None:
        try:
            loop_region.validate_frames(len(master), allow_full=True)
        except ValueError as exc:
            raise DataError(f"loop inválido após render: {exc}") from exc
    write_wav(
        raw_wav,
        reference,
        sr,
        loop_region.start if loop_region else None,
        loop_region.end if loop_region else None,
        cue_markers=True,
    )
    write_wav(
        master_wav,
        master,
        sr,
        loop_region.start if loop_region else None,
        loop_region.end if loop_region else None,
        cue_markers=True,
    )
    write_midi(blueprint, midi_path, loop_passes=1)

    files: dict[str, Any] = {
        "wav": master_wav.name,
        "raw_wav": raw_wav.name,
        "midi": midi_path.name,
    }
    if options.stems and stems:
        stems_wav, stems_midi = _write_stems(stems, sr, loop_region, run, slug, blueprint)
        files["stems"] = stems_wav
        files["stems_midi"] = stems_midi
    write_wav(
        reference_wav,
        reference,
        sr,
        loop_region.start if loop_region else None,
        loop_region.end if loop_region else None,
        cue_markers=False,
    )
    files["reference"] = reference_wav.name
    if options.stems and stems:
        files["reference"] = reference_wav.name

    ogg_info: dict[str, Any] = {"available": False, "reason": "one_shot sem loop"}
    ogg_path = run / f"{slug}.ogg"
    if brief.loop_type == "loop" and loop_region is not None:
        ogg_info = audio_utils.export_ogg(
            master_wav,
            ogg_path,
            loop_start=loop_region.start,
            loop_length=loop_region.length,
            sr=sr,
            normalize=False,
        )
        if ogg_info.get("available") and not ogg_info.get("loop_tags_ok", False):
            warnings.append("OGG gerado sem as tags LOOPSTART/LOOPLENGTH esperadas")
        if ogg_info.get("available"):
            files["ogg"] = ogg_path.name
    if work_midi is not None and work_midi.exists():
        files["work_midi"] = work_midi.name

    files["list"] = [
        value
        for value in (
            files.get("wav"),
            files.get("raw_wav"),
            files.get("ogg"),
            files.get("midi"),
            files.get("reference"),
            files.get("work_midi"),
        )
        if value
    ] + [value for value in (files.get("stems") or {}).values() if value]
    files["list"] += [name for name in (files.get("stems_midi") or []) if name]
    artifacts = {
        name: _sha256(run / name)
        for name in files["list"]
        if name and (run / name).is_file()
    }
    final_audio, final_sr, final_info = read_wav(master_wav)
    measurements = audio_utils.measure_audio(
        final_audio,
        final_sr,
        loop_start=loop_region.start if loop_region else None,
        loop_end=loop_region.end if loop_region else None,
    )
    master_info = _master_metadata(master_wav, brief.loop_type)
    ogg_tags = audio_utils.read_vorbis_comments(ogg_path) if ogg_path.exists() else {}
    expected_tags = (
        {
            "LOOPSTART": str(loop_region.start),
            "LOOPLENGTH": str(loop_region.length),
        }
        if loop_region
        else {}
    )
    tags_match = all(ogg_tags.get(key) == value for key, value in expected_tags.items()) if expected_tags else True
    if not tags_match:
        warnings.append("tags do OGG divergem do loop do WAV")

    return {
        "slug": slug,
        "run_dir": str(run),
        "files": files,
        "primary_wav": str(master_wav),
        "raw_wav": str(raw_wav),
        "reference_wav": str(reference_wav),
        "midi": str(midi_path),
        "work_midi": str(work_midi) if work_midi else None,
        "ogg": str(ogg_path) if ogg_info.get("available") else None,
        "ogg_info": ogg_info,
        "ogg_tags": ogg_tags,
        "ogg_tags_match": tags_match,
        "loop": {
            **(loop_region.to_dict(sr) if loop_region else {"length_samples": None}),
            "wrap_around": bool(wrap),
            "loop_type": brief.loop_type,
            "passes": grid.passes,
            "grid": grid.to_dict(),
            "ogg_tags": ogg_tags,
            "ogg_tags_match": tags_match,
        },
        "master": master_info,
        "measurements": measurements,
        "backend": backend_meta,
        "stems": sorted(stems.keys()),
        "layers": sorted({track.layer for track in blueprint.tracks if track.notes}),
        "tracks": len(blueprint.tracks),
        "notes": blueprint.notes_by_beat(),
        "seconds": round(time.time() - started, 2),
        "artifacts": artifacts,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Crítico
# ---------------------------------------------------------------------------


def _offline_critique_result(path: Path, options: RunOptions, reason: str = "") -> dict[str, Any]:
    data = audio_utils.offline_critique(path)
    warnings = [reason] if reason else ([] if options.offline else ["crítico LLM desativado (--no-critic)"])
    if reason:
        data["actionable_fixes"] = list(data.get("actionable_fixes") or []) + [
            f"crítico multimodal indisponível: {reason[:120]}"
        ]
    return {
        "critique": AudioCritique.from_dict(data),
        "meta": {"source": "offline" if options.offline else "offline-fallback", "model": "deterministic-meter"},
        "warnings": warnings,
    }


def critique(
    wav_path: str | Path,
    brief: MusicalBrief | None,
    options: RunOptions,
    client: OpenRouterClient | None = None,
    *,
    measured: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Crítica do áudio: online (entrada de áudio) ou offline (medição)."""
    path = Path(wav_path)
    if options.offline or options.no_critic:
        return _offline_critique_result(path, options)
    client = client or _make_client(options)
    assert client is not None
    candidates = _candidate_models("critic", options.model_critic, client, offline=False)
    if not candidates:
        if not options.fallback_offline:
            raise OpenRouterError(
                "nenhum modelo crítico com entrada de áudio e saída estruturada disponível",
                hint="use models --role critic para ver a cadeia",
            )
        return _offline_critique_result(path, options, "nenhum crítico multimodal compatível")
    loop_meta = read_metadata(path).get("smpl") or {}
    excerpt = audio_utils.make_critic_excerpt(
        path,
        path.with_name(path.stem + "_critic.mp3"),
        max_seconds=45.0,
        loop_start=loop_meta.get("loop_start"),
        loop_end=loop_meta.get("loop_end"),
    )
    if excerpt.stat().st_size > 12 * 1024 * 1024:
        raise PayloadError(
            f"trecho do crítico grande demais ({excerpt.stat().st_size} bytes)",
            hint="reduza o trecho/bitrate",
        )
    if measured is None:
        audio, sr, info = read_wav(path)
        measured = audio_utils.measure_audio(
            audio,
            sr,
            loop_start=(info.get("smpl") or {}).get("loop_start"),
            loop_end=(info.get("smpl") or {}).get("loop_end"),
        )
    prompt_text = prompts.critic_prompt(
        brief.style if brief else None,
        brief.to_dict() if brief else None,
        measured,
        generic=brief is None,
    )
    last_error: Exception | None = None
    for model in candidates:
        try:
            start = time.time()
            data, meta = client.critique_audio(
                model,
                excerpt,
                prompt_text,
                CRITIQUE_SCHEMA,
                validator=_critique_validator,
            )
            critique_obj = data if isinstance(data, AudioCritique) else _critique_validator(data)
            critique_obj.source = "audio-input"
            critique_obj.model = meta.get("model") or model
            critique_obj.measured = measured
            meta["model"] = critique_obj.model
            meta["latency_total_seconds"] = round(time.time() - start, 2)
            meta["excerpt"] = str(excerpt)
            meta["excerpt_bytes"] = excerpt.stat().st_size
            return {"critique": critique_obj, "meta": {"source": "openrouter", "effective": critique_obj.model, **meta}, "warnings": []}
        except BudgetError:
            raise
        except (AuthError, PayloadError):
            raise
        except (OpenRouterError, SchemaError) as exc:
            last_error = exc
            continue
    if not options.fallback_offline:
        raise OpenRouterError(f"crítico multimodal falhou: {last_error}")
    return _offline_critique_result(
        path, options, f"crítico multimodal falhou: {str(last_error)[:140]}"
    )


# ---------------------------------------------------------------------------
# Execução completa
# ---------------------------------------------------------------------------


def _copy_attempt_to_root(run: Path, render: dict[str, Any], slug: str) -> dict[str, Any]:
    """Copia os artefatos do melhor attempt para a raiz, preservando o attempt."""
    copied: dict[str, str] = {}
    mapping = {
        "wav": f"{slug}.wav",
        "raw_wav": f"{slug}_raw.wav",
        "reference_wav": f"{slug}_reference.wav",
        "ogg": f"{slug}.ogg",
        "midi": f"{slug}.mid",
        "work_midi": f"{slug}_work.mid",
    }
    source_map = {
        "wav": render["primary_wav"],
        "raw_wav": render["raw_wav"],
        "reference_wav": render["reference_wav"],
        "ogg": render.get("ogg"),
        "midi": render["midi"],
        "work_midi": render.get("work_midi"),
    }
    for key, name in mapping.items():
        source = source_map.get(key)
        if not source or not Path(source).is_file():
            continue
        destination = run / name
        if Path(source).resolve() != destination.resolve():
            shutil.copy2(source, destination)
        copied[key] = name
    stems: dict[str, str] = {}
    for layer, value in (render["files"].get("stems") or {}).items():
        source = Path(render["run_dir"]) / value
        if source.is_file():
            destination = run / Path(value).name
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)
            stems[layer] = destination.name
    if stems:
        copied["stems"] = stems
    return copied


def _write_partial_manifest(
    run: Path,
    description: str,
    options: RunOptions,
    *,
    status: str,
    error: str,
    usage: dict[str, Any] | None,
    revisions: list[dict[str, Any]],
) -> dict[str, Any]:
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "skill_version": __version__,
        "created_at": utc_now(),
        "run_id": options.run_id,
        "slug": run.name,
        "title": description[:80],
        "description": description,
        "mode": "offline" if options.offline else "openrouter",
        "status": status,
        "error": error,
        "usage": usage or {"cost_usd": 0.0, "calls": 0},
        "revisions": revisions,
        "warnings": [error],
    }
    save_json(run / "run.json", manifest)
    return manifest


def theme(description: str, options: RunOptions) -> dict[str, Any]:
    """Fluxo completo: planejar -> compor -> validar -> render -> criticar -> revisar -> master."""
    started = time.time()
    options.description = description
    if options.dry_run:
        return describe_run(description, options)
    if options.max_revisions < 0:
        raise UsageError("--max-revisions não pode ser negativo")
    client: OpenRouterClient | None = None
    warnings: list[str] = []
    if not options.offline:
        try:
            client = OpenRouterClient(
                timeout=options.timeout,
                budget_usd=options.budget_usd,
                verbose=options.verbose,
            )
        except OpenRouterError as exc:
            if not options.fallback_offline:
                raise
            warnings.append(f"sem acesso ao OpenRouter ({str(exc)[:160]}); executando offline")
            options.offline = True
    run_dir: Path | None = None
    revisions: list[dict[str, Any]] = []
    ledger_written = False
    budget_hit = False
    try:
        try:
            plan_result = plan(description, options, client)
        except BudgetError as exc:
            if not options.fallback_offline:
                raise
            budget_hit = True
            warnings.append(
                f"orçamento esgotado no diretor: {exc}; brief determinístico usado e nenhuma nova chamada paga será feita"
            )
            options.offline = True
            offline_brief, parse_warnings = prompts.parse_explicit_brief(
                description, options.style, seed=options.seed
            )
            warnings.extend(item.get("message", "") for item in parse_warnings if item.get("message"))
            plan_result = {
                "brief": offline_brief,
                "meta": {"source": "offline-fallback", "model": None, "effective": None, "budget_exceeded": True},
                "warnings": [],
            }
        brief: MusicalBrief = plan_result["brief"]
        warnings.extend(plan_result.get("warnings", []))
        slug = slugify(brief.title)
        run_dir = resolve_run_dir(options, slug)
        options.run_id = options.run_id or run_dir.name
        save_json(run_dir / "brief.json", brief.to_dict())

        stage_meta: dict[str, Any] = {"director": plan_result.get("meta") or {}}
        feedback: dict[str, Any] | None = None
        issues: list[dict[str, str]] | None = None
        previous: CompositionBlueprint | None = None
        blueprint: CompositionBlueprint | None = None
        best: dict[str, Any] | None = None
        invalid = False
        critique_result: dict[str, Any] | None = None
        validation: dict[str, Any] = {}

        total_attempts = 1 if (options.offline or options.no_critic) else max(1, int(options.max_revisions) + 1)
        for attempt in range(1, total_attempts + 1):
            revision_started = time.time()
            attempt_dir = run_dir / "revisions" / f"r{attempt}"
            attempt_dir.mkdir(parents=True, exist_ok=True)
            try:
                compose_result = compose(
                    brief,
                    options,
                    client,
                    feedback=feedback,
                    issues=issues,
                    previous=previous,
                )
            except BudgetError as exc:
                warnings.append(f"orçamento esgotado no compositor: {exc}; compositor offline aplicado sem nova cobrança")
                budget_hit = True
                offline_blueprint, offline_fixes = sanitize_composition(compose_offline(brief))
                offline_issues = validate_composition(offline_blueprint)
                compose_result = {
                    "blueprint": offline_blueprint,
                    "meta": {"source": "offline-fallback", "model": None, "effective": None, "fixes": offline_fixes},
                    "warnings": ["compositor offline usado após orçamento esgotado"],
                    "issues": [issue.to_dict() for issue in offline_issues],
                    "score": score_issues(offline_issues),
                }
            blueprint = compose_result["blueprint"]
            warnings.extend(compose_result.get("warnings", []))
            stage_meta["composer"] = compose_result.get("meta") or {}
            issues_found = validate_composition(blueprint)
            report = score_issues(issues_found)
            validation = {"score": report, "issues": [issue.to_dict() for issue in issues_found]}
            save_json(attempt_dir / "blueprint.json", blueprint.to_dict())
            if report["errors"]:
                invalid = True
                revisions.append(
                    {
                        "attempt": attempt,
                        "source": compose_result["meta"].get("source"),
                        "validation": validation,
                        "critique": None,
                        "render": None,
                        "seconds": round(time.time() - revision_started, 2),
                        "error": "QA com erros; render bloqueado",
                    }
                )
                break
            try:
                render = render_to_files(blueprint, options, attempt_dir, verbose=options.verbose)
            except DependencyError:
                raise
            warnings.extend(render.get("warnings", []))
            if options.no_critic or budget_hit:
                critique_result = None
            else:
                try:
                    critique_result = critique(
                        render["primary_wav"],
                        brief,
                        options,
                        client,
                        measured=render.get("measurements"),
                    )
                    warnings.extend(critique_result.get("warnings", []))
                    stage_meta["critic"] = critique_result.get("meta") or {}
                except BudgetError as exc:
                    warnings.append(f"orçamento esgotado na crítica: {exc}")
                    budget_hit = True
                    critique_result = None
            critique_obj = critique_result["critique"] if critique_result else None
            if critique_result:
                save_json(attempt_dir / "critique.json", critique_obj.to_dict())
            revision = {
                "attempt": attempt,
                "source": compose_result["meta"].get("source"),
                "model": compose_result["meta"].get("effective"),
                "validation": validation,
                "critique": critique_obj.to_dict() if critique_obj else None,
                "render": {
                    "wav": _relative(run_dir, render["primary_wav"]),
                    "ogg": _relative(run_dir, render.get("ogg")),
                    "midi": _relative(run_dir, render["midi"]),
                    "loop": render["loop"],
                    "measurements": render.get("measurements"),
                    "backend": render.get("backend"),
                    "artifacts": render.get("artifacts"),
                },
                "seconds": round(time.time() - revision_started, 2),
                "usage": client.usage.to_dict() if client else {"cost_usd": 0.0, "calls": 0},
            }
            revisions.append(revision)
            candidate = {
                "attempt": attempt,
                "render": render,
                "blueprint": blueprint,
                "critique": critique_obj,
                "validation": validation,
            }
            key = (
                1 if critique_obj and critique_obj.approved else 0,
                critique_obj.score_1_to_10 if critique_obj else 0,
                report["score"],
                attempt,
            )
            if best is None or key > best["key"]:
                best = {**candidate, "key": key}
            approved = bool(critique_obj and critique_obj.approved)
            if approved:
                break
            if budget_hit:
                break
            if options.offline or options.no_critic:
                break
            if attempt >= total_attempts:
                break
            if critique_obj is not None:
                feedback = critique_obj.to_dict()
            issues = [item for item in validation["issues"] if item.get("severity") == "error"]
            previous = blueprint

        if best is None or blueprint is None:
            status = "invalid"
            critique_result = None
            manifest_files: dict[str, Any] = {}
            render = None
        else:
            blueprint = best["blueprint"]
            render = best["render"]
            critique_result = {"critique": best["critique"]} if best["critique"] else None
            validation = best["validation"]
            save_json(run_dir / "blueprint.json", blueprint.to_dict())
            if best["critique"]:
                save_json(run_dir / "critique.json", best["critique"].to_dict())
            manifest_files = _copy_attempt_to_root(run_dir, render, slug)
            render = {**render}
            render["files"] = {**render["files"], **manifest_files}
            render["primary_wav"] = str(run_dir / f"{slug}.wav")
            render["raw_wav"] = str(run_dir / f"{slug}_raw.wav")
            render["midi"] = str(run_dir / f"{slug}.mid")
            render["reference_wav"] = str(run_dir / f"{slug}_reference.wav")
            render["ogg"] = str(run_dir / f"{slug}.ogg") if (run_dir / f"{slug}.ogg").exists() else None
            status = "approved" if (best["critique"] and best["critique"].approved) else "review"
            if budget_hit:
                status = "budget_exceeded"
            if invalid:
                status = "invalid"
            # Medição determinística não é aprovação artística.
            if (options.offline or options.no_critic) and status == "approved":
                status = "review"

        export_result: dict[str, Any] | None = None
        models = _describe_models(options)
        for role, meta in stage_meta.items():
            if role in models and isinstance(meta, dict):
                models[role]["effective"] = meta.get("effective") or meta.get("model")
                models[role]["source"] = meta.get("source") or models[role].get("source")
        usage = client.usage.to_dict() if client else {
            "cost_usd": 0.0, "assumed_usd": 0.0, "committed_usd": 0.0, "calls": 0,
            "unverified_calls": 0, "cost_known": True,
        }
        artifacts = {}
        for value in (manifest_files or {}).values():
            if isinstance(value, dict):
                for name in value.values():
                    if name and (run_dir / name).is_file():
                        artifacts[name] = _sha256(run_dir / name)
            elif value and (run_dir / value).is_file():
                artifacts[value] = _sha256(run_dir / value)
        files_public: dict[str, Any] = {
            "wav": manifest_files.get("wav"),
            "raw_wav": manifest_files.get("raw_wav"),
            "reference": manifest_files.get("reference_wav"),
            "ogg": manifest_files.get("ogg"),
            "midi": manifest_files.get("midi"),
            "work_midi": manifest_files.get("work_midi"),
            "brief": "brief.json",
            "blueprint": "blueprint.json",
            "critique": "critique.json" if (run_dir / "critique.json").exists() else None,
            "stems": manifest_files.get("stems") or {},
        }
        manifest: dict[str, Any] = {
            "manifest_version": MANIFEST_VERSION,
            "skill_version": __version__,
            "created_at": utc_now(),
            "run_id": options.run_id or run_dir.name,
            "run_dir": str(run_dir),
            "slug": slug,
            "title": brief.title,
            "description": description,
            "mode": "offline" if options.offline else "openrouter",
            "status": status,
            "options": {
                "sr": options.sr,
                "stems": options.stems,
                "engine": options.engine,
                "backend": options.backend,
                "soundfont": options.soundfont,
                "max_revisions": options.max_revisions,
                "attempts": len(revisions),
                "budget_usd": options.budget_usd,
                "seed": options.seed,
                "style": options.style,
                "force": options.force,
                "run_id": options.run_id,
            },
            "models": models,
            "brief": brief.to_dict(),
            "validation": validation,
            "stats": music_stats(blueprint) if blueprint is not None else None,
            "critique": critique_result["critique"].to_dict() if critique_result else None,
            "revisions": revisions,
            "files": files_public,
            "loop": (render or {}).get("loop", {}),
            "stems": (render or {}).get("stems", []),
            "master": (render or {}).get("master", {}),
            "measurements": (render or {}).get("measurements", {}),
            "backend": (render or {}).get("backend", {}),
            "export": export_result,
            "usage": usage,
            "warnings": warnings,
            "artifacts": artifacts,
            "seconds": round(time.time() - started, 2),
        }
        save_json(run_dir / "run.json", manifest)
        append_usage(manifest)
        ledger_written = True
        if options.engine and render is not None:
            try:
                export_result = export_engine(
                    run_dir,
                    options.engine,
                    files={
                        "wav": manifest_files.get("wav"),
                        "ogg": manifest_files.get("ogg"),
                        "stems": manifest_files.get("stems") or {},
                    },
                    manifest=manifest,
                )
            except Exception as exc:  # noqa: BLE001 - export não derruba a corrida
                warnings.append(f"exportação para {options.engine} falhou: {str(exc)[:180]}")
            manifest["export"] = export_result
            manifest["warnings"] = warnings
            save_json(run_dir / "run.json", manifest)
        (run_dir / "README.md").write_text(_human_summary(manifest), encoding="utf-8")
        return manifest
    except BaseException as exc:
        usage = client.usage.to_dict() if client else {"cost_usd": 0.0, "calls": 0}
        status = "budget_exceeded" if isinstance(exc, BudgetError) else "error"
        target = run_dir
        if target is None:
            if isinstance(exc, UsageError):
                raise
            target = resolve_run_dir(options, slugify(description[:48] or "run"))
        manifest = _write_partial_manifest(
            target,
            description,
            options,
            status=status,
            error=f"{type(exc).__name__}: {str(exc)[:400]}",
            usage=usage,
            revisions=revisions,
        )
        if not ledger_written:
            append_usage(manifest)
        raise


def _human_summary(manifest: dict[str, Any]) -> str:
    loop = manifest.get("loop") or {}
    critique = manifest.get("critique") or {}
    loop_lines = (
        f"- Loop: start={loop.get('start_samples')} amostras, length={loop.get('length_samples')} "
        f"({loop.get('length_seconds')} s), wrap_around={loop.get('wrap_around')}\n"
        if loop.get("loop_type") == "loop"
        else "- One-shot (sem loop)\n"
    )
    return (
        f"# {manifest.get('title')}\n\n"
        f"Gerado por music-agent-skill {manifest.get('skill_version')} em {manifest.get('created_at')}.\n"
        f"Run id: `{manifest.get('run_id')}` — status: **{manifest.get('status')}**\n\n"
        f"- Estilo: {manifest.get('brief', {}).get('style')} | BPM: {manifest.get('brief', {}).get('bpm')} | "
        f"Modo: {manifest.get('brief', {}).get('mode')} | Métrica: "
        f"{manifest.get('brief', {}).get('beats_per_bar')}/{manifest.get('brief', {}).get('beat_unit')}\n"
        f"- Validação: {manifest.get('validation', {}).get('score', {})}\n"
        f"- Crítica: {critique.get('score_1_to_10', 'n/a')}/10 (aprovado: {critique.get('approved')})\n"
        f"- Backend: {(manifest.get('backend') or {}).get('effective')}\n"
        f"{loop_lines}"
        f"- WAV: `{Path(manifest.get('files', {}).get('wav') or '').name}`\n"
        f"- OGG: `{Path(manifest.get('files', {}).get('ogg') or '').name}`\n"
        f"- Custo observado: US$ {manifest.get('usage', {}).get('cost_usd', 0.0):.4f} "
        f"(estimado: US$ {manifest.get('usage', {}).get('assumed_usd', 0.0):.4f})\n"
    )


# ---------------------------------------------------------------------------
# Dry-run
# ---------------------------------------------------------------------------


def describe_run(description: str, options: RunOptions) -> dict[str, Any]:
    """Plano sem rede; estimativa derivada do catálogo, nunca de constantes."""
    brief, parse_warnings = prompts.parse_explicit_brief(description, options.style, seed=options.seed)
    if options.bpm:
        if not (60 <= int(options.bpm) <= 200):
            raise UsageError(f"--bpm fora de 60..200: {options.bpm}")
        brief.bpm = int(options.bpm)
    attempts = 1 if (options.offline or options.no_critic) else max(1, int(options.max_revisions) + 1)
    planned = {
        "director": 0 if options.offline else 1,
        "composer": 0 if options.offline else attempts,
        "critic": 0 if (options.offline or options.no_critic) else attempts,
    }
    models = _describe_models(options)
    estimate = 0.0
    assumptions = [
        "estimativa de texto: ~1.500 tokens de entrada e ~1.000 de saída para direção; "
        "~4.000/12.000 para composição; ~4.000/1.000 por escuta do crítico",
        "áudio de entrada do crítico não é estimado em tokens pelo catálogo; pode variar por provedor",
    ]
    details: dict[str, Any] = {}
    for role, calls in planned.items():
        if not calls:
            continue
        chosen = (models.get(role) or {}).get("chosen")
        if not chosen:
            continue
        info = catalog.load_catalog_cache() or {}
        index = catalog.catalog_index(info.get("models") or [])
        billing = catalog.model_billing(chosen, index.get(chosen))
        per_call: float | None = None
        if billing["kind"] == "per_request":
            per_call = float(billing["usd"])
        elif billing["kind"] == "per_token":
            tokens = {
                "director": (1500, 1000),
                "composer": (4000, 12000),
                "critic": (4000, 1000),
            }.get(role, (1000, 1000))
            per_call = catalog.estimate_text_cost(
                chosen,
                prompt_tokens=tokens[0],
                completion_tokens=tokens[1],
                model=index.get(chosen),
            )
        if per_call is None:
            details[role] = {"model": chosen, "calls": calls, "estimated_usd": None, "reason": "preço desconhecido"}
            estimate = math.nan
        else:
            details[role] = {"model": chosen, "calls": calls, "per_call_usd": round(per_call, 6), "estimated_usd": round(per_call * calls, 6)}
            if not math.isnan(estimate):
                estimate += per_call * calls
    budget_ok = True
    if options.budget_usd is not None:
        budget_ok = (not math.isnan(estimate)) and estimate <= float(options.budget_usd) + 1e-12
    return {
        "dry_run": True,
        "mode": "offline" if options.offline else "openrouter",
        "estimated_brief": brief.to_dict(),
        "constraints": _constraints_from_description(description),
        "models": models,
        "planned_calls": planned,
        "estimate": details,
        "estimated_cost_usd": None if math.isnan(estimate) else round(estimate, 6),
        "budget_usd": options.budget_usd,
        "budget_ok": budget_ok,
        "assumptions": assumptions,
        "warnings": [item.get("message", "") for item in parse_warnings if item.get("message")],
        "output_dir": str(options.output_path(slugify(brief.title))),
        "engine": options.engine,
        "stems": bool(options.stems),
        "note": "nenhuma chamada de API foi feita; remova --dry-run para executar",
    }


# ---------------------------------------------------------------------------
# Operações isoladas (CLI)
# ---------------------------------------------------------------------------


def render_command(blueprint_path: str | Path, options: RunOptions) -> dict[str, Any]:
    data = load_json(blueprint_path)
    blueprint = require_blueprint(data)
    blueprint, fixes = sanitize_composition(blueprint)
    issues = validate_composition(blueprint)
    report = score_issues(issues)
    if report["errors"]:
        raise SchemaError(
            "blueprint reprovado pela QA; render bloqueado",
            [issue.to_dict() for issue in issues if issue.severity == "error"],
        )
    slug = slugify(blueprint.brief.title)
    run_dir = resolve_run_dir(options, slug)
    save_json(run_dir / "blueprint.json", blueprint.to_dict())
    result = render_to_files(blueprint, options, run_dir, verbose=options.verbose)
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "skill_version": __version__,
        "created_at": utc_now(),
        "run_id": options.run_id or run_dir.name,
        "run_dir": str(run_dir),
        "slug": slug,
        "title": blueprint.brief.title,
        "mode": "render-only",
        "status": "rendered",
        "brief": blueprint.brief.to_dict(),
        "validation": {"score": report, "issues": [issue.to_dict() for issue in issues]},
        "files": {
            "wav": result["files"].get("wav"),
            "raw_wav": result["files"].get("raw_wav"),
            "reference": result["files"].get("reference"),
            "ogg": result["files"].get("ogg"),
            "midi": result["files"].get("midi"),
            "work_midi": result["files"].get("work_midi"),
            "stems": result["files"].get("stems") or {},
        },
        "render": {key: value for key, value in result.items() if key not in ("stems",)},
        "loop": result["loop"],
        "master": result["master"],
        "measurements": result["measurements"],
        "backend": result["backend"],
        "artifacts": result["artifacts"],
        "export": None,
        "usage": {"cost_usd": 0.0, "assumed_usd": 0.0, "committed_usd": 0.0, "calls": 0, "cost_known": True},
        "warnings": result.get("warnings", []) + [f"{len(fixes)} correções determinísticas"],
        "seconds": result.get("seconds", 0),
    }
    save_json(run_dir / "run.json", manifest)
    export_result: dict[str, Any] | None = None
    if options.engine:
        export_result = export_engine(
            run_dir,
            options.engine,
            files={
                "wav": manifest["files"].get("wav"),
                "ogg": manifest["files"].get("ogg"),
                "stems": manifest["files"].get("stems") or {},
            },
            manifest=manifest,
        )
        manifest["export"] = export_result
        save_json(run_dir / "run.json", manifest)
    return {
        "blueprint": blueprint,
        "render": result,
        "validation": report,
        "fixes": fixes,
        "warnings": result.get("warnings", []),
        "files": manifest["files"],
        "run_dir": str(run_dir),
        "export": export_result,
    }


def master_command(
    wav_path: str | Path,
    options: RunOptions,
    *,
    make_ogg: bool = True,
    lufs: float = -16.0,
) -> dict[str, Any]:
    path = Path(wav_path)
    meta = read_metadata(path)
    sr = int(meta["sample_rate"])
    frames = int(meta["frames"])
    smpl = meta.get("smpl") or {}
    loop_start = smpl.get("loop_start")
    loop_end = smpl.get("loop_end")
    run_dir = path.parent
    normalized = run_dir / f"{path.stem}_normalized.wav"
    master_info = audio_utils.loudnorm_two_pass(
        path, normalized, target_lufs=lufs, true_peak=-1.5, sr=sr
    )
    master_wav = run_dir / f"{path.stem}_master.wav"
    if normalized.exists():
        audio_norm, sr_norm, _ = read_wav(normalized)
        write_wav(master_wav, audio_norm, sr_norm, loop_start, loop_end, cue_markers=True)
    else:
        audio, _sr, _ = read_wav(path)
        write_wav(master_wav, audio, sr, loop_start, loop_end, cue_markers=True)
    final_audio, final_sr, final_info = read_wav(master_wav)
    measurements = audio_utils.measure_audio(
        final_audio,
        final_sr,
        loop_start=loop_start,
        loop_end=loop_end,
    )
    measured_loudness = audio_utils.measure_loudness_target(
        master_wav, target_lufs=lufs, true_peak=-1.5
    )
    result: dict[str, Any] = {
        "master_wav": str(master_wav),
        "loudnorm": master_info,
        "loop": LoopRegion(start=int(loop_start), end=int(loop_end)).to_dict(final_sr)
        if loop_start is not None and loop_end is not None
        else {"start_samples": None},
        "measurements": measurements,
        "measured_loudness": measured_loudness,
        "frames": int(final_info.get("frames", frames)),
    }
    if make_ogg and loop_start is not None and loop_end is not None:
        ogg = run_dir / f"{path.stem}.ogg"
        region = LoopRegion(start=int(loop_start), end=int(loop_end))
        result["ogg"] = audio_utils.export_ogg(
            master_wav,
            ogg,
            loop_start=region.start,
            loop_length=region.length,
            sr=final_sr,
            normalize=False,
        )
        result["ogg"]["path"] = str(ogg)
        if not result["ogg"].get("available"):
            result["ogg"]["path"] = None
    return result


def loop_command(
    wav_path: str | Path,
    *,
    start: int | None = None,
    length: int | None = None,
    detect: bool = False,
    min_seconds: float = 5.0,
    max_seconds: float | None = None,
    apply_mode: str = "none",
) -> dict[str, Any]:
    path = Path(wav_path)
    meta = read_metadata(path)
    frames = int(meta["frames"])
    sr = int(meta["sample_rate"])
    detection: dict[str, Any] | None = None
    if detect:
        detection = audio_utils.detect_loop(
            path, min_seconds=min_seconds, max_seconds=max_seconds, max_candidates=8
        )
        best = detection.get("best")
        if best is None:
            return {
                "path": str(path),
                "sample_rate": sr,
                "frames": frames,
                "detection": detection,
                "applied": [],
                "warnings": ["nenhum candidato de loop confiável; nenhuma tag foi escrita"],
                "loop": None,
            }
        start = int(best["start"])
        length = int(best["loop_length_samples"])
    if start is None:
        start = 0
    if length is None:
        length = frames - start
    try:
        region = LoopRegion.from_start_length(int(start), int(length))
        region.validate_frames(frames, allow_full=True)
    except ValueError as exc:
        raise SchemaError(
            f"loop inválido: start={start} length={length} frames={frames}",
            [{"path": "loop", "message": str(exc)}],
        ) from exc
    result: dict[str, Any] = {
        "path": str(path),
        "sample_rate": sr,
        "frames": frames,
        "loop_start": region.start,
        "loop_end": region.end,
        "loop_end_exclusive": region.end_exclusive,
        "loop_length": region.length,
        "loop_start_seconds": round(region.start / sr, 9),
        "loop_length_seconds": round(region.length / sr, 9),
        "detection": detection,
        "applied": [],
        "warnings": [],
    }
    if apply_mode in ("both", "wav", "ogg", "none"):
        if apply_mode in ("both", "wav"):
            marked = mark_loop_metadata(path, region.start, region.end, cue_markers=True)
            verify = loop_seconds(path)
            if (
                verify.get("loop_start_samples") != region.start
                or verify.get("loop_length_samples") != region.length
            ):
                raise DataError("metadados gravados não conferem com o loop pedido")
            result["applied"].append("wav")
            result["marked"] = marked
            result["data_sha256_preserved"] = True
        if apply_mode in ("both", "ogg"):
            if not audio_utils.has_ffmpeg():
                result["warnings"].append(audio_utils.FFMPEG_ERROR_HINT)
            else:
                ogg_path = path.with_suffix(".ogg")
                ogg = audio_utils.export_ogg(
                    path,
                    ogg_path,
                    loop_start=region.start,
                    loop_length=region.length,
                    sr=sr,
                    normalize=False,
                )
                result["ogg"] = ogg
                if ogg.get("available") and ogg_path.is_file() and ogg.get("loop_tags_ok"):
                    result["applied"].append("ogg")
                else:
                    result["warnings"].append("OGG não foi produzido com as tags esperadas; não marcado como aplicado")
    return result


def export_command(
    run_dir: str | Path,
    engine: str,
    out_dir: str | Path | None = None,
    *,
    allow_partial: bool = False,
) -> dict[str, Any]:
    return export_engine(run_dir, engine, out_dir=out_dir)


def cost_summary() -> dict[str, Any]:
    """Lê o histórico de custos gravado em state_dir/usage.jsonl."""
    from . import state_dir

    ledger = state_dir() / "usage.jsonl"
    entries: list[dict[str, Any]] = []
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    def entry_cost(item: dict[str, Any]) -> tuple[float, float]:
        usage = item.get("usage") or {}
        try:
            observed = float(usage.get("cost_usd") or item.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            observed = 0.0
        try:
            assumed = float(usage.get("assumed_usd") or 0.0)
        except (TypeError, ValueError):
            assumed = 0.0
        return observed, assumed

    total = 0.0
    assumed_total = 0.0
    for item in entries:
        observed, assumed = entry_cost(item)
        total += observed
        assumed_total += assumed
    return {
        "entries": len(entries),
        "total_usd": round(total, 8),
        "assumed_usd": round(assumed_total, 8),
        "committed_usd": round(total + assumed_total, 8),
        "recent": entries[-10:],
        "ledger": str(ledger),
    }


def append_usage(run_manifest: dict[str, Any]) -> None:
    """Acrescenta a linha de custo do run ao ledger global (uma vez)."""
    from . import ensure_state_dir

    try:
        ledger = ensure_state_dir() / "usage.jsonl"
        entry = {
            "timestamp": utc_now(),
            "run_id": run_manifest.get("run_id"),
            "slug": run_manifest.get("slug"),
            "mode": run_manifest.get("mode"),
            "usage": run_manifest.get("usage"),
            "status": run_manifest.get("status"),
        }
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
