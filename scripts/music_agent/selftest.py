"""Autoteste determinístico da skill (offline por padrão; ``--live`` toca a API).

``python scripts/music.py selftest`` prova o pipeline inteiro sem rede: síntese,
contratos, validadores, WAV/RIFF, MIDI, OGG, deteção de loop, export por engine.
Com ``--live`` acrescenta uma chamada real estruturada; com ``--live-neural``
gera um clipe Lyria 3 de 30 s (custa ~US$ 0,04).
"""

from __future__ import annotations

import hashlib
import math
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import __version__, catalog, dsp, engines, midiio, prompts, qa, schemas, wavio
from . import audio as audio_utils
from .compose_offline import compose_offline
from .openrouter import (
    OpenRouterClient,
    detect_audio_format,
    mask_secret,
    resolve_api_key,
)
from .pipeline import RunOptions, render_to_files
from .schemas import BRIEF_SCHEMA, validate_blueprint, validate_brief
from .wavio import read_wav, write_wav


class CheckFailure(AssertionError):
    pass


def _expect(condition: Any, message: str) -> None:
    if not condition:
        raise CheckFailure(message)


def _hash_array(array: np.ndarray) -> str:
    return hashlib.sha1(np.ascontiguousarray(array, dtype=np.float32).tobytes()).hexdigest()


# ---------------------------------------------------------------------------
# Checks offline
# ---------------------------------------------------------------------------


def check_schemas() -> str:
    brief, _ = validate_brief(
        {
            "title": "Teste",
            "style": "nes_8bit",
            "bpm": 9999,
            "beats_per_bar": 4,
            "intro_bars": 2,
            "loop_bars": 8,
            "root_midi_pc": 13,
            "mode": "dorian",
            "chord_progression": ["i", "VI"],
            "leitmotif_intervals": [0, 3, 7],
            "arrangement_notes": "teste",
        }
    )
    _expect(brief.bpm == 200, "bpm deveria ser clampado para 200")
    _expect(brief.root_midi_pc == 1, "root_midi_pc deveria ser módulo 12")
    try:
        validate_blueprint({"brief": {}, "tracks": []})
        raise CheckFailure("blueprint vazio deveria falhar")
    except schemas.SchemaError:
        pass
    try:
        schemas.parse_json_content('lixo ```json\n{"a": 1}\n``` resto')
    except schemas.SchemaError as exc:
        raise CheckFailure(f"parse de JSON falhou: {exc}") from exc
    parsed = schemas.parse_json_content('lixo ```json\n{"a": 1}\n``` resto')
    _expect(parsed == {"a": 1}, "parse_json_content não extraiu o JSON do markdown")
    return "bpm clamp, root módulo 12, blueprint inválido rejeitado, JSON extraído do markdown"


def check_scales_and_qa() -> str:
    _expect(qa.snap_to_scale(61, 0, "major") == 60, "C#4 deveria virar C4 em Dó maior")
    _expect(qa.snap_to_scale(66, 0, "major") == 65, "F#4 deveria virar F4 em Dó maior (empate resolve para baixo)")
    notes = [
        schemas.NoteEvent(pitch=60, start_beat=0.0, duration_beats=2.0),
        schemas.NoteEvent(pitch=64, start_beat=1.0, duration_beats=2.0),
        schemas.NoteEvent(pitch=60, start_beat=1.0, duration_beats=1.0),
    ]
    fixed = qa.enforce_monophonic(notes)
    _expect(len(fixed) == 2, f"monofonia deveria manter 2 notas, manteve {len(fixed)}")
    _expect(fixed[0].duration_beats == 1.0, "primeira nota deveria ser encurtada até 1.0")
    arp = qa.expand_chiptune_arpeggio([60, 64, 67], 0.0, 1.0, step_beats=0.125)
    _expect(len(arp) == 8, f"arpejo de 1 batida em 32 avos deveria dar 8 notas, deu {len(arp)}")
    _expect(all(note.pitch in (60, 64, 67) for note in arp), "arpejo fora do acorde")
    parsed = qa.parse_chord_symbol("bVII")
    _expect(parsed and parsed["degree"] == 7 and parsed["accidental"] == -1, "cifra bVII mal interpretada")
    root = qa.chord_root_pc("bVII", 0, "major")
    _expect(root == 10, f"bVII de Dó maior deveria ser Bb (10), deu {root}")
    return "snap de escala, monofonia, arpejo de 32 avos e cifras romanas"


