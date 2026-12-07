"""Pipeline multi-agente: director -> compositor -> validadores -> render ->
crítico multimodal -> revisão -> master -> export.

O mesmo pipeline roda 100% offline (compositor determinístico + crítico por
medição) e 100% via OpenRouter. O estado de cada execução fica em
``output/<slug>/run.json`` com custos, validação, crítica e arquivos gerados.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_OUTPUT_DIR, MANIFEST_VERSION, __version__, catalog, prompts
from . import audio as audio_utils
from .compose_offline import compose_offline
from .dsp import render_composition
from .engines import export_engine
from .midiio import write_midi, write_midi_stems
from .openrouter import (
    BudgetError,
    OpenRouterClient,
    OpenRouterError,
)
from .qa import (
    music_stats,
    sanitize_composition,
    score_issues,
    validate_composition,
)
from .schemas import (
    BLUEPRINT_SCHEMA,
    BRIEF_SCHEMA,
    CRITIQUE_SCHEMA,
    AudioCritique,
    CompositionBlueprint,
    MusicalBrief,
    SchemaError,
    slugify,
    validate_blueprint,
    validate_brief,
)
from .wavio import read_wav, write_wav


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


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

    def output_path(self, slug: str) -> Path:
        return (self.out_dir or (DEFAULT_OUTPUT_DIR / slug)).expanduser()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def save_json(path: str | Path, data: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    temporary.replace(target)
    return target


def load_json(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaError(
            f"JSON inválido em {path}: {exc}",
            [{"path": "$", "message": str(exc)}],
        ) from exc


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


def _system_message(text: str, model: str) -> dict[str, Any]:
    """Mensagem de sistema com prompt caching explícito para a família Anthropic."""
    if model.startswith("anthropic/"):
        return {
            "role": "system",
            "content": [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}],
        }
    return {"role": "system", "content": text}


def _brief_validator(data: dict[str, Any]) -> MusicalBrief:
    brief, warnings = validate_brief(data)
    if not brief.title:
        raise SchemaError("brief sem título")
    return brief


def _blueprint_validator(data: dict[str, Any]) -> CompositionBlueprint:
    comp, _warnings = validate_blueprint(data)
    comp, _fixes = sanitize_composition(comp)
    issues = validate_composition(comp)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise SchemaError(
            "blueprint inválido",
            [issue.to_dict() for issue in errors],
        )
    return comp


#: Algumas famílias de modelos devolvem sinónimos das chaves mesmo com
#: json_schema (observado no Gemini 3.8 Flash: "melody_critique"). Normalizamos
#: em vez de falhar, mas exigimos conteúdo real nos três eixos da crítica.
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
    "actionable_fixes": (
        "actionable_fixes",
        "fixes",
        "sugestoes",
        "corrections",
        "acoes",
    ),
}


def normalize_critique_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Aceita sinónimos de chaves e devolve o contrato canónico."""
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
        normalized["actionable_fixes"] = [line.strip("-• \t") for line in fixes.splitlines() if line.strip()]
    if not isinstance(normalized.get("actionable_fixes"), list):
        normalized["actionable_fixes"] = []
    try:
        score = int(normalized.get("score_1_to_10", 5))
    except (TypeError, ValueError):
        score = 5
    normalized["score_1_to_10"] = max(1, min(10, score))
    if not isinstance(normalized.get("approved"), bool):
        normalized["approved"] = normalized["score_1_to_10"] >= 7 and not normalized["actionable_fixes"]
    for key in ("melody_feedback", "harmony_and_chip_feedback", "rhythm_and_loop_feedback"):
        if not isinstance(normalized.get(key), str):
            normalized[key] = str(normalized.get(key) or "")
    return normalized


def _critique_validator(data: dict[str, Any]) -> AudioCritique:
    normalized = normalize_critique_payload(data)
    missing = [
        key
        for key in (
            "melody_feedback",
            "harmony_and_chip_feedback",
            "rhythm_and_loop_feedback",
        )
        if not normalized.get(key)
    ]
    if missing:
        raise SchemaError(f"crítica incompleta; faltam {', '.join(missing)}")
    critique = AudioCritique.from_dict(normalized)
    critique.score_1_to_10 = max(1, min(10, int(critique.score_1_to_10)))
    return critique


