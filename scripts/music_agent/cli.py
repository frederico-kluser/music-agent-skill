"""Interface de linha de comandos da music-agent-skill.

``python scripts/music.py <comando> [flags]``

Contrato de erros (igual ao resto do ecossistema):
``Erro: <o quê> — Solução: <o que fazer>`` em stderr, com exit code != 0.
Exit codes: 0 ok · 2 uso/arquivo · 3 dependência · 4 auth/config · 5 rede · 6 dados/validação · 130 interrompido.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import (
    REFERENCES_DIR,
    SKILL_ROOT,
    __version__,
    catalog,
    config_dir,
    ensure_state_dir,
    pipeline,
    prompts,
    selftest,
    state_dir,
)
from . import audio as audio_utils
from .openrouter import (
    DryRunError,
    KeyResolution,
    OpenRouterClient,
    OpenRouterError,
    resolve_api_key,
)
from .qa import (
    repair_plan,
    sanitize_composition,
    score_issues,
    validate_composition,
)
from .schemas import STYLE_PROFILE, SchemaError, normalize_style, validate_blueprint, validate_brief

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DEPENDENCY = 3
EXIT_AUTH = 4
EXIT_NETWORK = 5
EXIT_DATA = 6
EXIT_INTERRUPTED = 130


# ---------------------------------------------------------------------------
# Formatação
# ---------------------------------------------------------------------------


def _fmt_money(value: float | None) -> str:
    if value is None:
        return "-"
    return f"US$ {value:.4f}"


def _fmt_price(in_price: float, out_price: float) -> str:
    return f"{in_price:g}/{out_price:g}"


def table(headers: list[str], rows: list[list[Any]], *, max_width: int = 48) -> str:
    """Tabela de texto simples, determinística e sem dependências."""
    string_rows = [[str(cell) for cell in row] for row in rows]
    widths = [len(header) for header in headers]
    for row in string_rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], min(len(cell), max_width))
    lines = []
    header_line = "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers))
    lines.append(header_line)
    lines.append("  ".join("-" * width for width in widths))
    for row in string_rows:
        cells = []
        for index, cell in enumerate(row):
            if index >= len(widths):
                break
            if len(cell) > widths[index]:
                cell = cell[: max(0, widths[index] - 1)] + "…"
            cells.append(cell.ljust(widths[index]))
        lines.append("  ".join(cells))
    return "\n".join(lines)


def emit_json(data: Any) -> int:
    if isinstance(data, dict):
        data = {"ok": True, **data}
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def emit_json_error(
    kind: str,
    message: str,
    *,
    hint: str = "",
    details: Any = None,
    exit_code: int = EXIT_DATA,
) -> int:
    """Erro em JSON no stdout (contrato para agentes) + exit code mapeado."""
    payload: dict[str, Any] = {
        "ok": False,
        "error": {"kind": kind, "message": message, "hint": hint},
    }
    if details:
        payload["error"]["details"] = details
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return exit_code


def _use_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _log(args: argparse.Namespace, message: str) -> None:
    if getattr(args, "verbose", False):
        print(message, file=sys.stderr)


# ---------------------------------------------------------------------------
# Ledger de custos
# ---------------------------------------------------------------------------


def _record_usage(kind: str, client: OpenRouterClient | None, extra: dict[str, Any] | None = None) -> None:
    if client is None or client.usage.calls == 0:
        return
    try:
        ledger = ensure_state_dir() / "usage.jsonl"
        entry = {
            "timestamp": pipeline.utc_now(),
            "kind": kind,
            "usage": client.usage.to_dict(),
            **(extra or {}),
        }
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Opções comuns
# ---------------------------------------------------------------------------


def _make_options(args: argparse.Namespace, **overrides: Any) -> pipeline.RunOptions:
    options = pipeline.RunOptions(
        offline=bool(getattr(args, "offline", False)),
        sr=int(getattr(args, "sr", 44100) or 44100),
        stems=bool(getattr(args, "stems", False)),
        engine=getattr(args, "engine", None),
        out_dir=Path(getattr(args, "out")) if getattr(args, "out", None) else None,
        max_revisions=int(getattr(args, "max_revisions", 2) or 2),
        budget_usd=getattr(args, "budget_usd", None),
        seed=getattr(args, "seed", None),
        style=getattr(args, "style", None),
        bpm=getattr(args, "bpm", None),
        verbose=bool(getattr(args, "verbose", False)),
        no_critic=bool(getattr(args, "no_critic", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        fallback_offline=not bool(getattr(args, "no_fallback", False)),
        timeout=float(getattr(args, "timeout", 300.0) or 300.0),
    )
    for key, value in overrides.items():
        setattr(options, key, value)
    return options


def _key_public() -> dict[str, Any]:
    resolution = resolve_api_key(validate=False)
    if resolution.info is None:
        return {"found": False, "tried": resolution.tried, "problem": resolution.problem}
    return {"found": True, "key": resolution.info.to_public(), "tried": resolution.tried}


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def command_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, required: bool = False, hint: str = "") -> None:
        checks.append(
            {"name": name, "ok": bool(ok), "required": required, "detail": detail, "hint": hint}
        )

    python_version = f"{platform.python_version()} ({platform.system()})"
    add("python", sys.version_info >= (3, 10), python_version, True, "instale Python 3.10+")
    try:
        import numpy

        add("numpy", True, numpy.__version__, True, "pip install numpy")
    except Exception as exc:  # noqa: BLE001
        add("numpy", False, f"ausente: {exc}", True, "pip install numpy")

    tools = audio_utils.tool_report()
    add(
        "ffmpeg",
        tools["ffmpeg"]["available"],
        tools["ffmpeg"]["version"] or "ausente",
        False,
        "opcional: loudnorm/OGG; instale FFmpeg",
    )
    add(
        "fluidsynth",
        tools["fluidsynth"]["available"],
        tools["fluidsynth"]["version"] or "ausente",
        False,
        "opcional: a skill usa o motor DSP interno sem ele",
    )

    resolution: KeyResolution
    if getattr(args, "offline", False):
        resolution = resolve_api_key(validate=False)
        add(
            "openrouter-key",
            resolution.ok,
            resolution.info.to_public()["masked"] + f" ({resolution.info.source})" if resolution.ok else resolution.problem,
            False,
            "sem chave a skill roda 100% offline",
        )
    else:
        resolution = resolve_api_key(validate=True)
        add(
            "openrouter-key",
            resolution.ok,
            (
                f"{resolution.info.masked} ({resolution.info.source}) — validada"
                if resolution.ok
                else resolution.problem
            ),
            False,
            "crie a chave em https://openrouter.ai/keys ou salve em ~/.config/openrouter.env",
        )

    cache = catalog.load_catalog_cache()
    if cache:
        age_hours = (time.time() - float(cache.get("fetched_at", 0))) / 3600
        add(
            "catalog-cache",
            True,
            f"{len(cache.get('models', []))} modelos, cache de {age_hours:.1f} h",
            False,
            "use models --refresh para atualizar",
        )
    else:
        add("catalog-cache", False, "sem cache de catálogo", False, "rode models --refresh")

    try:
        state = ensure_state_dir()
        probe = state / ".doctor-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        add("state-dir", True, str(state), False, "defina MUSIC_AGENT_STATE_DIR")
    except OSError as exc:
        add("state-dir", False, f"não gravável: {exc}", True, "verifique permissões")

    library = prompts.load_prompt_library()
    add("assets", len(library) > 0, f"{len(library)} prompts em assets/prompts", False, "assets incompletos")
    soundfont = audio_utils.find_soundfont()
    add(
        "soundfont",
        bool(soundfont),
        str(soundfont) if soundfont else "nenhum .sf2 encontrado (opcional)",
        False,
        "coloque um SoundFont licenciado em assets/soundfonts/",
    )
    add("references", REFERENCES_DIR.exists(), str(REFERENCES_DIR), False, "docs em references/")
    add("skill-root", SKILL_ROOT.exists(), str(SKILL_ROOT), True, "repositório incompleto")

    required_ok = all(check["ok"] for check in checks if check["required"])
    recommended_ok = all(check["ok"] for check in checks if not check["required"])
    report = {
        "ok": required_ok,
        "recommended_ok": recommended_ok,
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "state_dir": str(state_dir()),
        "config_dir": str(config_dir()),
        "checks": checks,
        "key": _key_public(),
    }
    if _use_json(args):
        return emit_json(report)
    print(f"music-agent-skill {report['version']} — diagnóstico\n")
    print(
        table(
            ["CHECK", "STATUS", "DETALHE"],
            [
                [check["name"], "PASS" if check["ok"] else ("FAIL" if check["required"] else "WARN"), check["detail"]]
                for check in checks
            ],
        )
    )
    if not recommended_ok:
        print("\nAvisos:")
        for check in checks:
            if not check["ok"] and not check["required"]:
                print(f"  - {check['name']}: {check['detail']} -> {check['hint']}")
    print(f"\nResultado: {'OK' if required_ok else 'FALHOU'} (essenciais) / {'OK' if recommended_ok else 'com avisos'}")
    return EXIT_OK if required_ok else EXIT_DEPENDENCY


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


def command_models(args: argparse.Namespace) -> int:
    offline = bool(getattr(args, "offline", False))
    client: OpenRouterClient | None = None
    if not offline:
        try:
            client = OpenRouterClient(timeout=60)
        except OpenRouterError as exc:
            print(f"Aviso: {exc} — usando catálogo estático/offline", file=sys.stderr)
            offline = True
    try:
        table_rows = catalog.role_table(
            client, role=args.role, offline=offline, refresh=bool(getattr(args, "refresh", False))
        )
    finally:
        if client is not None:
            _record_usage("models", client)
    if _use_json(args):
        return emit_json({"offline": offline, "roles": table_rows})
    rows = []
    for entry in table_rows:
        chosen = entry["chosen_info"] or {}
        capabilities = []
        requirements = entry.get("requirements") or {}
        for capability in requirements:
            capabilities.append(capability if requirements[capability] else f"!{capability}")
        rows.append(
            [
                entry["role"],
                entry["chosen"] or "-",
                _fmt_price(chosen.get("pricing_in_1m", 0), chosen.get("pricing_out_1m", 0)),
                str(chosen.get("context_length") or "-"),
                ",".join(capabilities) or "-",
                entry["source"],
                ", ".join(entry["fallbacks"][:2]) or "-",
            ]
        )
    print(table(["PAPEL", "MODELO", "$in/$out (1M)", "CTX", "REQ", "FONTE", "FALLBACKS"], rows))
    print(f"\nFonte: {'catálogo estático/offline' if offline else 'catálogo live do OpenRouter'}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# style-guide / prompt-library
# ---------------------------------------------------------------------------


def command_style_guide(args: argparse.Namespace) -> int:
    from .schemas import STYLE_PROFILE

    if args.style:
        style = normalize_style(args.style)
        data = {"style": style, "profile": STYLE_PROFILE[style], "guide": prompts.style_guide_text(style)}
    else:
        data = {
            "styles": [
                {"style": style, **profile} for style, profile in STYLE_PROFILE.items()
            ],
            "guide": prompts.style_guide_text(),
            "archetypes": prompts.inferred_scene_table(),
        }
    if _use_json(args):
        return emit_json(data)
    print(data["guide"])
    if not args.style:
        print("\nArquétipos de cena -> modo/BPM/textura:")
        print(
            table(
                ["CENA", "MODO", "BPM", "TEXTURA"],
                [[item["scene"], item["mode"], item["bpm"], item["texture"]] for item in data["archetypes"]],
            )
        )
    return EXIT_OK


def command_prompt_library(args: argparse.Namespace) -> int:
    library = prompts.load_prompt_library(args.style)
    if _use_json(args):
        return emit_json({"count": len(library), "prompts": library})
    for item in library:
        print(f"[{item.get('id')}] {item.get('title')} — {item.get('style')} | {item.get('mode')} | {item.get('bpm')} BPM")
        print(f"  Cena: {item.get('scene')}")
        print(f"  Simbólico: {str(item.get('symbolic_prompt', ''))[:300]}")
        print(f"  Neural: {str(item.get('neural_prompt', ''))[:300]}")
        print()
    print(f"{len(library)} prompts. Use --json para a biblioteca completa.")
    return EXIT_OK


# ---------------------------------------------------------------------------
# plan / compose / validate
# ---------------------------------------------------------------------------


def command_plan(args: argparse.Namespace) -> int:
    options = _make_options(args, model_director=args.model)
    client = None
    if not options.offline:
        client = OpenRouterClient(budget_usd=options.budget_usd, verbose=options.verbose)
    try:
        result = pipeline.plan(args.description, options, client)
    finally:
        if client is not None:
            _record_usage("plan", client)
    brief = result["brief"]
    if args.out:
        pipeline.save_json(args.out, brief.to_dict())
    payload = {
        "brief": brief.to_dict(),
        "meta": result["meta"],
        "warnings": result["warnings"],
        "saved_to": str(args.out) if args.out else None,
    }
    if _use_json(args):
        return emit_json(payload)
    print(f"Brief: {brief.title} | {brief.style} | {brief.bpm} BPM | {brief.mode} (root pc {brief.root_midi_pc})")
    print(
        f"Estrutura: intro {brief.intro_bars} compassos + loop {brief.loop_bars} compassos "
        f"({brief.beats_per_bar}/4) | {brief.loop_type}"
    )
    print(f"Cifras: {'-'.join(brief.chord_progression)} | Leitmotiv: {brief.leitmotif_intervals}")
    print(f"Camadas: {', '.join(brief.adaptive_layers) or 'single'}")
    print(f"Notas: {brief.arrangement_notes}")
    if args.out:
        print(f"Salvo em: {args.out}")
    for warning in result["warnings"]:
        print(f"Aviso: {warning}", file=sys.stderr)
    return EXIT_OK


def command_compose(args: argparse.Namespace) -> int:
    data = pipeline.load_json(args.brief)
    brief, _warnings = validate_brief(data)
    options = _make_options(args, model_composer=args.model)
    client = None
    if not options.offline:
        client = OpenRouterClient(budget_usd=options.budget_usd, verbose=options.verbose)
    feedback = pipeline.load_json(args.feedback) if args.feedback else None
    try:
        result = pipeline.compose(brief, options, client, feedback=feedback)
    finally:
        if client is not None:
            _record_usage("compose", client)
    blueprint = result["blueprint"]
    if args.out:
        pipeline.save_json(args.out, blueprint.to_dict())
    payload = {
        "blueprint": blueprint.to_dict(),
        "validation": result.get("score"),
        "issues": result.get("issues"),
        "warnings": result["warnings"],
        "saved_to": str(args.out) if args.out else None,
    }
    if _use_json(args):
        return emit_json(payload)
    print(f"Blueprint: {len(blueprint.tracks)} pistas, {blueprint.notes_by_beat()} notas")
    stats = result.get("score") or {}
    print(f"Validação: nota {stats.get('score')} ({stats.get('grade')}) — {stats.get('errors')} erros, {stats.get('warnings')} avisos")
    for issue in (result.get("issues") or [])[:10]:
        print(f"  [{issue['severity']}] {issue['path']}: {issue['message']}")
    if args.out:
        print(f"Salvo em: {args.out}")
    return EXIT_OK


def command_validate(args: argparse.Namespace) -> int:
    data = pipeline.load_json(args.blueprint)
    blueprint, warnings = validate_blueprint(data)
    fixes: list[dict[str, str]] = []
    if args.fix:
        blueprint, fixes = sanitize_composition(blueprint)
    issues = validate_composition(blueprint)
    report = score_issues(issues)
    if args.out:
        pipeline.save_json(args.out, blueprint.to_dict())
    payload = {
        "ok": report["ok"],
        "score": report,
        "issues": [issue.to_dict() for issue in issues],
        "fixes": fixes,
        "schema_warnings": warnings,
        "saved_to": str(args.out) if args.out else None,
    }
    if _use_json(args):
        return emit_json(payload)
    print(f"Validação: nota {report['score']} ({report['grade']}) | erros {report['errors']} | avisos {report['warnings']}")
    if warnings:
        print("\nAvisos de schema (valores normalizados automaticamente):")
        for warning in warnings[:20]:
            print(f"  - {warning.get('path')}: {warning.get('message')}")
    for issue in issues:
        marker = "ERRO" if issue.severity == "error" else ("WARN" if issue.severity == "warn" else "INFO")
        print(f"  [{marker}] {issue.code} ({issue.path}): {issue.message}")
    if fixes:
        print(f"\n{len(fixes)} correções determinísticas:")
        for fix in fixes[:20]:
            print(f"  - {fix['path']}: {fix['message']}")
    suggestions = repair_plan(issues)
    if suggestions and not report["ok"]:
        print("\nSugestões para o compositor:")
        for suggestion in suggestions:
            print(f"  - {suggestion}")
    if args.out:
        print(f"Blueprint {'corrigido' if args.fix else 'normalizado'} salvo em: {args.out}")
    return EXIT_OK if report["ok"] else EXIT_DATA


# ---------------------------------------------------------------------------
# render / critique / neural
# ---------------------------------------------------------------------------


def command_render(args: argparse.Namespace) -> int:
    options = _make_options(args)
    result = pipeline.render_command(args.blueprint, options)
    render = result["render"]
    exported: dict[str, Any] | None = None
    if args.engine:
        # O export tem de acontecer ANTES do --json para não ser silenciosamente ignorado.
        exported = pipeline.export_command(render["run_dir"], args.engine)
    payload = {
        "files": render["files"],
        "primary_wav": render["primary_wav"],
        "ogg": render.get("ogg"),
        "midi": render.get("midi"),
        "loop": render["loop"],
        "master": render.get("master"),
        "measurements": render.get("measurements"),
        "validation": result["validation"],
        "warnings": result["warnings"],
        "fixes": result["fixes"],
        "export": exported,
    }
    if _use_json(args):
        return emit_json(payload)
    print(f"Renderizado: {render['primary_wav']}")
    if render.get("ogg"):
        print(f"OGG: {render['ogg']}")
    print(f"MIDI: {render['midi']}")
    loop = render["loop"]
    if loop.get("loop_type") == "loop":
        print(
            f"Loop: start={loop['start_samples']} amostras ({loop['start_seconds']} s) | "
            f"length={loop['length_samples']} ({loop['length_seconds']} s) | wrap={loop['wrap_around']}"
        )
        if loop.get("ogg_tags"):
            print(f"Tags OGG: {loop['ogg_tags']}")
    print(f"Medições: {render['measurements']}")
    if exported:
        print(f"Export: {exported}")
    return EXIT_OK


def command_critique(args: argparse.Namespace) -> int:
    wav = Path(args.wav)
    if not wav.exists():
        raise FileNotFoundError(f"WAV não encontrado: {wav}")
    if args.brief:
        data = pipeline.load_json(args.brief)
        brief, _ = validate_brief(data)
    else:
        brief = prompts.offline_brief("crítica de áudio", "nes_8bit")
        brief.title = wav.stem
    options = _make_options(args, model_critic=args.model)
    client = None
    if not options.offline:
        client = OpenRouterClient(budget_usd=options.budget_usd, verbose=options.verbose)
    try:
        result = pipeline.critique(wav, brief, options, client)
    finally:
        if client is not None:
            _record_usage("critique", client)
    critique = result["critique"]
    if args.out:
        pipeline.save_json(args.out, critique.to_dict())
    if _use_json(args):
        return emit_json({"critique": critique.to_dict(), "meta": result["meta"], "warnings": result["warnings"]})
    print(f"Crítica ({critique.source or result['meta'].get('source')}): {critique.score_1_to_10}/10 — "
          f"{'APROVADO' if critique.approved else 'REVISAR'}")
    print(f"Melodia: {critique.melody_feedback}")
    print(f"Harmonia/chip: {critique.harmony_and_chip_feedback}")
    print(f"Ritmo/loop: {critique.rhythm_and_loop_feedback}")
    for fix in critique.actionable_fixes:
        print(f"  - {fix}")
    return EXIT_OK


def command_neural(args: argparse.Namespace) -> int:
    alias = (args.model or "lyria-pro").strip().lower()
    if alias in ("lyria-pro", "pro", "neural"):
        role = "neural"
    elif alias in ("lyria-clip", "clip", "neural_clip"):
        role = "neural_clip"
    elif "/" in alias:
        role = "neural"
    else:
        raise ValueError(f"modelo neural desconhecido: {args.model} (use lyria-pro, lyria-clip ou um slug)")
    if alias.startswith("lyria-") or "/" not in alias:
        resolution = catalog.resolve_role(role, offline=True)
        model = resolution["chosen"] or catalog.ROLE_MODELS[role][0]
    else:
        model = alias
    out_stem = Path(args.out) if args.out else (Path("output") / f"neural-{int(time.time())}")
    options = _make_options(args)
    if options.offline:
        raise ValueError("geração neural exige rede (remova --offline)")
    client = OpenRouterClient(budget_usd=options.budget_usd, verbose=options.verbose, dry_run=True if args.dry_run else False)
    try:
        result = client.generate_music(
            args.prompt,
            model,
            out_stem,
            image_path=args.image,
            audio_format=args.format,
            max_retries=args.max_retries,
            timeout=float(getattr(args, "timeout", 300.0)),
        )
    finally:
        _record_usage("neural", client, {"model": model})
    generated = Path(result["path"])
    result["generated"] = str(generated)
    # O Lyria devolve MP3 na prática; deteção de loop/tags smpl exigem WAV PCM.
    analysis_wav = generated
    if generated.suffix.lower() != ".wav":
        try:
            analysis_wav = audio_utils.convert_to_wav(generated, generated.with_suffix(".wav"))
            result["wav"] = str(analysis_wav)
        except RuntimeError as exc:
            result.setdefault("warnings", []).append(str(exc))
            analysis_wav = generated
    if analysis_wav.suffix.lower() == ".wav":
        loop_info = audio_utils.detect_loop(
            analysis_wav, min_seconds=args.min_sec, max_seconds=args.max_sec, max_candidates=4
        )
        result["loop"] = {"sample_rate": loop_info.get("sample_rate"), "candidates": loop_info.get("candidates", [])}
        best = loop_info.get("best") or {}
        if best:
            result["loop"]["suggested"] = best
            if args.apply_loop:
                applied = pipeline.loop_command(
                    analysis_wav,
                    start=int(best["start"]),
                    length=int(best["end"] - best["start"]),
                    apply_mode="wav",
                )
                result["loop"]["applied"] = applied
    if _use_json(args):
        return emit_json(result)
    print(f"Gerado: {result['path']} ({result['format']}, {result['bytes']} bytes)")
    print(f"Modelo: {result['model']} | custo: US$ {result['cost_usd']:.4f} | latência: {result['latency_seconds']} s")
    if result.get("transcript"):
        print(f"Transcrição: {result['transcript']}")
    loop = result.get("loop") or {}
    best = loop.get("suggested") or {}
    if best:
        print(
            f"Loop sugerido: start={best.get('start')} end={best.get('end')} "
            f"({best.get('length_seconds')} s, score {best.get('score')})"
        )
        if loop.get("applied"):
            print(f"Loop aplicado no WAV: {loop['applied']['loop_start']}..{loop['applied']['loop_end']}")
    for warning in result.get("warnings") or []:
        print(f"Aviso: {warning}", file=sys.stderr)
    return EXIT_OK


# ---------------------------------------------------------------------------
# loop / master / export
# ---------------------------------------------------------------------------


def command_loop(args: argparse.Namespace) -> int:
    source = Path(args.wav)
    if not source.exists():
        raise FileNotFoundError(f"WAV não encontrado: {source}")
    target = source
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    result = pipeline.loop_command(
        target,
        start=args.start,
        length=args.length,
        detect=args.detect,
        min_seconds=args.min_sec,
        max_seconds=args.max_sec,
        apply_mode=args.apply,
    )
    if _use_json(args):
        return emit_json(result)
    if result.get("detection"):
        print(table(
            ["START", "END", "LEN(s)", "SCORE", "SEAM"],
            [
                [candidate.get("start"), candidate.get("end"), candidate.get("length_seconds"),
                 candidate.get("score"), candidate.get("seam")]
                for candidate in result["detection"].get("candidates", [])
            ],
        ))
    print(
        f"Loop: start={result['loop_start']} end={result['loop_end']} "
        f"({result['loop_start_seconds']} s / {result['loop_length_seconds']} s)"
    )
    if result.get("applied"):
        print(f"Aplicado em: {', '.join(result['applied'])}")
    if result.get("warnings"):
        for warning in result["warnings"]:
            print(f"Aviso: {warning}", file=sys.stderr)
    return EXIT_OK


def command_master(args: argparse.Namespace) -> int:
    result = pipeline.master_command(
        args.wav,
        _make_options(args),
        make_ogg=not args.no_ogg,
        lufs=args.lufs,
    )
    if _use_json(args):
        return emit_json(result)
    print(f"Master WAV: {result['master_wav']}")
    loudnorm = result.get("loudnorm") or {}
    if loudnorm.get("available"):
        print(f"Loudness medido: {loudnorm.get('measured', {}).get('input_i')} LUFS -> alvo {args.lufs}")
    else:
        print(f"Aviso: {loudnorm.get('reason')}")
    if result.get("ogg"):
        ogg = result["ogg"]
        print(f"OGG: {ogg.get('output') or result.get('ogg')}")
        if ogg.get("comments"):
            print(f"Tags: {ogg['comments']}")
    return EXIT_OK


def command_export(args: argparse.Namespace) -> int:
    result = pipeline.export_command(args.dir, args.engine, out_dir=args.out)
    if _use_json(args):
        return emit_json(result)
    if result.get("engine") == "all":
        for item in result.get("exported", []):
            print(f"[{item['engine']}] {item['directory']}")
    else:
        print(f"[{result['engine']}] {result['directory']}")
        print(f"Arquivos: {', '.join(Path(path).name for path in result['files'])}")
        loop = result.get("loop") or {}
        if loop.get("has_loop"):
            print(f"Loop: {loop.get('loop_start_samples')}..{loop.get('loop_end_samples')} amostras")
    return EXIT_OK


# ---------------------------------------------------------------------------
# theme / selftest / cost
# ---------------------------------------------------------------------------


def command_theme(args: argparse.Namespace) -> int:
    options = _make_options(
        args,
        model_director=args.model_director,
        model_composer=args.model_composer,
        model_critic=args.model_critic,
        max_revisions=int(args.max_revisions),
        stems=bool(args.stems),
        engine=args.engine,
        out_dir=Path(args.out) if args.out else None,
    )
    manifest = pipeline.theme(args.description, options)
    if _use_json(args):
        return emit_json(manifest)
    if manifest.get("dry_run"):
        print("DRY-RUN — nenhuma chamada de API foi feita.")
        print(f"Modelos: {json.dumps(manifest.get('models'), ensure_ascii=False)}")
        print(f"Chamadas previstas: {manifest.get('planned_calls')}")
        print(f"Custo estimado: {_fmt_money(manifest.get('estimated_cost_usd'))}")
        print(f"Saída: {manifest.get('output_dir')}")
        return EXIT_OK
    print(f"\n== {manifest.get('title')} ==")
    print(f"Modo: {manifest.get('mode')} | tempo: {manifest.get('seconds')} s | status: {manifest.get('status')}")
    files = manifest.get("files") or {}
    print(f"WAV: {files.get('wav')}")
    if files.get("ogg"):
        print(f"OGG: {files.get('ogg')}")
    if files.get("midi"):
        print(f"MIDI: {files.get('midi')}")
    loop = manifest.get("loop") or {}
    if loop.get("loop_type") == "loop":
        print(
            f"Loop: {loop.get('start_samples')} amostras ({loop.get('start_seconds')} s) | "
            f"comprimento {loop.get('length_samples')} ({loop.get('length_seconds')} s) | "
            f"wrap={loop.get('wrap_around')}"
        )
        if loop.get("ogg_tags"):
            print(f"Tags OGG: {loop['ogg_tags']}")
    score = (manifest.get("validation") or {}).get("score") or {}
    print(f"Validação: nota {score.get('score')} ({score.get('grade')})")
    critique = manifest.get("critique") or {}
    if critique:
        print(f"Crítica: {critique.get('score_1_to_10')}/10 — {'aprovado' if critique.get('approved') else 'revisar'}")
        for fix in (critique.get("actionable_fixes") or [])[:5]:
            print(f"  - {fix}")
    print(f"Custo OpenRouter: {_fmt_money((manifest.get('usage') or {}).get('cost_usd'))}")
    if manifest.get("export"):
        export = manifest["export"]
        if export.get("engine") == "all":
            for item in export.get("exported", []):
                print(f"Export [{item['engine']}]: {item['directory']}")
        else:
            print(f"Export [{export.get('engine')}]: {export.get('directory')}")
    for warning in manifest.get("warnings") or []:
        print(f"Aviso: {warning}", file=sys.stderr)
    print(f"\nManifesto: {Path(files.get('wav') or '').parent / 'run.json'}")
    return EXIT_OK


def command_selftest(args: argparse.Namespace) -> int:
    result = selftest.run_selftest(
        live=bool(args.live or args.live_neural),
        live_neural=bool(args.live_neural),
        verbose=bool(getattr(args, "verbose", False)),
    )
    if _use_json(args):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return EXIT_OK if result["ok"] else EXIT_DATA
    for check in result["checks"]:
        status = "PASS" if check["ok"] else "FAIL"
        print(f"[{status}] {check['name']} ({check['seconds']}s): {check['detail']}")
    print(f"\n{result['passed']} pass, {result['failed']} fail em {result['seconds']}s")
    return EXIT_OK if result["ok"] else EXIT_DATA


def command_cost(args: argparse.Namespace) -> int:
    summary = pipeline.cost_summary()
    if _use_json(args):
        return emit_json(summary)
    print(f"Total gasto (ledger): {_fmt_money(summary['total_usd'])} em {summary['entries']} execuções")
    for entry in summary["recent"]:
        usage = entry.get("usage") or {}
        print(
            f"  {entry.get('timestamp')} {entry.get('kind') or entry.get('slug')}: "
            f"{_fmt_money(float(usage.get('cost_usd') or 0))}"
        )
    print(f"Ledger: {summary['ledger']}")
    return EXIT_OK


def command_version(args: argparse.Namespace) -> int:
    data = {"version": __version__, "skill_root": str(SKILL_ROOT), "python": platform.python_version()}
    if _use_json(args):
        return emit_json(data)
    print(f"music-agent-skill {__version__} ({SKILL_ROOT})")
    return EXIT_OK


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _global_parser() -> argparse.ArgumentParser:
    # ``SUPPRESS`` é essencial: as flags globais aparecem no parser principal e
    # em cada subparser (parents). Sem SUPPRESS, o default do subparser
    # sobrescreveria o valor passado ANTES do subcomando (ex.: --offline theme).
    parser = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", help="saída em JSON (para agentes)", default=argparse.SUPPRESS)
    parser.add_argument("--offline", action="store_true", help="não usa rede/API (determinístico)", default=argparse.SUPPRESS)
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="propaga erros de API (rede/429/orçamento/schema) em vez de cair no modo offline",
        default=argparse.SUPPRESS,
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="logs detalhados em stderr", default=argparse.SUPPRESS)
    parser.add_argument("--state-dir", default=argparse.SUPPRESS, help="diretório de estado/cache (também MUSIC_AGENT_STATE_DIR)")
    parser.add_argument("--seed", type=int, default=argparse.SUPPRESS, help="semente determinística para heurísticas offline")
    parser.add_argument("--budget-usd", "--max-cost", dest="budget_usd", type=float, default=argparse.SUPPRESS,
                        help="teto de gasto em USD nesta execução")
    parser.add_argument("--sr", type=int, default=argparse.SUPPRESS, help="sample rate do render (padrão 44100)")
    parser.add_argument("--timeout", type=float, default=argparse.SUPPRESS, help="timeout por chamada de API em segundos")
    return parser


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser que respeita o contrato ``--json`` também nos erros de uso."""

    def error(self, message: str) -> None:  # type: ignore[override]
        if "--json" in sys.argv:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": {
                            "kind": "usage",
                            "message": message,
                            "hint": "use --help para ver os comandos e flags",
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(EXIT_USAGE)
        super().error(message)