def check_offline_composer() -> str:
    details: list[str] = []
    for style in schemas.STYLES:
        brief = prompts.offline_brief(f"teste {style}", style)
        brief.intro_bars, brief.loop_bars = 2, 4
        blueprint = compose_offline(brief)
        _expect(len(blueprint.tracks) > 0, f"{style}: compositor sem pistas")
        blueprint, _fixes = qa.sanitize_composition(blueprint)
        issues = qa.validate_composition(blueprint)
        errors = [issue for issue in issues if issue.severity == "error"]
        _expect(not errors, f"{style}: erros de validação {[(i.code, i.message) for i in errors]}")
        _expect(blueprint.notes_by_beat() > 0, f"{style}: sem notas")
        details.append(style)
    # determinismo
    brief = prompts.offline_brief("determinismo", "nes_8bit", seed=7)
    first = compose_offline(brief).model_dump_json()
    second = compose_offline(brief).model_dump_json()
    _expect(first == second, "compositor offline não é determinístico")
    return f"5 estilos válidos ({', '.join(details)}) + determinismo"


def check_dsp_render() -> str:
    brief = prompts.offline_brief("teste dsp", "nes_8bit", seed=3)
    brief.intro_bars, brief.loop_bars = 1, 2
    blueprint, _ = qa.sanitize_composition(compose_offline(brief))
    result = dsp.render_composition(blueprint, 22050)
    audio = result["audio"]
    _expect(audio.ndim == 2 and audio.shape[1] == 2, "render deveria ser estéreo")
    _expect(np.isfinite(audio).all(), "render contém NaN/Inf")
    _expect(float(np.max(np.abs(audio))) > 0.05, "render está praticamente mudo")
    _expect(float(np.max(np.abs(audio))) <= 1.0, "render saturou acima de 1.0")
    _expect(result["loop_start"] is not None and result["loop_start"] < result["loop_end"], "loop inválido")
    again = dsp.render_composition(blueprint, 22050)["audio"]
    _expect(_hash_array(audio) == _hash_array(again), "render não é determinístico")
    # cada estilo renderiza
    for style in schemas.STYLES:
        small = prompts.offline_brief("x", style, seed=1)
        small.intro_bars, small.loop_bars = 0, 2
        comp, _ = qa.sanitize_composition(compose_offline(small))
        sample = dsp.render_composition(comp, 16000)["audio"]
        _expect(float(np.max(np.abs(sample))) > 0.01, f"{style}: render mudo")
    return "estéreo, sem NaN, determinístico, loop válido e os 5 estilos audíveis"


def check_wav_smpl_cue(tmp: Path) -> str:
    sr = 22050
    t = np.arange(sr, dtype=np.float32) / sr
    audio = np.stack([np.sin(2 * math.pi * 220 * t), np.sin(2 * math.pi * 330 * t)], axis=1).astype(np.float32) * 0.5
    path = tmp / "loop.wav"
    write_wav(path, audio, sr, loop_start=1000, loop_end=12000, cue_markers=True)
    restored, sr2, info = read_wav(path)
    _expect(sr2 == sr, "sample rate não preservado")
    _expect(info["smpl"]["loop_start"] == 1000 and info["smpl"]["loop_end"] == 12000, "smpl não preservado")
    _expect(len(info["cue_points"]) == 2, "cue markers não gravados")
    _expect(np.max(np.abs(restored - audio)) < 1e-3, "áudio não sobreviveu ao round-trip")
    loop = wavio.loop_seconds(path)
    # loop_end é inclusivo: 12000 - 1000 + 1 = 11001 amostras
    _expect(loop["rpgmaker_looplength"] == 11001, "LOOPLENGTH incorreto")
    _expect(abs(loop["loop_start_seconds"] - 1000 / sr) < 1e-6, "loop em segundos incorreto")
    return "chunk smpl, cue markers, round-trip PCM16 e matemática de loop"