# ---------------------------------------------------------------------------
# Planeamento e composição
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
    offline = options.offline
    info: dict[str, Any] = {"offline": offline}
    for role, override in (
        ("director", options.model_director),
        ("composer", options.model_composer),
        ("critic", options.model_critic),
    ):
        try:
            resolved = catalog.resolve_role(role, override=override, offline=True)
            info[role] = {"model": resolved["chosen"], "fallbacks": resolved["fallbacks"], "source": resolved["source"]}
        except Exception:  # noqa: BLE001 - relatório best-effort
            info[role] = {"model": override}
    info["neural"] = {"model": catalog.ROLE_MODELS["neural"][0]}
    return info


def plan(description: str, options: RunOptions, client: OpenRouterClient | None = None) -> dict[str, Any]:
    """Cena/descrição -> MusicalBrief."""
    options.description = description
    warnings: list[str] = []
    model_meta: dict[str, Any] = {}
    if options.offline:
        brief = prompts.offline_brief(description, options.style, seed=options.seed)
        if options.bpm:
            brief.bpm = int(options.bpm)
        return {"brief": brief, "meta": {"source": "offline"}, "warnings": warnings}

    client = client or _make_client(options)
    assert client is not None
    try:
        resolution = catalog.resolve_role(
            "director", override=options.model_director, client=client, offline=False
        )
        model = resolution["chosen"] or catalog.ROLE_MODELS["director"][0]
        system = prompts.DIRECTOR_INSTRUCTIONS
        user = f"DESCRIÇÃO DA CENA DO JOGO:\n{description}\n"
        if options.style:
            user += f"\nRESTRIÇÃO DO UTILIZADOR: estilo obrigatório = {options.style}\n"
        if options.bpm:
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
            requested = options.style.lower()
            if brief.style != requested and not requested.startswith(brief.style):
                warnings.append(
                    f"o director escolheu estilo {brief.style} (pedido: {options.style}); respeitado o pedido"
                )
                target = validate_brief({**brief.to_dict(), "style": options.style})[0]
                brief = target
        if options.bpm:
            brief.bpm = int(options.bpm)
        meta["latency_total_seconds"] = round(time.time() - start, 2)
        model_meta = {"model": model, "chain": resolution["chain"], "call": meta}
        return {"brief": brief, "meta": model_meta, "warnings": warnings}
    except (OpenRouterError, SchemaError) as exc:
        if not options.fallback_offline:
            raise
        warnings.append(f"director indisponível ({str(exc)[:180]}); brief determinístico usado")
        brief = prompts.offline_brief(description, options.style, seed=options.seed)
        if options.bpm:
            brief.bpm = int(options.bpm)
        return {"brief": brief, "meta": {"source": "offline-fallback", "error": str(exc)[:300]}, "warnings": warnings}