def _style_type(value: str) -> str:
    """Valida ``--style`` contra os estilos/aliases conhecidos (sem fallback silencioso)."""
    normalized = normalize_style(value, default="")
    if not normalized:
        allowed = ", ".join(sorted(STYLE_PROFILE))
        raise argparse.ArgumentTypeError(f"estilo desconhecido {value!r} (use: {allowed})")
    return normalized


def build_parser() -> argparse.ArgumentParser:
    global_parser = _global_parser()
    parser = _JsonArgumentParser(
        prog="music.py",
        description="music-agent-skill — composição e geração de músicas de games via OpenRouter + DSP local",
        parents=[global_parser],
    )
    parser.add_argument("--version", action="version", version=f"music-agent-skill {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMANDO")

    def add(name: str, help_text: str, function: Callable[[argparse.Namespace], int]) -> argparse.ArgumentParser:
        sub = subparsers.add_parser(name, help=help_text, description=help_text, parents=[global_parser])
        sub.set_defaults(func=function)
        return sub

    add("doctor", "diagnóstico de ambiente, chave, catálogo e ferramentas", command_doctor)
    models = add("models", "modelos recomendados por papel (director/composer/critic/neural)", command_models)
    models.add_argument("--role", default=None, help="filtrar papel")
    models.add_argument("--refresh", action="store_true", help="ignorar cache do catálogo")

    style_guide = add("style-guide", "regras de hardware/arranjo por console", command_style_guide)
    style_guide.add_argument(
        "--style", type=_style_type, default=None,
        help="nes_8bit|gb_8bit|genesis_16bit|snes_16bit|orchestral_theme",
    )

    library = add("prompt-library", "prompts prontos de temas de jogo", command_prompt_library)
    library.add_argument("--style", type=_style_type, default=None)

    plan = add("plan", "converter uma descrição de cena em MusicalBrief", command_plan)
    plan.add_argument("description", help="descrição da cena do jogo")
    plan.add_argument("--style", type=_style_type, default=None)
    plan.add_argument("--bpm", type=int, default=None)
    plan.add_argument("--model", default=None, help="override do modelo director")
    plan.add_argument("--out", default=None, help="salvar brief.json")

    compose = add("compose", "gerar CompositionBlueprint a partir de um brief", command_compose)
    compose.add_argument("--brief", required=True)
    compose.add_argument("--feedback", default=None, help="critique.json de uma versão anterior")
    compose.add_argument("--model", default=None, help="override do modelo compositor")
    compose.add_argument("--out", default=None)

    validate = add("validate", "auditar (e opcionalmente corrigir) um blueprint", command_validate)
    validate.add_argument("--blueprint", required=True)
    validate.add_argument("--fix", action="store_true", help="aplicar correções determinísticas")
    validate.add_argument("--out", default=None)

    render = add("render", "renderizar blueprint em WAV/OGG/MIDI (+stems)", command_render)
    render.add_argument("--blueprint", required=True)
    render.add_argument("--out", default=None, help="diretório de saída")
    render.add_argument("--stems", action="store_true")
    render.add_argument("--engine", default=None, help="exportar também para godot|unity|rpgmaker|unreal|all")

    critique = add("critique", "crítica do áudio renderizado (multimodal ou por medição)", command_critique)
    critique.add_argument("--wav", required=True)
    critique.add_argument("--brief", default=None)
    critique.add_argument("--model", default=None, help="override do modelo crítico")
    critique.add_argument("--out", default=None)

    neural = add("neural", "gerar música com Google Lyria 3 via OpenRouter", command_neural)
    neural.add_argument("--prompt", required=True)
    neural.add_argument("--model", default="lyria-pro", help="lyria-pro|lyria-clip|<slug>")
    neural.add_argument("--image", default=None, help="concept art (PNG/JPG) como referência")
    neural.add_argument("--out", default=None, help="stem de saída (sem extensão)")
    neural.add_argument("--format", default="mp3", choices=["mp3", "pcm16", "wav", "ogg", "flac"])
    neural.add_argument("--max-retries", type=int, default=3)
    neural.add_argument("--min-sec", type=float, default=5.0, help="mínimo para detecção de loop")
    neural.add_argument("--max-sec", type=float, default=None, help="máximo para detecção de loop")
    neural.add_argument("--apply-loop", action="store_true", help="gravar o loop detectado no WAV")
    neural.add_argument("--dry-run", action="store_true", help="mostra o pedido sem chamar a API")

    loop = add("loop", "detectar/aplicar pontos de loop em WAV/OGG", command_loop)
    loop.add_argument("--wav", required=True)
    loop.add_argument("--detect", action="store_true")
    loop.add_argument("--start", type=int, default=None, help="amostra inicial")
    loop.add_argument("--length", type=int, default=None, help="comprimento em amostras")
    loop.add_argument("--apply", default="none", choices=["none", "wav", "ogg", "both"])
    loop.add_argument("--out", default=None)
    loop.add_argument("--min-sec", type=float, default=5.0)
    loop.add_argument("--max-sec", type=float, default=None)

    master = add("master", "normalizar loudness (2 passadas) e exportar OGG", command_master)
    master.add_argument("--wav", required=True)
    master.add_argument("--no-ogg", action="store_true")
    master.add_argument("--lufs", type=float, default=-16.0)

    export = add("export", "gerar pasta de importação por engine", command_export)
    export.add_argument("--dir", required=True, help="diretório de uma execução (com run.json)")
    export.add_argument("--engine", default="all", choices=["godot", "unity", "rpgmaker", "unreal", "all"])
    export.add_argument("--out", default=None)

    theme = add("theme", "pipeline completo: descrição -> música pronta para a engine", command_theme)
    theme.add_argument("description")
    theme.add_argument("--style", type=_style_type, default=None)
    theme.add_argument("--bpm", type=int, default=None)
    theme.add_argument("--engine", default=None, choices=[None, "godot", "unity", "rpgmaker", "unreal", "all"])
    theme.add_argument("--out", default=None, help="diretório de saída")
    theme.add_argument("--max-revisions", type=int, default=2)
    theme.add_argument("--stems", action="store_true")
    theme.add_argument("--no-critic", action="store_true")
    theme.add_argument("--model-director", default=None)
    theme.add_argument("--model-composer", default=None)
    theme.add_argument("--model-critic", default=None)
    theme.add_argument("--dry-run", action="store_true")

    selftest_parser = add("selftest", "autoteste determinístico (--live toca a API)", command_selftest)
    selftest_parser.add_argument("--live", action="store_true")
    selftest_parser.add_argument("--live-neural", action="store_true", help="gera um clipe Lyria (~US$ 0,04)")

    add("cost", "histórico de custos OpenRouter", command_cost)
    add("version", "versão da skill", command_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "state_dir", None):
        os.environ["MUSIC_AGENT_STATE_DIR"] = str(args.state_dir)
    try:
        return int(args.func(args))
    except DryRunError as exc:
        if _use_json(args):
            print(json.dumps({"dry_run": True, "detail": str(exc), "request": exc.hint}, ensure_ascii=False, indent=2))
        else:
            print(f"DRY-RUN: {exc}")
            print(f"Pedido: {exc.hint}")
        return EXIT_OK
    except OpenRouterError as exc:
        if _use_json(args):
            return emit_json_error(exc.kind, str(exc), hint=exc.hint, exit_code=int(exc.exit_code))
        print(exc.user_message(), file=sys.stderr)
        return int(exc.exit_code)
    except SchemaError as exc:
        if _use_json(args):
            return emit_json_error(
                "schema",
                str(exc),
                hint="corrija o JSON/blueprint (use validate --fix) ou gere novamente.",
                details=exc.errors,
                exit_code=EXIT_DATA,
            )
        print(f"Erro: contrato inválido — {exc}", file=sys.stderr)
        if exc.errors:
            for error in exc.errors[:10]:
                print(f"  - {error.get('path')}: {error.get('message')}", file=sys.stderr)
        print("Solução: corrija o JSON/blueprint (use validate --fix) ou gere novamente.", file=sys.stderr)
        return EXIT_DATA
    except FileNotFoundError as exc:
        if _use_json(args):
            return emit_json_error(
                "not_found",
                str(exc),
                hint="verifique o caminho informado.",
                exit_code=EXIT_USAGE,
            )
        print(f"Erro: arquivo não encontrado — {exc}", file=sys.stderr)
        print("Solução: verifique o caminho informado.", file=sys.stderr)
        return EXIT_USAGE
    except ValueError as exc:
        if _use_json(args):
            return emit_json_error("usage", str(exc), hint="use --help", exit_code=EXIT_USAGE)
        print(f"Erro: {exc}", file=sys.stderr)
        print("Solução: verifique os argumentos (use --help).", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("Interrompido pelo utilizador.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        if _use_json(args):
            return emit_json_error(
                "unexpected",
                f"{type(exc).__name__}: {exc}",
                hint="rode 'doctor' e 'selftest'.",
                exit_code=EXIT_DATA,
            )
        print(f"Erro inesperado: {type(exc).__name__}: {exc}", file=sys.stderr)
        if getattr(args, "verbose", False):
            import traceback

            traceback.print_exc()
        print("Solução: rode 'doctor' e 'selftest' para diagnosticar.", file=sys.stderr)
        return EXIT_DATA


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