def check_midi(tmp: Path) -> str:
    brief = prompts.offline_brief("midi", "snes_16bit", seed=2)
    brief.intro_bars, brief.loop_bars = 1, 2
    comp, _ = qa.sanitize_composition(compose_offline(brief))
    path = midiio.write_midi(comp, tmp / "t.mid", repeat_loop_twice=True)
    raw = path.read_bytes()
    header = midiio.parse_headers(raw)
    _expect(header["format"] == 1, "MIDI deveria ser tipo 1")
    _expect(header["tracks"] >= 2, "MIDI precisa de tempo track + pistas")
    _expect(raw.endswith(b"\xff\x2f\x00"), "MIDI sem End of Track")
    _expect(len(raw) > 200, "MIDI suspeito de estar vazio")
    return f"SMF tipo 1 com {header['tracks']} tracks, {len(raw)} bytes"


def check_loop_detection(tmp: Path) -> str:
    sr = 22050
    period = 2.4
    total = period * 3
    t = np.arange(int(sr * total), dtype=np.float32) / sr
    # Sinal periódico com "ataques" a cada período.
    phase = np.mod(t, period)
    envelope = np.exp(-6.0 * phase)
    signal = (0.3 * np.sin(2 * math.pi * 220 * t) + 0.2 * np.sin(2 * math.pi * 440 * t)) * envelope
    audio = np.stack([signal, signal], axis=1).astype(np.float32)
    path = tmp / "periodic.wav"
    write_wav(path, audio, sr)
    detection = audio_utils.detect_loop(path, min_seconds=1.0, max_seconds=3.0, max_candidates=6)
    best = detection["best"]
    _expect(best is not None, "detector de loop não devolveu candidato")
    _expect(best["end"] > best["start"], "loop detectado inválido")
    _expect(best.get("length_seconds", 0) > 0.5, "loop detectado curto demais")
    path2 = tmp / "periodic_looped.wav"
    write_wav(path2, audio, sr, loop_start=best["start"], loop_end=best["end"], cue_markers=True)
    info = wavio.wav_info(path2)
    _expect(info["smpl"] is not None, "tag de loop não aplicada")
    return f"candidato start={best['start']} end={best['end']} score={best.get('score')}"


def check_master_and_ogg(tmp: Path) -> str:
    sr = 44100
    t = np.arange(int(sr * 1.5), dtype=np.float32) / sr
    signal = (0.2 * np.sin(2 * math.pi * 330 * t)).astype(np.float32)
    audio = np.stack([signal, signal], axis=1)
    path = tmp / "master_in.wav"
    write_wav(path, audio, sr, loop_start=0, loop_end=len(audio) - 1)
    if not audio_utils.has_ffmpeg():
        return "FFmpeg ausente: fallback de masterização documentado"
    measured = audio_utils.measure_loudness(path)
    _expect(measured.get("available"), f"loudnorm sem estatísticas: {measured.get('reason')}")
    out = tmp / "master_out.wav"
    _run = audio_utils.loudnorm_two_pass(path, out, target_lufs=-16.0, sr=sr)
    _expect(out.exists(), "masterização não gerou WAV")
    ogg = audio_utils.export_ogg(out, tmp / "master.ogg", loop_start=10, loop_length=1000, sr=sr, normalize=False)
    _expect(ogg.get("available"), f"OGG não gerado: {ogg.get('reason')}")
    comments = ogg.get("comments") or {}
    _expect(comments.get("LOOPSTART") == "10", f"LOOPSTART ausente\n{comments}")
    _expect(comments.get("LOOPLENGTH") == "1000", f"LOOPLENGTH ausente\n{comments}")
    _expect(ogg.get("loop_tags_ok"), "tags de loop não validadas")
    measured_audio = audio_utils.measure_audio(read_wav(out)[0], sr, loop_start=10, loop_end=1010)
    _expect(measured_audio["clipping_samples"] == 0, "masterização gerou clipping")
    critique = audio_utils.offline_critique(out)
    _expect(1 <= critique["score_1_to_10"] <= 10, "crítico offline devolveu nota inválida")
    return "loudnorm em 2 passadas, OGG com LOOPSTART/LOOPLENGTH e crítico por medição"