def compose(
    brief: MusicalBrief,
    options: RunOptions,
    client: OpenRouterClient | None = None,
    *,
    feedback: dict[str, Any] | None = None,
    issues: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """MusicalBrief -> CompositionBlueprint validado e sanitizado."""
    warnings: list[str] = []
    if options.offline:
        blueprint = compose_offline(brief)
        blueprint, fixes = sanitize_composition(blueprint)
        issues_found = validate_composition(blueprint)
        return {
            "blueprint": blueprint,
            "meta": {"source": "offline", "fixes": fixes},
            "warnings": warnings + [f"saneamento: {len(fixes)} correções"] if fixes else warnings,
            "issues": [issue.to_dict() for issue in issues_found],
            "score": score_issues(issues_found),
        }

    client = client or _make_client(options)
    assert client is not None
    try:
        resolution = catalog.resolve_role(
            "composer", override=options.model_composer, client=client, offline=False
        )
        model = resolution["chosen"] or catalog.ROLE_MODELS["composer"][0]
        system = prompts.composer_instructions(brief.style)
        user = (
            "MusicalBrief aprovado (JSON):\n"
            + json.dumps(brief.to_dict(), ensure_ascii=False, indent=2)
            + "\n\nGere o CompositionBlueprint completo (JSON estrito, nada além do JSON)."
        )
        if issues:
            user += "\n\n" + prompts.repair_prompt(issues, feedback)
        elif feedback:
            fixes = feedback.get("actionable_fixes") or []
            if fixes:
                user += (
                    "\n\nCRÍTICA DA VERSÃO ANTERIOR (incorpore estas correções): "
                    + "; ".join(str(item) for item in fixes[:10])
                )
        start = time.time()
        blueprint, meta = client.chat_structured(
            model,
            [_system_message(system, model), {"role": "user", "content": user}],
            BLUEPRINT_SCHEMA,
            "CompositionBlueprint",
            max_tokens=24000,
            validator=_blueprint_validator,
            repair_attempts=2,
            timeout=min(options.timeout, 480.0),
        )
        blueprint, fixes = sanitize_composition(blueprint)
        found = validate_composition(blueprint)
        report = score_issues(found)
        meta["latency_total_seconds"] = round(time.time() - start, 2)
        meta["model"] = model
        meta["fixes"] = fixes
        if fixes:
            warnings.append(f"{len(fixes)} correções determinísticas aplicadas ao blueprint do LLM")
        return {
            "blueprint": blueprint,
            "meta": {"source": "openrouter", "call": meta, "fixes": fixes},
            "warnings": warnings,
            "issues": [issue.to_dict() for issue in found],
            "score": report,
        }
    except BudgetError:
        raise  # orçamento é regra dura: nunca mascarar com fallback
    except (OpenRouterError, SchemaError) as exc:
        if not options.fallback_offline:
            raise
        warnings.append(
            f"compositor LLM falhou ({str(exc)[:180]}); compositor determinístico offline usado"
        )
        blueprint = compose_offline(brief)
        blueprint, fixes = sanitize_composition(blueprint)
        found = validate_composition(blueprint)
        return {
            "blueprint": blueprint,
            "meta": {"source": "offline-fallback", "error": str(exc)[:300], "fixes": fixes},
            "warnings": warnings,
            "issues": [issue.to_dict() for issue in found],
            "score": score_issues(found),
        }


# ---------------------------------------------------------------------------
# Render + master + export
# ---------------------------------------------------------------------------


def _write_stems(
    render_result: dict[str, Any], run_dir: Path, slug: str, blueprint: CompositionBlueprint
) -> list[str]:
    files: list[str] = []
    stems = render_result.get("stems") or {}
    for layer, audio in stems.items():
        stem_path = run_dir / f"{slug}_stem_{layer}.wav"
        write_wav(
            stem_path,
            audio,
            int(render_result["sr"]),
            render_result.get("loop_start"),
            render_result.get("loop_end"),
            cue_markers=True,
        )
        files.append(stem_path.name)
    if stems:
        write_midi_stems(blueprint, run_dir, stem=slug)
        files.extend(sorted(path.name for path in run_dir.glob(f"{slug}_stem_*.mid")))
    return files


def render_to_files(
    blueprint: CompositionBlueprint,
    options: RunOptions,
    run_dir: str | Path,
    *,
    verbose: bool = False,
) -> dict[str, Any]:
    """Renderiza o áudio, masteriza (loudnorm 2 passadas) e exporta WAV/OGG/MIDI/stems."""
    run = Path(run_dir)
    run.mkdir(parents=True, exist_ok=True)
    brief = blueprint.brief
    slug = slugify(brief.title)
    sr = int(options.sr)

    start = time.time()
    result = render_composition(blueprint, sr, stems=bool(options.stems))
    render_seconds = round(time.time() - start, 2)
    loop_start = result.get("loop_start")
    loop_end = result.get("loop_end")

    raw_wav = run / f"{slug}_raw.wav"
    write_wav(raw_wav, result["audio"], sr, loop_start, loop_end, cue_markers=True)

    final_wav = run / f"{slug}.wav"
    master_info: dict[str, Any] = {}
    if audio_utils.has_ffmpeg():
        normalized = run / f"{slug}_normalized.wav"
        master_info = audio_utils.loudnorm_two_pass(
            raw_wav,
            normalized,
            target_lufs=-16.0,
            true_peak=-1.5,
            sr=sr,
            lowpass_hz=None,
        )
        if normalized.exists():
            audio, actual_sr, _info = read_wav(normalized)
            write_wav(final_wav, audio, actual_sr, loop_start, loop_end, cue_markers=True)
            master_info["output"] = str(final_wav)
        else:
            write_wav(final_wav, result["audio"], sr, loop_start, loop_end, cue_markers=True)
    else:
        write_wav(final_wav, result["audio"], sr, loop_start, loop_end, cue_markers=True)
        master_info = {"available": False, "reason": audio_utils.FFMPEG_ERROR_HINT, "fallback": "raw"}

    files: list[str] = [raw_wav.name, final_wav.name]
    midi_path = write_midi(blueprint, run / f"{slug}.mid", repeat_loop_twice=True)
    files.append(midi_path.name)

    ogg_info: dict[str, Any] = {"available": False, "reason": "one_shot sem loop"}
    if brief.loop_type == "loop":
        # LOOPLENGTH é a CONTAGEM de amostras; loop_end é inclusivo.
        loop_length = (
            int(loop_end - loop_start + 1)
            if (loop_start is not None and loop_end is not None)
            else None
        )
        ogg_info = audio_utils.export_ogg(
            final_wav,
            run / f"{slug}.ogg",
            loop_start=loop_start,
            loop_length=loop_length,
            sr=sr,
            target_lufs=-16.0,
            true_peak=-1.5,
            normalize=False,  # o WAV final já passou pelo loudnorm de duas passadas
        )
        if ogg_info.get("available"):
            files.append(f"{slug}.ogg")

    if options.stems:
        files.extend(_write_stems(result, run, slug, blueprint))

    final_audio, final_sr, _final_info = read_wav(final_wav)
    measurements = audio_utils.measure_audio(
        final_audio, final_sr, loop_start=loop_start, loop_end=loop_end
    )
    loop_meta = audio_utils.read_vorbis_comments(run / f"{slug}.ogg") if (run / f"{slug}.ogg").exists() else {}

    return {
        "slug": slug,
        "run_dir": str(run),
        "files": files,
        "primary_wav": str(final_wav),
        "raw_wav": str(raw_wav),
        "midi": str(midi_path),
        "ogg": str(run / f"{slug}.ogg") if ogg_info.get("available") else None,
        "ogg_info": ogg_info,
        "loop": {
            "start_samples": loop_start,
            "end_samples": loop_end,
            "length_samples": (loop_end - loop_start + 1)
            if (loop_start is not None and loop_end is not None)
            else None,
            "start_seconds": round(loop_start / sr, 6) if loop_start is not None else None,
            "length_seconds": round((loop_end - loop_start + 1) / sr, 6)
            if (loop_start is not None and loop_end is not None)
            else None,
            "wrap_around": bool(result.get("wrap")),
            "loop_type": brief.loop_type,
            "ogg_tags": loop_meta,
        },
        "master": master_info,
        "measurements": measurements,
        "render_seconds": render_seconds,
        "stems": sorted(result.get("stems", {}).keys()),
        "layers": result.get("layers", []),
        "tracks": result.get("tracks"),
        "notes": result.get("notes"),
    }


# ---------------------------------------------------------------------------
# Crítico
# ---------------------------------------------------------------------------


def critique(
    wav_path: str | Path,
    brief: MusicalBrief,
    options: RunOptions,
    client: OpenRouterClient | None = None,
    *,
    measured: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Crítica do áudio: online (Gemini com entrada de áudio) ou offline (medição)."""
    path = Path(wav_path)
    if options.offline or options.no_critic:
        data = audio_utils.offline_critique(path)
        return {
            "critique": AudioCritique.from_dict(data),
            "meta": {"source": "offline", "model": "deterministic-meter"},
            "warnings": [] if options.offline else ["crítico LLM desativado (--no-critic)"],
        }
    client = client or _make_client(options)
    assert client is not None
    try:
        resolution = catalog.resolve_role(
            "critic", override=options.model_critic, client=client, offline=False
        )
        model = resolution["chosen"] or catalog.ROLE_MODELS["critic"][0]
        if not measured:
            audio, sr, info = read_wav(path)
            measured = audio_utils.measure_audio(
                audio, sr, loop_start=(info.get("smpl") or {}).get("loop_start"),
                loop_end=(info.get("smpl") or {}).get("loop_end"),
            )
        excerpt = audio_utils.make_critic_excerpt(path, path.with_name(path.stem + "_critic.mp3"))
        prompt_text = prompts.critic_prompt(brief.style, brief.to_dict(), measured)
        start = time.time()
        data, meta = client.critique_audio(model, excerpt, prompt_text, CRITIQUE_SCHEMA)
        critique_obj = _critique_validator(data)
        critique_obj.source = "audio-input"
        critique_obj.model = model
        critique_obj.measured = measured
        meta["model"] = model
        meta["latency_total_seconds"] = round(time.time() - start, 2)
        meta["excerpt"] = str(excerpt)
        return {"critique": critique_obj, "meta": meta, "warnings": []}
    except BudgetError:
        raise
    except (OpenRouterError, SchemaError) as exc:
        data = audio_utils.offline_critique(path)
        data["actionable_fixes"] = list(data.get("actionable_fixes") or []) + [
            f"crítico multimodal indisponível: {str(exc)[:120]}"
        ]
        return {
            "critique": AudioCritique.from_dict(data),
            "meta": {"source": "offline-fallback", "error": str(exc)[:300]},
            "warnings": [f"crítico multimodal falhou: {str(exc)[:180]}; usado crítico por medição"],
        }


# ---------------------------------------------------------------------------
# Execução completa
# ---------------------------------------------------------------------------


def theme(description: str, options: RunOptions) -> dict[str, Any]:
    """Fluxo completo: planejar -> compor -> validar -> renderizar -> criticar -> revisar -> master."""
    started = time.time()
    options.description = description
    if options.dry_run:
        return describe_run(description, options)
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
    plan_result = plan(description, options, client)
    brief: MusicalBrief = plan_result["brief"]
    warnings.extend(plan_result.get("warnings", []))
    slug = slugify(brief.title)
    run_dir = options.output_path(slug)
    run_dir.mkdir(parents=True, exist_ok=True)
    save_json(run_dir / "brief.json", brief.to_dict())

    revisions: list[dict[str, Any]] = []
    feedback: dict[str, Any] | None = None
    issues: list[dict[str, str]] | None = None
    blueprint: CompositionBlueprint | None = None
    render: dict[str, Any] | None = None
    critique_result: dict[str, Any] | None = None
    validation: dict[str, Any] = {}
    budget_hit = False

    for attempt in range(1, max(1, int(options.max_revisions)) + 1):
        revision_started = time.time()
        try:
            compose_result = compose(
                brief,
                options,
                client,
                feedback=feedback,
                issues=issues,
            )
        except BudgetError as exc:
            # Orçamento é regra dura: para de chamar a API, mas ainda entrega uma
            # faixa completa usando o compositor determinístico offline.
            warnings.append(f"orçamento esgotado no compositor: {exc}; fallback offline aplicado")
            budget_hit = True
            offline_blueprint, offline_fixes = sanitize_composition(compose_offline(brief))
            offline_issues = validate_composition(offline_blueprint)
            compose_result = {
                "blueprint": offline_blueprint,
                "meta": {"source": "offline-fallback", "fixes": offline_fixes},
                "warnings": ["compositor offline usado após estourar o orçamento"],
                "issues": [issue.to_dict() for issue in offline_issues],
                "score": score_issues(offline_issues),
            }
        blueprint = compose_result["blueprint"]
        warnings.extend(compose_result.get("warnings", []))
        issues_found = validate_composition(blueprint)
        report = score_issues(issues_found)
        validation = {
            "score": report,
            "issues": [issue.to_dict() for issue in issues_found],
        }
        save_json(run_dir / "blueprint.json", blueprint.to_dict())
        render = render_to_files(blueprint, options, run_dir, verbose=options.verbose)
        if options.no_critic or budget_hit:
            critique_result = None
            if budget_hit:
                warnings.append("crítica pulada: orçamento esgotado")
        else:
            try:
                critique_result = critique(
                    render["primary_wav"], brief, options, client, measured=render.get("measurements")
                )
                warnings.extend(critique_result.get("warnings", []))
            except BudgetError as exc:
                warnings.append(f"orçamento esgotado na crítica: {exc}")
                budget_hit = True
                critique_result = None
        critique_obj = critique_result["critique"] if critique_result else None
        if critique_result:
            save_json(run_dir / "critique.json", critique_obj.to_dict())
        revisions.append(
            {
                "attempt": attempt,
                "source": compose_result["meta"].get("source"),
                "model": compose_result["meta"].get("call", {}).get("model") if isinstance(compose_result["meta"].get("call"), dict) else None,
                "validation": validation,
                "critique": critique_obj.to_dict() if critique_obj else None,
                "render": {
                    "wav": render["primary_wav"],
                    "ogg": render.get("ogg"),
                    "loop": render["loop"],
                    "measurements": render.get("measurements"),
                },
                "seconds": round(time.time() - revision_started, 2),
                "usage": client.usage.to_dict() if client else None,
            }
        )
        if budget_hit:
            break
        enough = bool(critique_obj and critique_obj.approved) or report["score"] >= 88
        if enough or attempt >= int(options.max_revisions):
            break
        if critique_obj is not None:
            feedback = critique_obj.to_dict()
        issues = [item for item in validation["issues"] if item.get("severity") == "error"]
        if options.verbose:
            print(
                f"[pipeline] revisão {attempt}: score validação {report['score']}, "
                f"crítica {critique_obj.score_1_to_10 if critique_obj else 'n/a'}/10",
                file=__import__("sys").stderr,
            )

    assert blueprint is not None, "pipeline terminou sem blueprint"
    assert render is not None, "pipeline terminou sem render"

    export_result: dict[str, Any] | None = None
    if options.engine:
        try:
            export_result = export_engine(run_dir, options.engine)
        except Exception as exc:  # noqa: BLE001 - export não deve derrubar a corrida
            warnings.append(f"exportação para {options.engine} falhou: {str(exc)[:180]}")

    manifest: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "skill_version": __version__,
        "created_at": utc_now(),
        "slug": slug,
        "title": brief.title,
        "description": description,
        "mode": "offline" if options.offline else "openrouter",
        "options": {
            "sr": options.sr,
            "stems": options.stems,
            "engine": options.engine,
            "max_revisions": options.max_revisions,
            "budget_usd": options.budget_usd,
            "seed": options.seed,
            "style": options.style,
        },
        "models": _describe_models(options),
        "brief": brief.to_dict(),
        "validation": validation,
        "stats": music_stats(blueprint),
        "critique": critique_result["critique"].to_dict() if critique_result else None,
        "revisions": revisions,
        "files": {
            "wav": render["primary_wav"],
            "raw_wav": render["raw_wav"],
            "ogg": render.get("ogg"),
            "midi": render["midi"],
            "brief": str(run_dir / "brief.json"),
            "blueprint": str(run_dir / "blueprint.json"),
            "critique": str(run_dir / "critique.json") if critique_result else None,
            "stems": [str(run_dir / name) for name in render["files"] if "_stem_" in name],
        },
        "loop": render["loop"],
        "stems": render.get("stems", []),
        "stems_files": [str(run_dir / name) for name in render["files"] if "_stem_" in name],
        "master": render["master"],
        "measurements": render["measurements"],
        "export": export_result,
        "usage": client.usage.to_dict() if client else {"cost_usd": 0.0, "calls": 0},
        "warnings": warnings,
        "status": (
            "budget_exceeded"
            if budget_hit
            else ("approved" if (critique_result and critique_result["critique"].approved) else "review")
        ),
        "seconds": round(time.time() - started, 2),
    }
    save_json(run_dir / "run.json", manifest)
    append_usage(manifest)

    # Um resumo legível para humanos.
    (run_dir / "README.md").write_text(_human_summary(manifest), encoding="utf-8")
    return manifest


def _human_summary(manifest: dict[str, Any]) -> str:
    loop = manifest.get("loop") or {}
    critique = manifest.get("critique") or {}
    loop_lines = (
        f"- Loop: start={loop.get('start_samples')} amostras ({loop.get('start_seconds')} s), "
        f"length={loop.get('length_samples')} ({loop.get('length_seconds')} s), "
        f"wrap_around={loop.get('wrap_around')}\n"
        if loop.get("loop_type") == "loop"
        else "- One-shot (sem loop)\n"
    )
    return (
        f"# {manifest.get('title')}\n\n"
        f"Gerado por music-agent-skill {manifest.get('skill_version')} em {manifest.get('created_at')}.\n\n"
        f"- Estilo: {manifest.get('brief', {}).get('style')} | BPM: {manifest.get('brief', {}).get('bpm')} | "
        f"Modo: {manifest.get('brief', {}).get('mode')}\n"
        f"- Validação: {manifest.get('validation', {}).get('score', {})}\n"
        f"- Crítica: {critique.get('score_1_to_10', 'n/a')}/10 (aprovado: {critique.get('approved')})\n"
        f"{loop_lines}"
        f"- WAV: `{Path(manifest.get('files', {}).get('wav', '')).name}`\n"
        f"- OGG: `{Path(manifest.get('files', {}).get('ogg') or '').name}`\n"
        f"- Custo OpenRouter: US$ {manifest.get('usage', {}).get('cost_usd', 0.0):.4f}\n"
    )


def describe_run(description: str, options: RunOptions) -> dict[str, Any]:
    """Plano de execução sem chamar a rede (``--dry-run``)."""
    brief = prompts.offline_brief(description, options.style, seed=options.seed)
    if options.bpm:
        brief.bpm = int(options.bpm)
    models = _describe_models(options)
    if options.offline:
        estimate = 0.0
    else:
        estimate = 0.03 + 0.02 * max(1, int(options.max_revisions))
    return {
        "dry_run": True,
        "mode": "offline" if options.offline else "openrouter",
        "estimated_brief": brief.to_dict(),
        "models": models,
        "planned_calls": {
            "director": 1 if not options.offline else 0,
            "composer": max(1, int(options.max_revisions)) if not options.offline else 0,
            "critic": 0 if (options.offline or options.no_critic) else max(1, int(options.max_revisions)),
        },
        "estimated_cost_usd": round(estimate, 4),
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
    blueprint, warnings = validate_blueprint(data)
    blueprint, fixes = sanitize_composition(blueprint)
    issues = validate_composition(blueprint)
    report = score_issues(issues)
    slug = slugify(blueprint.brief.title)
    run_dir = options.output_path(slug)
    save_json(run_dir / "blueprint.json", blueprint.to_dict())
    result = render_to_files(blueprint, options, run_dir, verbose=options.verbose)
    save_json(
        run_dir / "run.json",
        {
            "manifest_version": MANIFEST_VERSION,
            "skill_version": __version__,
            "created_at": utc_now(),
            "slug": slug,
            "title": blueprint.brief.title,
            "mode": "render-only",
            "brief": blueprint.brief.to_dict(),
            "validation": {"score": report, "issues": [issue.to_dict() for issue in issues]},
            "files": {
                "wav": result["primary_wav"],
                "raw_wav": result["raw_wav"],
                "ogg": result.get("ogg"),
                "midi": result.get("midi"),
                "stems": [str(run_dir / name) for name in result["files"] if "_stem_" in name],
            },
            "render": result,
            "loop": result["loop"],
            "master": result["master"],
            "measurements": result["measurements"],
            "usage": {"cost_usd": 0.0, "calls": 0},
            "warnings": [f"{len(warnings)} avisos de schema", f"{len(fixes)} correções determinísticas"],
            "status": "rendered",
            "seconds": 0,
        },
    )
    return {"blueprint": blueprint, "render": result, "validation": report, "fixes": fixes, "warnings": warnings}


def master_command(wav_path: str | Path, options: RunOptions, *, make_ogg: bool = True, lufs: float = -16.0) -> dict[str, Any]:
    path = Path(wav_path)
    audio, sr, info = read_wav(path)
    smpl = info.get("smpl") or {}
    loop_start = smpl.get("loop_start")
    loop_end = smpl.get("loop_end")
    run_dir = path.parent
    normalized = run_dir / f"{path.stem}_normalized.wav"
    master = audio_utils.loudnorm_two_pass(
        path, normalized, target_lufs=lufs, true_peak=-1.5, sr=sr
    )
    master_wav = run_dir / f"{path.stem}_master.wav"
    if normalized.exists():
        audio_norm, sr_norm, _ = read_wav(normalized)
        write_wav(master_wav, audio_norm, sr_norm, loop_start, loop_end, cue_markers=True)
    else:
        write_wav(master_wav, audio, sr, loop_start, loop_end, cue_markers=True)
    result: dict[str, Any] = {"master_wav": str(master_wav), "loudnorm": master, "loop": {
        "start_samples": loop_start, "end_samples": loop_end,
    }}
    if make_ogg:
        ogg = run_dir / f"{path.stem}.ogg"
        result["ogg"] = audio_utils.export_ogg(
            master_wav,
            ogg,
            loop_start=loop_start,
            loop_length=(loop_end - loop_start + 1)
            if (loop_start is not None and loop_end is not None)
            else None,
            sr=sr,
            target_lufs=lufs,
        )
        result["ogg"]["path"] = str(ogg)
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
    audio, sr, info = read_wav(path)
    frames = len(audio)
    detection: dict[str, Any] | None = None
    if detect:
        detection = audio_utils.detect_loop(
            path, min_seconds=min_seconds, max_seconds=max_seconds, max_candidates=8
        )
        best = detection.get("best") or {}
        start = int(best.get("start", 0))
        length = int(best.get("end", frames - 1)) - start
    if start is None:
        start = 0
    if length is None:
        length = frames - start
    # Contrato: loop_start/loop_end são índices INCLUSIVOS de amostra e
    # loop_length é a contagem de amostras (end - start + 1). Valida os limites
    # para nunca gravar metadados incoerentes na engine.
    if start < 0 or length <= 0:
        raise ValueError(
            f"loop inválido: start={start} length={length} (exige 0 <= start, length > 0; arquivo tem {frames} amostras)"
        )
    if start >= frames or start + length > frames:
        raise ValueError(
            f"loop fora dos limites: start={start} length={length} (o arquivo tem {frames} amostras)"
        )
    end = start + length - 1
    result: dict[str, Any] = {
        "path": str(path),
        "sample_rate": sr,
        "loop_start": start,
        "loop_end": end,
        "loop_length": end - start,
        "loop_start_seconds": round(start / sr, 6),
        "loop_length_seconds": round((end - start) / sr, 6),
        "detection": detection,
        "applied": [],
    }
    if apply_mode in ("both", "wav"):
        write_wav(path, audio, sr, start, end, cue_markers=True)
        result["applied"].append("wav")
    if apply_mode in ("both", "ogg"):
        if not audio_utils.has_ffmpeg():
            result.setdefault("warnings", []).append(audio_utils.FFMPEG_ERROR_HINT)
        else:
            ogg_path = path.with_suffix(".ogg")
            ogg = audio_utils.export_ogg(
                path,
                ogg_path,
                loop_start=start,
                loop_length=length,
                sr=sr,
                target_lufs=-16.0,
            )
            result["ogg"] = ogg
            result["applied"].append("ogg")
    return result


def export_command(run_dir: str | Path, engine: str, out_dir: str | Path | None = None) -> dict[str, Any]:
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

    def entry_cost(item: dict[str, Any]) -> float:
        usage = item.get("usage") or {}
        try:
            return float(usage.get("cost_usd") or item.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    total = sum(entry_cost(item) for item in entries)
    return {
        "entries": len(entries),
        "total_usd": round(total, 6),
        "recent": entries[-10:],
        "ledger": str(ledger),
    }


def append_usage(run_manifest: dict[str, Any]) -> None:
    """Acrescenta a linha de custo do run ao ledger global."""
    from . import ensure_state_dir

    try:
        ledger = ensure_state_dir() / "usage.jsonl"
        entry = {
            "timestamp": utc_now(),
            "slug": run_manifest.get("slug"),
            "mode": run_manifest.get("mode"),
            "usage": run_manifest.get("usage"),
            "status": run_manifest.get("status"),
        }
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
