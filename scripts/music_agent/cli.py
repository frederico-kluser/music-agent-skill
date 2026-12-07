"""Interface de linha de comandos da music-agent-skill.

``python scripts/music.py <comando> [flags]`` ou ``music-agent <comando>``.

Contrato: em ``--json``, stdout contém **um único documento**; progresso e logs
vão para stderr. O exit code reflete o estado real:
0 ok · 2 uso · 3 dependência/recurso · 4 auth/orçamento · 5 rede ·
6 dados/validação/reprovação · 130 interrompido.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import (
    SKILL_ROOT,
    __version__,
    catalog,
    ensure_state_dir,
    pipeline,
    prompts,
    resources,
    selftest,
    state_dir,
)
from . import audio as audio_utils
from .errors import DataError, DependencyError, MusicAgentError, UsageError
from .openrouter import (
    AuthError,
    BudgetError,
    DryRunError,
    KeyResolution,
    OpenRouterClient,
    OpenRouterError,
    PayloadError,
    resolve_api_key,
)
from .qa import (
    repair_plan,
    sanitize_composition,
    score_issues,
    validate_composition,
)
from .schemas import (
    STYLE_PROFILE,
    SchemaError,
    normalize_style,
    require_brief,
    slugify,
    validate_blueprint,
)
from .wavio import read_metadata

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DEPENDENCY = 3
EXIT_AUTH = 4
EXIT_NETWORK = 5
EXIT_DATA = 6
EXIT_INTERRUPTED = 130


# ---------------------------------------------------------------------------
# Formatação / JSON
# ---------------------------------------------------------------------------


def _fmt_money(value: float | None) -> str:
    if value is None:
        return "-"
    return f"US$ {value:.4f}"


def _fmt_price(in_price: float, out_price: float) -> str:
    return f"{in_price:g}/{out_price:g}"


def table(headers: list[str], rows: list[list[Any]], *, max_width: int = 48) -> str:
    string_rows = [[str(cell) for cell in row] for row in rows]
    widths = [len(header) for header in headers]
    for row in string_rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], min(len(cell), max_width))
    lines = ["  ".join(header.ljust(widths[index]) for index, header in enumerate(headers))]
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


def emit_json(data: dict[str, Any], *, ok: bool = True, exit_code: int = EXIT_OK) -> int:
    payload = {"ok": bool(ok), **data}
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str, allow_nan=False))
    return exit_code


def emit_json_error(
    kind: str,
    message: str,
    *,
    hint: str = "",
    details: Any = None,
    exit_code: int = EXIT_DATA,
) -> int:
    payload: dict[str, Any] = {
        "ok": False,
        "error": {"kind": kind, "message": message, "hint": hint},
        "exit_code": exit_code,
    }
    if details:
        payload["error"]["details"] = details
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str, allow_nan=False))
    return exit_code


def _use_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _log(args: argparse.Namespace, message: str) -> None:
    if getattr(args, "verbose", False):
        print(message, file=sys.stderr)


# ---------------------------------------------------------------------------
# Ledger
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
# Opções comuns e cliente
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
        backend=str(getattr(args, "backend", "dsp") or "dsp"),
        soundfont=getattr(args, "soundfont", None),
        force=bool(getattr(args, "force", False)),
        run_id=getattr(args, "run_id", None),
        allow_partial=bool(getattr(args, "allow_partial", False)),
    )
    for key, value in overrides.items():
        setattr(options, key, value)
    return options


def _client_for(args: argparse.Namespace, options: pipeline.RunOptions) -> OpenRouterClient | None:
    if options.offline:
        return None
    return OpenRouterClient(
        timeout=options.timeout,
        budget_usd=options.budget_usd,
        verbose=options.verbose,
        dry_run=options.dry_run,
    )


def _key_public() -> dict[str, Any]:
    resolution = resolve_api_key(validate=False)
    if resolution.info is None:
        return {"found": False, "tried": resolution.tried, "problem": resolution.problem}
    return {"found": True, "key": resolution.info.to_public(), "tried": resolution.tried}


def _parse_json_arg(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise UsageError(f"JSON inline inválido: {exc}") from exc


# ---------------------------------------------------------------------------
# doctor / version / style-guide / prompt-library
# ---------------------------------------------------------------------------


def command_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, required: bool = False, hint: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "required": required, "detail": detail, "hint": hint})

    add("python", sys.version_info >= (3, 10), f"{platform.python_version()} ({platform.system()})", True, "instale Python 3.10+")
    try:
        import numpy

        add("numpy", True, numpy.__version__, True, "pip install numpy")
    except Exception as exc:  # noqa: BLE001
        add("numpy", False, f"ausente: {exc}", True, "pip install numpy")
    add("version", True, __version__, True)
    try:
        root = resources.data_root()
        library = resources.prompt_library()
        add("package-data", True, f"{root} ({len(library)} prompts)", True, "reinstale o pacote")
        add("engine-templates", len(resources.list_relatives("engine-templates", "*.md")) == 4, "4 templates", False)
        add("blueprints", len(resources.blueprint_examples()) >= 1, f"{len(resources.blueprint_examples())} exemplos", False)
    except Exception as exc:  # noqa: BLE001
        add("package-data", False, str(exc), True, "reinstale o pacote")
    if (SKILL_ROOT / "SKILL.md").is_file():
        add("skill-docs", True, str(SKILL_ROOT), False)
    else:
        add("skill-docs", True, "instalação sem docs (normal no console script)", False)

    tools = audio_utils.tool_report()
    add("ffmpeg", tools["ffmpeg"]["available"], tools["ffmpeg"]["version"] or "ausente", False, "opcional: loudnorm/OGG")
    add("fluidsynth", tools["fluidsynth"]["available"], tools["fluidsynth"]["version"] or "ausente", False, "opcional: backend SoundFont")
    soundfont = audio_utils.find_soundfont()
    add("soundfont", soundfont is not None, str(soundfont) if soundfont else "ausente", False, "opcional: --soundfont")

    try:
        resolution: KeyResolution = (
            resolve_api_key(validate=False) if getattr(args, "offline", False) else resolve_api_key(validate=True)
        )
        add(
            "openrouter-key",
            resolution.ok,
            (
                f"{resolution.info.masked} ({resolution.info.source})"
                + ("" if getattr(args, "offline", False) else " — validada")
                if resolution.ok
                else resolution.problem
            ),
            False,
            "crie a chave em https://openrouter.ai/keys",
        )
    except Exception as exc:  # noqa: BLE001
        add("openrouter-key", False, str(exc)[:200], False)
    cache = catalog.load_catalog_cache()
    if cache:
        age = (time.time() - float(cache.get("fetched_at", 0))) / 3600
        add("catalog-cache", True, f"{len(cache.get('models', []))} modelos, {age:.1f} h", False)
    else:
        add("catalog-cache", False, "sem cache (models --refresh)", False)
    try:
        state = ensure_state_dir()
        probe = state / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        add("state-dir", True, str(state), True)
    except OSError as exc:
        add("state-dir", False, str(exc), True, "verifique permissões")
    global_ok = all(item["ok"] for item in checks if item["required"])
    if _use_json(args):
        return emit_json({"checks": checks, "ok": global_ok}, ok=global_ok, exit_code=EXIT_OK if global_ok else EXIT_DEPENDENCY)
    for item in checks:
        mark = "OK  " if item["ok"] else "FALHA"
        print(f"[{mark}] {item['name']}: {item['detail']}")
        if not item["ok"] and item.get("hint"):
            print(f"         → {item['hint']}")
    return EXIT_OK if global_ok else EXIT_DEPENDENCY


def command_version(args: argparse.Namespace) -> int:
    if _use_json(args):
        return emit_json({"version": __version__})
    print(__version__)
    return EXIT_OK


def command_style_guide(args: argparse.Namespace) -> int:
    profiles = {
        style: {
            "label": profile["label"],
            "chip": profile["chip"],
            "max_tracks": int(profile["max_tracks"]),
            "max_voices": int(profile["max_voices"]),
            "monophonic": bool(profile["monophonic"]),
            "hard_pan": bool(profile["hard_pan"]),
            "mono_output": bool(profile.get("mono_output", False)),
            "reverb": bool(profile["reverb"]),
            "roles": list(profile["roles"]),
            "layer_mode": profile["layer_mode"],
        }
        for style, profile in STYLE_PROFILE.items()
    }
    requested = getattr(args, "style", None)
    if requested:
        if requested not in profiles:
            raise UsageError(f"estilo inválido: {requested}")
        return emit_json({"style": requested, "profile": profiles[requested]})
    if _use_json(args):
        return emit_json({"profiles": profiles, "archetypes": prompts.inferred_scene_table()})
    for style, profile in profiles.items():
        print(f"{style}: {profile['label']}")
        print(f"  canais/pistas: {profile['max_tracks']} | vozes: {profile['max_voices']} | papéis: {', '.join(profile['roles'])}")
    return EXIT_OK


def command_prompt_library(args: argparse.Namespace) -> int:
    library = resources.prompt_library()
    if getattr(args, "id", None):
        selected = next((item for item in library if item.get("id") == args.id), None)
        if selected is None:
            raise DataError(f"prompt {args.id!r} não existe")
        library = [selected]
    if _use_json(args):
        return emit_json({"prompts": library, "count": len(library), "source": str(resources.data_root())})
    for item in library:
        print(f"{item['id']}: {item.get('title')} [{item.get('style')}]")
    print(f"\n{len(library)} prompts (recurso empacotado)")
    return EXIT_OK


# ---------------------------------------------------------------------------
# plan / compose / validate / critique
# ---------------------------------------------------------------------------


def command_plan(args: argparse.Namespace) -> int:
    options = _make_options(args)
    client = None
    try:
        client = _client_for(args, options)
        result = pipeline.plan(args.description, options, client)
        brief = result["brief"]
        payload = {
            "brief": brief.to_dict(),
            "meta": result.get("meta"),
            "warnings": result.get("warnings", []),
            "measure": brief.measure,
            "duration_seconds": round(
                (brief.intro_bars + brief.loop_bars) * brief.quarter_beats_per_bar * 60.0 / brief.bpm, 3
            ),
        }
        if _use_json(args):
            return emit_json(payload)
        print(json.dumps(brief.to_dict(), ensure_ascii=False, indent=2))
        print(f"\n{brief.title}: {brief.style}, {brief.bpm} BPM, {brief.measure}, "
              f"{brief.loop_type}, intro {brief.intro_bars} + loop {brief.loop_bars}")
        print(f"Leitmotiv: {brief.leitmotif_intervals}")
        for warning in payload["warnings"]:
            print(f"Aviso: {warning}", file=sys.stderr)
        return EXIT_OK
    finally:
        _record_usage("plan", client)


def command_compose(args: argparse.Namespace) -> int:
    options = _make_options(args)
    client = None
    try:
        brief_data = pipeline.load_json(args.brief)
        brief = require_brief(brief_data)
        client = _client_for(args, options)
        result = pipeline.compose(brief, options, client)
        blueprint = result["blueprint"]
        if getattr(args, "out", None):
            pipeline.save_json(args.out, blueprint.to_dict())
        payload = {
            "blueprint": blueprint.to_dict(),
            "meta": result.get("meta"),
            "issues": result.get("issues", []),
            "score": result.get("score"),
            "warnings": result.get("warnings", []),
            "saved_to": str(args.out) if getattr(args, "out", None) else None,
        }
        if _use_json(args):
            return emit_json(payload)
        print(f"Blueprint: {len(blueprint.tracks)} pistas, {blueprint.notes_by_beat()} notas")
        print(f"QA: {result['score']}")
        if getattr(args, "out", None):
            print(f"Salvo em {args.out}")
        return EXIT_OK
    finally:
        _record_usage("compose", client)


def command_validate(args: argparse.Namespace) -> int:
    data = pipeline.load_json(args.blueprint)
    repair = bool(getattr(args, "fix", False))
    try:
        blueprint, schema_adjustments = validate_blueprint(data, repair=repair)
    except SchemaError as exc:
        if _use_json(args):
            return emit_json_error("schema", str(exc), details=exc.errors, exit_code=EXIT_DATA)
        print(f"Erro: {exc} — Solução: corrija o JSON ou rode validate --fix", file=sys.stderr)
        for error in exc.errors:
            print(f"  {error.get('path')}: {error.get('message')}", file=sys.stderr)
        return EXIT_DATA
    fixes: list[dict[str, str]] = []
    if repair:
        blueprint, qa_fixes = sanitize_composition(blueprint)
        fixes = list(schema_adjustments) + qa_fixes
    issues = validate_composition(blueprint)
    report = score_issues(issues)
    errors = [issue for issue in issues if issue.severity == "error"]
    # O estado final após reparação é válido se não restarem erros; os ajustes
    # de schema ficam no relatório (antes/depois) e não são erros do estado final.
    valid = not errors
    saved_to = None
    if getattr(args, "out", None):
        if not repair:
            raise UsageError("--out só é permitido junto com --fix (não reescreva a entrada sem pedir)")
        pipeline.save_json(args.out, blueprint.to_dict())
        saved_to = str(args.out)
    payload = {
        "ok": bool(valid),
        "valid": bool(valid),
        "score": report,
        "issues": [issue.to_dict() for issue in issues],
        "schema_warnings": schema_adjustments,
        "fixes": fixes,
        "saved_to": saved_to,
        "suggestions": repair_plan(errors),
        "stats": __import__("music_agent.qa", fromlist=["music_stats"]).music_stats(blueprint),
    }
    exit_code = EXIT_OK if valid else EXIT_DATA
    if _use_json(args):
        return emit_json(payload, ok=valid, exit_code=exit_code)
    print(f"Validação: {report['score']} ({report['grade']}) — {report['errors']} erros, {report['warnings']} avisos")
    for issue in issues:
        prefix = "ERRO" if issue.severity == "error" else "AVISO"
        print(f"  [{prefix}] {issue.code}: {issue.message} ({issue.path})")
    for adjustment in schema_adjustments:
        print(f"  [SCHEMA] {adjustment.get('path')}: {adjustment.get('message')}")
    if saved_to:
        print(f"Corrigido em {saved_to}")
    return exit_code


def command_critique(args: argparse.Namespace) -> int:
    options = _make_options(args)
    client = None
    try:
        brief = None
        if getattr(args, "brief", None):
            brief = require_brief(pipeline.load_json(args.brief))
        client = _client_for(args, options)
        result = pipeline.critique(args.wav, brief, options, client)
        critique = result["critique"]
        payload = {
            "critique": critique.to_dict(),
            "meta": result.get("meta"),
            "warnings": result.get("warnings", []),
            "approved": bool(critique.approved),
        }
        exit_code = EXIT_OK if critique.approved else EXIT_DATA
        if _use_json(args):
            return emit_json(payload, ok=bool(critique.approved), exit_code=exit_code)
        print(f"Crítica: {critique.score_1_to_10}/10 — aprovado: {critique.approved}")
        for axis in (critique.melody_feedback, critique.harmony_and_chip_feedback, critique.rhythm_and_loop_feedback):
            print(f"  {axis}")
        for fix in critique.actionable_fixes:
            print(f"  Correção: {fix}")
        return exit_code
    finally:
        _record_usage("critique", client)


# ---------------------------------------------------------------------------
# theme / render / master / loop / export / neural
# ---------------------------------------------------------------------------


def command_theme(args: argparse.Namespace) -> int:
    options = _make_options(args)
    manifest = pipeline.theme(args.description, options)
    status = manifest.get("status")
    exit_code = EXIT_OK
    if status in ("invalid", "error"):
        exit_code = EXIT_DATA
    elif status == "budget_exceeded":
        exit_code = EXIT_AUTH
    if _use_json(args):
        return emit_json(manifest, ok=status not in ("invalid", "error"), exit_code=exit_code)
    print(pipeline._human_summary(manifest))
    print(f"Diretório: {manifest.get('run_dir') or manifest.get('run_id')}")
    if status == "budget_exceeded":
        print("Aviso: orçamento esgotado; a faixa foi concluída sem novas cobranças.", file=sys.stderr)
    return exit_code


def command_render(args: argparse.Namespace) -> int:
    options = _make_options(args)
    result = pipeline.render_command(args.blueprint, options)
    payload = {
        "render": result["render"],
        "validation": result["validation"],
        "files": result["files"],
        "run_dir": result["run_dir"],
        "fixes": result["fixes"],
        "warnings": result["warnings"],
        "export": result.get("export"),
    }
    if _use_json(args):
        return emit_json(payload)
    render = result["render"]
    print(f"Renderizado: {render['primary_wav']}")
    print(f"Loop: {render['loop']}")
    print(f"Export: {result.get('export')}")
    return EXIT_OK


def command_master(args: argparse.Namespace) -> int:
    options = _make_options(args)
    result = pipeline.master_command(args.wav, options, make_ogg=not getattr(args, "no_ogg", False), lufs=float(args.lufs))
    if _use_json(args):
        return emit_json(result)
    print(f"Master: {result['master_wav']}")
    print(f"Loudness: {result.get('measured_loudness')}")
    if result.get("ogg"):
        print(f"OGG: {result['ogg'].get('output')}")
    return EXIT_OK


def command_loop(args: argparse.Namespace) -> int:
    try:
        result = pipeline.loop_command(
            args.wav,
            start=args.start,
            length=args.length,
            detect=bool(args.detect),
            min_seconds=float(args.min_sec),
            max_seconds=args.max_sec,
            apply_mode=str(args.apply),
        )
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    if _use_json(args):
        return emit_json(result)
    print(f"Loop: start={result.get('loop_start')} end={result.get('loop_end')} length={result.get('loop_length')}")
    for warning in result.get("warnings", []):
        print(f"Aviso: {warning}", file=sys.stderr)
    print(f"Aplicado: {', '.join(result.get('applied') or []) or 'nenhum'}")
    return EXIT_OK


def command_export(args: argparse.Namespace) -> int:
    engine = getattr(args, "engine", None) or "all"
    result = pipeline.export_command(args.dir, engine, out_dir=getattr(args, "out", None))
    statuses = result.get("exported") if result.get("engine") == "all" else [result]
    bad = [item for item in statuses if item.get("status") != "ok"]
    exit_code = EXIT_OK
    if bad:
        exit_code = EXIT_OK if getattr(args, "allow_partial", False) else EXIT_DATA
    if _use_json(args):
        return emit_json({"export": result, "status": result.get("status")}, ok=not bad or bool(getattr(args, "allow_partial", False)), exit_code=exit_code)
    for item in statuses:
        print(f"{item.get('engine')}: {item.get('status')} → {item.get('directory')}")
        for warning in item.get("warnings", []):
            print(f"  Aviso: {warning}", file=sys.stderr)
    return exit_code


def command_neural(args: argparse.Namespace) -> int:
    options = _make_options(args)
    client = None
    try:
        client = _client_for(args, options)
        if client is None:
            raise UsageError("neural exige acesso ao OpenRouter (não use --offline)")
        stem = Path(getattr(args, "out", None)) if getattr(args, "out", None) else (state_dir() / "neural" / slugify(args.prompt[:40]))
        result = client.generate_music(
            args.prompt,
            str(args.model),
            stem,
            image_path=args.image,
            audio_format=str(args.format),
            max_retries=int(args.max_retries),
        )
        audio_path = Path(result["path"])
        sidecar = audio_path.with_suffix(".json")
        loop_info = None
        if audio_path.suffix.lower() == ".wav":
            try:
                loop_meta = read_metadata(audio_path)
                loop_info = {"has_loop": bool(loop_meta.get("smpl")), "frames": loop_meta.get("frames")}
                if getattr(args, "apply_loop", False):
                    detected = pipeline.loop_command(audio_path, detect=True, apply_mode="wav")
                    loop_info["detected"] = detected
            except Exception as exc:  # noqa: BLE001
                loop_info = {"error": str(exc)[:200]}
        manifest = {
            "kind": "neural",
            "created_at": pipeline.utc_now(),
            "prompt": args.prompt,
            "model": args.model,
            "effective_model": result.get("model"),
            "format": result.get("format"),
            "requested_format": result.get("requested_format"),
            "path": str(audio_path),
            "bytes": result.get("bytes"),
            "usage": result.get("usage"),
            "cost_usd": result.get("cost_usd"),
            "cost_known": result.get("cost_known"),
            "loop": loop_info,
            "warnings": ([f"formato devolvido {result.get('format')} difere do pedido"] if result.get("format_mismatch") else []),
        }
        pipeline.save_json(sidecar, manifest)
        if _use_json(args):
            return emit_json({"neural": manifest, "sidecar": str(sidecar)})
        print(f"Áudio neural: {audio_path}")
        print(f"Manifesto: {sidecar}")
        return EXIT_OK
    finally:
        _record_usage("neural", client)


# ---------------------------------------------------------------------------
# models / cost / selftest
# ---------------------------------------------------------------------------


def command_models(args: argparse.Namespace) -> int:
    options = _make_options(args)
    client = None
    try:
        client = _client_for(args, options)
        table_data = catalog.role_table(
            client,
            role=getattr(args, "role", None),
            offline=options.offline,
            refresh=bool(getattr(args, "refresh", False)),
        )
        if _use_json(args):
            return emit_json(
                {
                    "roles": table_data,
                    "offline": options.offline,
                    "source": "static" if options.offline else "catalog",
                }
            )
        rows = []
        for item in table_data:
            chosen = item.get("chosen_info") or {}
            billing = chosen.get("billing") or {}
            if billing.get("kind") == "per_request":
                price = f"US$ {billing.get('usd')}/{billing.get('unit')}"
            elif billing.get("kind") == "per_token":
                price = f"{billing.get('usd_per_1m_input')}/{billing.get('usd_per_1m_output')} por 1M tokens"
            else:
                price = "preço desconhecido"
            rows.append([item["role"], item.get("chosen") or "-", item.get("chosen_status"), price])
        print(table(["Papel", "Modelo", "Status", "Cobrança"], rows))
        return EXIT_OK
    finally:
        _record_usage("models", client)


def command_cost(args: argparse.Namespace) -> int:
    summary = pipeline.cost_summary()
    if _use_json(args):
        return emit_json(summary)
    print(f"Entradas: {summary['entries']}")
    print(f"Observado: {_fmt_money(summary['total_usd'])} | estimado: {_fmt_money(summary['assumed_usd'])} | comprometido: {_fmt_money(summary['committed_usd'])}")
    print(f"Ledger: {summary['ledger']}")
    return EXIT_OK


def command_selftest(args: argparse.Namespace) -> int:
    options = _make_options(args)
    if options.offline and (getattr(args, "live_key", False) or getattr(args, "live_structure", False) or getattr(args, "live_neural", False)):
        raise UsageError("--offline não pode ser combinado com testes --live-*")
    ok, checks = selftest.run_selftest(
        offline=options.offline,
        live_key=bool(getattr(args, "live_key", False)),
        live_structure=bool(getattr(args, "live_structure", False)),
        live_neural=bool(getattr(args, "live_neural", False)),
        budget_usd=options.budget_usd,
        verbose=options.verbose,
    )
    if _use_json(args):
        return emit_json(
            {
                "checks": checks,
                "offline": options.offline,
                "passed": sum(1 for item in checks if item["status"] == "pass"),
                "failed": sum(1 for item in checks if item["status"] == "fail"),
                "skipped": sum(1 for item in checks if item["status"] == "skip"),
            },
            ok=ok,
            exit_code=EXIT_OK if ok else EXIT_DATA,
        )
    for item in checks:
        print(f"[{item['status'].upper()}] {item['name']}: {item['detail']}")
    print(f"\n{sum(1 for item in checks if item['status'] == 'pass')} pass, "
          f"{sum(1 for item in checks if item['status'] == 'fail')} fail, "
          f"{sum(1 for item in checks if item['status'] == 'skip')} skip")
    return EXIT_OK if ok else EXIT_DATA


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        if "--json" in sys.argv:
            payload = {"ok": False, "error": {"kind": "usage", "message": message, "hint": self.format_usage()}}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            raise SystemExit(EXIT_USAGE)
        super().error(message)


def _style_type(value: str) -> str:
    style = normalize_style(value, default="")
    if style not in STYLE_PROFILE:
        raise argparse.ArgumentTypeError(f"estilo inválido: {value}")
    return style


def _add_common(parser: argparse.ArgumentParser) -> None:
    """Flags aceitas antes ou depois do subcomando (SUPPRESS não sobrescreve)."""
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--offline", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--sr", type=int, default=argparse.SUPPRESS)
    parser.add_argument("--budget-usd", "--max-cost", dest="budget_usd", type=float, default=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=float, default=argparse.SUPPRESS)
    parser.add_argument("--seed", type=int, default=argparse.SUPPRESS)
    parser.add_argument("--style", type=_style_type, default=argparse.SUPPRESS)
    parser.add_argument("--bpm", type=int, default=argparse.SUPPRESS)
    parser.add_argument("--stems", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--engine", default=argparse.SUPPRESS)
    parser.add_argument("--out", default=argparse.SUPPRESS)
    parser.add_argument("--max-revisions", type=int, default=argparse.SUPPRESS)
    parser.add_argument("--no-critic", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--no-fallback", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--force", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--backend", choices=["dsp", "fluidsynth", "auto"], default=argparse.SUPPRESS)
    parser.add_argument("--soundfont", default=argparse.SUPPRESS)
    parser.add_argument("--run-id", default=argparse.SUPPRESS)
    parser.add_argument("--allow-partial", action="store_true", default=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = _JsonArgumentParser(prog="music-agent", description="Cria música de jogo com agentes + DSP + áudio neural.")
    parser.add_argument("--version", action="version", version=__version__)
    _add_common(parser)
    sub = parser.add_subparsers(dest="command")

    def add(name: str, help_text: str, handler: Callable[[argparse.Namespace], int]) -> argparse.ArgumentParser:
        item = sub.add_parser(name, help=help_text)
        item.set_defaults(_handler=handler)
        _add_common(item)
        return item

    theme = add("theme", "pipeline completo: descrição -> música pronta", command_theme)
    theme.add_argument("description")

    plan = add("plan", "descrição -> MusicalBrief (diretor ou offline)", command_plan)
    plan.add_argument("description")

    compose = add("compose", "MusicalBrief -> CompositionBlueprint", command_compose)
    compose.add_argument("--brief", required=True)

    validate = add("validate", "valida e (com --fix) corrige um blueprint", command_validate)
    validate.add_argument("--blueprint", required=True)
    validate.add_argument("--fix", action="store_true")

    render = add("render", "renderiza blueprint em WAV/OGG/MIDI/stems", command_render)
    render.add_argument("--blueprint", required=True)

    critique = add("critique", "crítica do áudio (multimodal ou medição)", command_critique)
    critique.add_argument("--wav", required=True)
    critique.add_argument("--brief", default=None)

    master = add("master", "normaliza loudness e exporta OGG", command_master)
    master.add_argument("--wav", required=True)
    master.add_argument("--no-ogg", action="store_true")
    master.add_argument("--lufs", type=float, default=-16.0)

    loop = add("loop", "detecta/aplica pontos de loop em WAV", command_loop)
    loop.add_argument("--wav", required=True)
    loop.add_argument("--detect", action="store_true")
    loop.add_argument("--start", type=int, default=None)
    loop.add_argument("--length", type=int, default=None)
    loop.add_argument("--apply", default="none", choices=["none", "wav", "ogg", "both"])
    loop.add_argument("--min-sec", type=float, default=5.0)
    loop.add_argument("--max-sec", type=float, default=None)

    export = add("export", "gera pasta de importação por engine", command_export)
    export.add_argument("--dir", required=True)

    neural = add("neural", "gera música com Lyria 3 no OpenRouter", command_neural)
    neural.add_argument("--prompt", required=True)
    neural.add_argument("--model", default="lyria-pro")
    neural.add_argument("--image", default=None)
    neural.add_argument("--format", default="mp3", choices=["mp3", "pcm16", "wav", "ogg", "flac"])
    neural.add_argument("--max-retries", type=int, default=3)
    neural.add_argument("--apply-loop", action="store_true")

    models = add("models", "tabela de modelos por papel", command_models)
    models.add_argument("--role", default=None)
    models.add_argument("--refresh", action="store_true")

    add("cost", "resumo do ledger de custos", command_cost)
    add("doctor", "diagnóstico de ambiente e recursos", command_doctor)
    add("style-guide", "perfis de hardware por estilo", command_style_guide)
    library = add("prompt-library", "biblioteca de prompts de exemplo", command_prompt_library)
    library.add_argument("--id", default=None)

    selftest_cmd = add("selftest", "autotestes offline e (opcional) live", command_selftest)
    selftest_cmd.add_argument("--live-key", action="store_true")
    selftest_cmd.add_argument("--live-structure", action="store_true")
    selftest_cmd.add_argument("--live-neural", action="store_true")

    add("version", "versão da skill", command_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_USAGE
    handler = getattr(args, "_handler", None)
    if handler is None:
        parser.print_help()
        return EXIT_USAGE
    try:
        return int(handler(args))
    except KeyboardInterrupt:
        if _use_json(args):
            return emit_json_error("interrupted", "interrompido pelo utilizador", exit_code=EXIT_INTERRUPTED)
        print("Interrompido pelo utilizador.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except SchemaError as exc:
        if _use_json(args):
            return emit_json_error("data", str(exc), details=getattr(exc, "errors", None), exit_code=EXIT_DATA)
        print(f"Erro: {exc} — Solução: corrija os dados (rode validate).", file=sys.stderr)
        for error in getattr(exc, "errors", []) or []:
            print(f"  {error.get('path')}: {error.get('message')}", file=sys.stderr)
        return EXIT_DATA
    except UsageError as exc:
        if _use_json(args):
            return emit_json_error("usage", str(exc), hint=exc.hint, exit_code=EXIT_USAGE)
        print(f"Erro: {exc} — Solução: {exc.hint or 'verifique --help'}", file=sys.stderr)
        return EXIT_USAGE
    except DependencyError as exc:
        if _use_json(args):
            return emit_json_error("dependency", str(exc), hint=exc.hint, exit_code=EXIT_DEPENDENCY)
        print(f"Erro: {exc} — Solução: {exc.hint or 'instale a dependência'}", file=sys.stderr)
        return EXIT_DEPENDENCY
    except DataError as exc:
        if _use_json(args):
            return emit_json_error("data", str(exc), hint=exc.hint, details=exc.details, exit_code=EXIT_DATA)
        print(f"Erro: {exc} — Solução: {exc.hint or 'corrija os dados'}", file=sys.stderr)
        return EXIT_DATA
    except AuthError as exc:
        if _use_json(args):
            return emit_json_error("auth", str(exc), hint=exc.hint, exit_code=EXIT_AUTH)
        print(f"Erro: {exc} — Solução: {exc.hint or 'verifique a credencial'}", file=sys.stderr)
        return EXIT_AUTH
    except BudgetError as exc:
        if _use_json(args):
            return emit_json_error("budget", str(exc), hint=exc.hint, exit_code=EXIT_AUTH)
        print(f"Erro: {exc} — Solução: {exc.hint or 'aumente o orçamento'}", file=sys.stderr)
        return EXIT_AUTH
    except PayloadError as exc:
        if _use_json(args):
            return emit_json_error("payload", str(exc), hint=exc.hint, exit_code=EXIT_DATA)
        print(f"Erro: {exc} — Solução: {exc.hint or 'reduza o payload'}", file=sys.stderr)
        return EXIT_DATA
    except DryRunError as exc:
        if _use_json(args):
            return emit_json({"dry_run": True, "detail": str(exc)}, ok=True)
        print(f"DRY-RUN: {exc}")
        return EXIT_OK
    except OpenRouterError as exc:
        if _use_json(args):
            return emit_json_error(exc.kind, str(exc), hint=exc.hint, exit_code=exc.exit_code)
        print(f"Erro: {exc} — Solução: {exc.hint or 'verifique a conexão/modelo'}", file=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        if _use_json(args):
            return emit_json_error("file", str(exc), exit_code=EXIT_USAGE)
        print(f"Erro: {exc} — Solução: verifique o caminho", file=sys.stderr)
        return EXIT_USAGE
    except MusicAgentError as exc:
        if _use_json(args):
            return emit_json_error(exc.kind, str(exc), hint=exc.hint, exit_code=exc.exit_code)
        print(f"Erro: {exc} — Solução: {exc.hint or 'verifique os dados'}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001
        if _use_json(args):
            return emit_json_error("unexpected", f"{type(exc).__name__}: {exc}", hint="rode doctor e selftest", exit_code=EXIT_DATA)
        print(f"Erro inesperado: {type(exc).__name__}: {exc}", file=sys.stderr)
        if getattr(args, "verbose", False):
            import traceback

            traceback.print_exc()
        print("Solução: rode 'doctor' e 'selftest' para diagnosticar.", file=sys.stderr)
        return EXIT_DATA


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