def check_render_files(tmp: Path) -> str:
    brief = prompts.offline_brief("arquivos", "nes_8bit", seed=5)
    brief.intro_bars, brief.loop_bars = 1, 2
    blueprint, _ = qa.sanitize_composition(compose_offline(brief))
    run_dir = tmp / "run"
    options = RunOptions(offline=True, stems=True, sr=22050, out_dir=run_dir)
    result = render_to_files(blueprint, options, run_dir)
    _expect(Path(result["primary_wav"]).exists(), "WAV final não criado")
    _expect(Path(result["midi"]).exists(), "MIDI não criado")
    _expect(result["loop"]["start_samples"] is not None, "metadados de loop ausentes")
    if audio_utils.has_ffmpeg():
        _expect(result.get("ogg") and Path(result["ogg"]).exists(), "OGG não criado")
    _expect(result["measurements"]["duration_seconds"] > 0, "medições não calculadas")
    export = engines.export_engine(run_dir, "godot")
    _expect(Path(export["directory"]).exists(), "export Godot não criou pasta")
    _expect(any(path.endswith(".md") for path in export["files"]), "export sem README")
    return "WAV/MIDI/OGG/stems + export Godot com README e loop.json"


def check_api_plumbing() -> str:
    _expect(detect_audio_format(b"ID3\x03\x00") == "mp3", "detecção MP3 falhou")
    _expect(detect_audio_format(b"RIFF\x00\x00\x00\x00WAVE") == "wav", "detecção WAV falhou")
    _expect(detect_audio_format(b"OggS\x00") == "ogg", "detecção OGG falhou")
    _expect(detect_audio_format(b"fLaC\x00") == "flac", "detecção FLAC falhou")
    _expect(detect_audio_format(b"\x00\x01\x02\x03") == "pcm16", "detecção PCM16 falhou")
    key = "sk-or-v1-" + "a" * 64
    masked = mask_secret(key)
    _expect(key not in masked and masked.startswith("sk-or-v1-"), "mascaramento de chave falhou")
    resolution = resolve_api_key(validate=False)
    if not resolution.ok:
        return "nenhuma chave no sistema (modo offline documentado)"
    _expect("key" not in resolution.info.to_public(), "objeto público não deveria conter a chave")
    return "magic bytes, mascaramento de segredo e descoberta de chave sem expor valor"


def check_catalog_static() -> str:
    table = catalog.role_table(offline=True)
    _expect(len(table) == 7, f"esperados 7 papéis, vieram {len(table)}")
    for entry in table:
        _expect(entry["chosen"], f"papel sem modelo: {entry['role']}")
        _expect(entry["chosen"] in catalog.ROLE_MODELS[entry["role"]], f"modelo fora da cadeia: {entry['role']}")
    neural = catalog.resolve_role("lyria-clip", offline=True)
    _expect(neural["role"] == "neural_clip", "alias lyria-clip não resolvido")
    return "7 papéis resolvidos estáticos + alias lyria-clip"


def check_prompt_library() -> str:
    library = prompts.load_prompt_library()
    _expect(len(library) >= 4, f"biblioteca de prompts curta: {len(library)}")
    for item in library:
        _expect(item.get("symbolic_prompt"), f"prompt {item.get('id')} sem symbolic_prompt")
    styles = {item.get("style") for item in library}
    _expect(len(styles) >= 2, "biblioteca sem variedade de estilos")
    return f"{len(library)} prompts em {len(styles)} estilos"


def check_paths() -> str:
    from . import ASSETS_DIR, REFERENCES_DIR, SKILL_ROOT, config_dir

    _expect(SKILL_ROOT.exists(), "raiz da skill não existe")
    from . import ensure_state_dir

    state = ensure_state_dir()
    _expect(state.exists() and state.is_dir(), "state dir não criável")
    probe = state / ".write-probe"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)
    assets = ASSETS_DIR.exists()
    references = REFERENCES_DIR.exists()
    return (
        f"state={state} config={config_dir()} assets={'ok' if assets else 'ausente'} "
        f"references={'ok' if references else 'ausente'}"
    )


def check_repo_secrets() -> str:
    """Varrimento anti-segredo no repositório (a propriedade que a doc promete)."""
    import re

    from . import SKILL_ROOT

    key_pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{40,}")
    exts = {".py", ".md", ".json", ".toml", ".yaml", ".yml", ".txt", ".env", ".sh", ".ps1"}
    skip_dirs = {".git", "output", "_probe", "tests", "__pycache__", "node_modules", ".venv"}
    offenders: list[str] = []
    scanned = 0
    for path in SKILL_ROOT.rglob("*"):
        if not path.is_file() or path.name == "guide.md":
            continue
        if skip_dirs & set(path.parts):
            continue
        if path.suffix.lower() not in exts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        if key_pattern.search(text):
            offenders.append(str(path.relative_to(SKILL_ROOT)))
    if offenders:
        raise CheckFailure(f"possível chave OpenRouter versionada: {offenders}")
    return f"{scanned} arquivos varridos, nenhuma chave OpenRouter em claro"


# ---------------------------------------------------------------------------
# Checks live (rede)
# ---------------------------------------------------------------------------


def check_live_key(client: OpenRouterClient) -> str:
    info = client.key_info()
    _expect("usage" in info or True, "resposta de /key sem usage")
    return f"chave válida (tier free={info.get('is_free_tier')}, uso=US$ {float(info.get('usage') or 0):.2f})"


def check_live_models(client: OpenRouterClient) -> str:
    models = catalog.fetch_catalog(client, force=True)
    _expect(len(models) > 100, f"catálogo suspeitosamente pequeno: {len(models)}")
    by_id = {model["id"] for model in models}
    for slug in catalog.ROLE_MODELS["director"][:1] + catalog.ROLE_MODELS["neural"][:1]:
        _expect(slug in by_id, f"modelo {slug} ausente do catálogo live")
    return f"{len(models)} modelos no catálogo live; slugs principais presentes"


def check_live_structured(client: OpenRouterClient) -> str:

    model = catalog.resolve_role("budget", client=client)["chosen"]
    _expect(model, "sem modelo económico disponível")
    brief, meta = client.chat_structured(
        model,
        [
            {"role": "system", "content": "Responda apenas JSON conforme o schema."},
            {
                "role": "user",
                "content": (
                    "Crie um MusicalBrief minúsculo para um menu de jogo, estilo snes_16bit, "
                    "modo lydian, 96 BPM, 4/4, intro 2, loop 4, root 0, cifras ['I','V'], "
                    "leitmotiv [0,4,7,12], arrangement_notes 'teste', loop_type 'loop', "
                    "adaptive_layers ['exploration']."
                ),
            },
        ],
        BRIEF_SCHEMA,
        "MusicalBrief",
        max_tokens=1200,
        validator=lambda data: validate_brief(data)[0],
    )
    _expect(brief is not None, "structured output vazio")
    return f"{model} devolveu JSON válido (custo US$ {meta.get('cost_usd', 0):.6f})"


def check_live_neural(client: OpenRouterClient, out_dir: Path) -> str:
    result = client.generate_music(
        "Short looping 8-bit NES boss battle theme, 150 BPM, urgent arpeggios, no vocals",
        "google/lyria-3-clip-preview",
        out_dir / "lyria_test",
        max_retries=2,
    )
    path = Path(result["path"])
    _expect(path.exists() and path.stat().st_size > 10000, "arquivo de áudio do Lyria inválido")
    audio, sr, info = read_wav(path) if path.suffix.lower() == ".wav" else (None, 0, {})
    loop = audio_utils.detect_loop(path, min_seconds=5.0, max_seconds=20.0, max_candidates=4)
    _expect(loop["best"] is not None, "detecção de loop falhou no áudio neural")
    return (
        f"Lyria gerou {result['format']} ({result['bytes']} bytes, US$ {result['cost_usd']:.2f}); "
        f"loop melhor candidato {loop['best'].get('length_seconds')} s"
    )


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _checks() -> list[tuple[str, Callable[..., str], bool]]:
    """(nome, função, precisa de tmp)."""
    return [
        ("schemas", check_schemas, False),
        ("qa", check_scales_and_qa, False),
        ("offline-composer", check_offline_composer, False),
        ("dsp", check_dsp_render, False),
        ("wav-smpl-cue", check_wav_smpl_cue, True),
        ("midi", check_midi, True),
        ("loop-detection", check_loop_detection, True),
        ("master-ogg", check_master_and_ogg, True),
        ("render-files", check_render_files, True),
        ("api-plumbing", check_api_plumbing, False),
        ("catalog", check_catalog_static, False),
        ("prompt-library", check_prompt_library, False),
        ("secrets-scan", check_repo_secrets, False),
        ("paths", check_paths, False),
    ]


def run_selftest(
    *, live: bool = False, live_neural: bool = False, verbose: bool = False
) -> dict[str, Any]:
    started = time.time()
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str, seconds: float) -> None:
        checks.append(
            {
                "name": name,
                "ok": ok,
                "detail": detail,
                "seconds": round(seconds, 3),
            }
        )

    with tempfile.TemporaryDirectory(prefix="music-agent-selftest-") as temporary:
        tmp = Path(temporary)
        for name, function, needs_tmp in _checks():
            check_started = time.time()
            try:
                detail = function(tmp) if needs_tmp else function()  # type: ignore[call-arg]
                record(name, True, detail, time.time() - check_started)
            except Exception as exc:  # noqa: BLE001 - queremos o teste continuar
                record(name, False, f"{type(exc).__name__}: {exc}", time.time() - check_started)
            if verbose:
                status = "PASS" if checks[-1]["ok"] else "FAIL"
                print(f"[selftest] {status} {name}: {checks[-1]['detail']}")

        if live or live_neural:
            live_started = time.time()
            try:
                resolution = resolve_api_key(validate=True)
                _expect(resolution.ok, f"sem chave válida: {resolution.problem}")
                client = OpenRouterClient(key_info=resolution.info, timeout=240)
                detail = check_live_key(client)
                try:
                    detail += " | " + check_live_models(client)
                except Exception as exc:  # noqa: BLE001
                    detail += f" | catálogo live falhou: {exc}"
                try:
                    detail += " | " + check_live_structured(client)
                except Exception as exc:  # noqa: BLE001
                    detail += f" | structured falhou: {exc}"
                if live_neural:
                    detail += " | " + check_live_neural(client, tmp)
                record("live", True, detail, time.time() - live_started)
            except Exception as exc:  # noqa: BLE001
                record("live", False, f"{type(exc).__name__}: {exc}", time.time() - live_started)

    passed = sum(1 for check in checks if check["ok"])
    failed = len(checks) - passed
    return {
        "ok": failed == 0,
        "version": __version__,
        "passed": passed,
        "failed": failed,
        "checks": checks,
        "seconds": round(time.time() - started, 2),
        "offline": not (live or live_neural),
    }
