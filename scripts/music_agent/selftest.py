"""Autotestes determinísticos (offline por padrão; ``--live-*`` toca a API).

Cada subchecagem tem status próprio (``pass``/``fail``/``skip``). Uma capacidade
solicitada que falha **reprova** o autoteste; nada de ``or True``. O teste live
respeita o orçamento e nunca roda junto de ``--offline``.
"""

from __future__ import annotations

import hashlib
import math
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import __version__, catalog, dsp, engines, midiio, prompts, qa, resources, schemas, wavio
from . import audio as audio_utils
from .compose_offline import compose_offline
from .openrouter import (
    BudgetError,
    KeyInfo,
    OpenRouterClient,
    detect_audio_format,
    detect_image_format,
    mask_secret,
    resolve_api_key,
)
from .pipeline import RunOptions, render_to_files
from .schemas import BRIEF_SCHEMA
from .wavio import loop_seconds, read_metadata, read_wav, write_wav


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
    brief, adjustments = schemas.validate_brief(
        {
            "title": "Teste",
            "style": "nes_8bit",
            "bpm": 9999,
            "beats_per_bar": 4,
            "beat_unit": 4,
            "intro_bars": 2,
            "loop_bars": 8,
            "root_midi_pc": 13,
            "mode": "dorian",
            "chord_progression": ["i", "VI"],
            "leitmotif_intervals": [0, 3, 7],
            "arrangement_notes": "teste",
        }
    )
    _expect(brief.bpm == 200, "bpm deveria ser clampado para 200 no modo de reparação")
    _expect(brief.root_midi_pc == 11, "root_midi_pc fora de 0..11 deveria ser clampado")
    try:
        schemas.require_brief({"title": "x", "style": "nes_8bit"})
        raise CheckFailure("brief incompleto deveria falhar na validação estrita")
    except schemas.SchemaError:
        pass
    try:
        schemas.require_blueprint({"brief": {}, "tracks": []})
        raise CheckFailure("blueprint vazio deveria falhar")
    except schemas.SchemaError:
        pass
    parsed = schemas.parse_json_content('lixo ```json\n{"a": 1}\n``` resto')
    _expect(parsed == {"a": 1}, "parse_json_content não extraiu o JSON do markdown")
    _expect(schemas.quarter_beats_per_bar(brief) == 4.0, "4/4 deveria ter 4 semínimas")
    waltz = schemas.MusicalBrief(**{**brief.to_dict(), "beats_per_bar": 3, "beat_unit": 4})
    _expect(schemas.quarter_beats_per_bar(waltz) == 3.0, "3/4 deveria ter 3 semínimas")
    eighths = schemas.MusicalBrief(**{**brief.to_dict(), "beats_per_bar": 6, "beat_unit": 8})
    _expect(schemas.quarter_beats_per_bar(eighths) == 3.0, "6/8 deveria ter 3 semínimas")
    return f"clamp/estrito separados, 4/4, 3/4 e 6/8 corretos, JSON extraído ({len(adjustments)} ajustes)"


def check_scales_and_qa() -> str:
    _expect(qa.snap_to_scale(61, 0, "major") == 60, "C#4 deveria virar C4 em Dó maior")
    _expect(qa.snap_to_scale(66, 0, "major") == 65, "F#4 deveria virar F4 em Dó maior")
    notes = [
        schemas.NoteEvent(pitch=60, start_beat=0.0, duration_beats=2.0),
        schemas.NoteEvent(pitch=64, start_beat=1.0, duration_beats=2.0),
        schemas.NoteEvent(pitch=60, start_beat=1.0, duration_beats=1.0),
    ]
    fixed = qa.enforce_monophonic(notes)
    _expect(len(fixed) == 2, f"monofonia deveria manter 2 notas, manteve {len(fixed)}")
    arp = qa.expand_chiptune_arpeggio([60, 64, 67], 0.0, 1.0, step_beats=0.125, max_notes=512)
    _expect(len(arp) == 8, f"arpejo de 1 semínima em 1/32 deveria dar 8 notas, deu {len(arp)}")
    _expect(all(note.pitch in (60, 64, 67) for note in arp), "arpejo fora do acorde")
    # Escala ∩ tessitura: Ré maior baixo 35 deve virar uma classe de Ré maior.
    low, high = 36, 60
    fixed_pitch = qa.snap_pitch_into_range(35, 2, "major", low, high)
    _expect(fixed_pitch % 12 in qa.scale_pitch_classes(2, "major"), "encaixe saiu do modo")
    _expect(low <= fixed_pitch <= high, "encaixe saiu da tessitura")
    parsed = qa.parse_chord_symbol("bVII")
    _expect(parsed and parsed["degree"] == 7 and parsed["accidental"] == -1, "cifra bVII mal interpretada")
    _expect(qa.chord_root_pc("bVII", 0, "major") == 10, "bVII de Dó maior deveria ser Bb")
    _expect(qa.chord_root_pc("VII", 0, "mixolydian") == 10, "VII do mixolídio deveria ser Si♭")
    _expect(qa.chord_root_pc("bVII", 0, "mixolydian") == 9, "bVII altera o grau, não é sinônimo de VII")
    _expect(qa.chord_root_pc("V", 0, "major") == 7, "V de Dó maior deveria ser Sol")
    # Pentatônica: grau VII não existe; deve ser rejeitado, não lançar IndexError.
    _expect(qa.chord_supported("i", "pentatonic_minor"), "i deveria existir na pentatônica")
    _expect(not qa.chord_supported("VII", "pentatonic_minor"), "VII não deveria existir na pentatônica")
    # Percussão monofônica preserva backbeat.
    kicks = [schemas.NoteEvent(36, 0.0, 0.25), schemas.NoteEvent(36, 2.0, 0.25)]
    snares = [schemas.NoteEvent(38, 1.0, 0.25), schemas.NoteEvent(38, 3.0, 0.25)]
    hats = [schemas.NoteEvent(42, index * 0.5, 0.1) for index in range(8)]
    perc = qa.enforce_percussion(kicks + snares + hats)
    pitches = {note.pitch for note in perc}
    _expect(36 in pitches and 38 in pitches, "bumbo/caixa desapareceram no saneamento percussivo")
    return "escala/tessitura, monofonia, arpejo, cifras, pentatônica e backbeat preservado"


def check_offline_composer() -> str:
    for style in schemas.STYLES:
        for meter in ((4, 4), (3, 4), (6, 8), (5, 4), (7, 8)):
            brief = prompts.offline_brief(f"teste {style}", style)
            brief.beats_per_bar, brief.beat_unit = meter
            brief.intro_bars, brief.loop_bars = 2, 8
            blueprint = compose_offline(brief)
            blueprint, _fixes = qa.sanitize_composition(blueprint)
            errors = [issue for issue in qa.validate_composition(blueprint) if issue.severity == "error"]
            _expect(not errors, f"{style} {meter}: erros {[(i.code, i.message) for i in errors]}")
            _expect(blueprint.notes_by_beat() > 0, f"{style}: sem notas")
    brief = prompts.offline_brief("determinismo", "nes_8bit", seed=7)
    first = compose_offline(brief).model_dump_json()
    second = compose_offline(brief).model_dump_json()
    _expect(first == second, "compositor offline não é determinístico")
    return "5 estilos × 5 métricas válidos + determinismo"


def check_dsp_render() -> str:
    brief = prompts.offline_brief("teste dsp", "nes_8bit", seed=3)
    brief.intro_bars, brief.loop_bars = 1, 2
    blueprint, _ = qa.sanitize_composition(compose_offline(brief))
    result = dsp.render_composition(blueprint, 22050, stems=True)
    audio = result["audio"]
    reference = result["reference"]
    _expect(audio.ndim == 2 and audio.shape[1] == 2, "render deveria ser estéreo")
    _expect(np.isfinite(audio).all(), "render contém NaN/Inf")
    _expect(float(np.max(np.abs(audio))) > 0.05, "render está praticamente mudo")
    _expect(float(np.max(np.abs(audio))) <= 1.0, "render saturou acima de 1.0")
    stems = result.get("stems") or {}
    _expect(stems, "stems não foram renderizados")
    total = sum(stems.values())
    _expect(float(np.max(np.abs(total - reference))) < 1e-5, "soma dos stems não recompõe a referência")
    again = dsp.render_composition(blueprint, 22050)["audio"]
    _expect(_hash_array(audio) == _hash_array(again), "render não é determinístico")
    for style in schemas.STYLES:
        small = prompts.offline_brief("x", style, seed=1)
        small.intro_bars, small.loop_bars = 0, 2
        comp, _ = qa.sanitize_composition(compose_offline(small))
        sample = dsp.render_composition(comp, 16000)["audio"]
        _expect(float(np.max(np.abs(sample))) > 0.01, f"{style}: render mudo")
    return "estéreo, sem NaN, determinístico, stems==referência e os 5 estilos audíveis"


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
    labels = {cue["id"]: cue.get("label") for cue in info["cue_points"]}
    _expect("LOOP_START" in labels.values() and "LOOP_END" in labels.values(), "labels de cue ausentes")
    _expect(all(cue.get("sample") == cue.get("sample_offset") for cue in info["cue_points"]), "cue usa campo errado")
    _expect(np.max(np.abs(restored - audio)) < 1e-3, "áudio não sobreviveu ao round-trip")
    loop = wavio.loop_seconds(path)
    _expect(loop["rpgmaker_looplength"] == 11001, "LOOPLENGTH incorreto")
    # Marcar um WAV não pode recodificar o PCM.
    before = wavio.data_sha256(path)
    wavio.mark_loop_metadata(path, 2000, 9000)
    after = wavio.data_sha256(path)
    _expect(before == after, "marcar loop recodificou o áudio")
    meta = read_metadata(path)
    _expect(meta["smpl"]["loop_start"] == 2000 and meta["smpl"]["loop_end"] == 9000, "smpl após marcação incorreto")
    return "smpl/cue corretos, labels e dwSampleOffset, PCM preservado na marcação"


def check_midi(tmp: Path) -> str:
    brief = prompts.offline_brief("midi 6/8", "snes_16bit", seed=2)
    brief.beats_per_bar, brief.beat_unit = 6, 8
    brief.intro_bars, brief.loop_bars = 1, 2
    comp, _ = qa.sanitize_composition(compose_offline(brief))
    edited = midiio.write_midi(comp, tmp / "t.mid")
    data = midiio.parse_smf(edited.read_bytes())
    _expect(data["format"] == 1, "MIDI deveria ser tipo 1")
    _expect(data["time_signature"] == [6, 8], f"assinatura errada: {data['time_signature']}")
    _expect(abs(float(data["tempo_bpm"]) - brief.bpm) < 0.01, "tempo MIDI incorreto")
    expected = (brief.intro_bars + brief.loop_bars) * schemas.quarter_beats_per_bar(brief)
    end_quarters = max(track["end_quarter"] for track in data["tracks_info"])
    _expect(abs(end_quarters - expected) < 0.05, f"End of Track {end_quarters} != {expected} semínimas")
    # One-shot não repete.
    shot = prompts.offline_brief("vitoria one-shot", "nes_8bit")
    shot.intro_bars, shot.loop_bars, shot.loop_type = 0, 4, "one_shot"
    shot_comp, _ = qa.sanitize_composition(compose_offline(shot))
    shot_data = midiio.parse_smf(midiio.write_midi(shot_comp, tmp / "shot.mid").read_bytes())
    shot_quarters = max(track["end_quarter"] for track in shot_data["tracks_info"])
    _expect(abs(shot_quarters - 4 * schemas.quarter_beats_per_bar(shot)) < 0.05, "one-shot repetiu no MIDI")
    # Stem de camada única preserva o nome real.
    layers = [track.layer for track in comp.tracks if track.notes]
    paths = midiio.write_midi_stems(comp, tmp, stem="x")
    _expect(all(path.exists() for path in paths), "stems MIDI não criados")
    _expect(len(paths) == len(set(layers)), "stems MIDI não correspondem às camadas")
    return f"tipo 1, 6/8, EOT, one-shot sem repetição e {len(paths)} stems"


def check_loop_detection(tmp: Path) -> str:
    sr = 22050
    period = 2.4
    total = period * 3
    t = np.arange(int(sr * total), dtype=np.float32) / sr
    phase = np.mod(t, period)
    envelope = np.exp(-6.0 * phase)
    signal = (0.3 * np.sin(2 * math.pi * 220 * t) + 0.2 * np.sin(2 * math.pi * 440 * t)) * envelope
    audio = np.stack([signal, signal], axis=1).astype(np.float32)
    path = tmp / "periodic.wav"
    write_wav(path, audio, sr)
    detection = audio_utils.detect_loop(path, min_seconds=1.0, max_seconds=3.0, max_candidates=6)
    best = detection["best"]
    _expect(best is not None, "detector de loop não devolveu candidato confiável")
    _expect(best["end"] > best["start"], "loop detectado inválido")
    _expect(best.get("length_seconds", 0) > 0.5, "loop detectado curto demais")
    # Janela perto do fim não pode explodir com shapes diferentes.
    t2 = np.arange(int(sr * 2.5), dtype=np.float32) / sr
    tone = (0.3 * np.sin(2 * math.pi * 220 * t2) * np.exp(-9 * t2)).astype(np.float32)
    tone_path = tmp / "tone.wav"
    write_wav(tone_path, np.stack([tone, tone], axis=1), sr)
    candidates = audio_utils.detect_loop(tone_path, min_seconds=1.0, max_seconds=2.0)
    _expect("candidates" in candidates, "detector falhou perto do fim do arquivo")
    # OGG tag math: LOOPLENGTH é contagem.
    return f"candidato start={best['start']} end={best['end']} score={best.get('score')}"


def check_master_and_ogg(tmp: Path) -> str:
    sr = 44100
    t = np.arange(int(sr * 3.0), dtype=np.float32) / sr
    signal = (0.2 * np.sin(2 * math.pi * 330 * t)).astype(np.float32)
    audio = np.stack([signal, signal], axis=1)
    path = tmp / "master_in.wav"
    write_wav(path, audio, sr, loop_start=0, loop_end=len(audio) - 1)
    if not audio_utils.has_ffmpeg():
        # Sem FFmpeg a masterização precisa ao menos normalizar por pico (nunca copiar).
        out = tmp / "fallback.wav"
        info = audio_utils.loudnorm_two_pass(path, out, target_lufs=-16.0, sr=sr)
        peak = float(np.max(np.abs(read_wav(out)[0])))
        _expect(out.exists() and peak <= 0.9, "fallback sem FFmpeg não normalizou por pico")
        _expect(info.get("fallback") == "peak", f"fallback inesperado: {info}")
        return "FFmpeg ausente: fallback de pico verificado"
    measured = audio_utils.measure_loudness_target(path, target_lufs=-16.0)
    _expect(measured.get("available"), f"loudnorm sem estatísticas: {measured.get('reason')}")
    out = tmp / "master_out.wav"
    audio_utils.loudnorm_two_pass(path, out, target_lufs=-16.0, sr=sr)
    _expect(out.exists(), "masterização não gerou WAV")
    ogg = audio_utils.export_ogg(out, tmp / "master.ogg", loop_start=10, loop_length=1000, sr=sr, normalize=False)
    _expect(ogg.get("available"), f"OGG não gerado: {ogg.get('reason')}")
    _expect(ogg.get("loop_tags_ok"), f"tags de loop não validadas: {ogg.get('comments')}")
    measured_audio = audio_utils.measure_audio(read_wav(out)[0], sr, loop_start=10, loop_end=1009)
    _expect(measured_audio["clipping_samples"] == 0, "masterização gerou clipping")
    # Largura espectral não pode depender da duração.
    tones = 0.3 * np.sin(2 * math.pi * 500 * t[: int(sr * 2.0)])
    tones = tones + 0.3 * np.sin(2 * math.pi * 1500 * t[: int(sr * 2.0)])
    one_second = tones[:sr]
    two_seconds = tones
    short = audio_utils.measure_audio(np.stack([one_second, one_second], axis=1), sr)
    long = audio_utils.measure_audio(np.stack([two_seconds, two_seconds], axis=1), sr)
    _expect(abs(short["spectral_bandwidth_hz"] - long["spectral_bandwidth_hz"]) < 80, "largura espectral depende da duração")
    return "loudnorm 2 passadas, OGG com tags, sem clipping e métricas estáveis"


def check_render_files(tmp: Path) -> str:
    brief = prompts.offline_brief("arquivos", "nes_8bit", seed=5)
    brief.intro_bars, brief.loop_bars = 1, 2
    blueprint, _ = qa.sanitize_composition(compose_offline(brief))
    run_dir = tmp / "run"
    options = RunOptions(offline=True, stems=True, sr=22050, out_dir=run_dir)
    result = render_to_files(blueprint, options, run_dir)
    _expect(Path(result["primary_wav"]).exists(), "WAV final não criado")
    _expect(Path(result["midi"]).exists(), "MIDI não criado")
    loop = result["loop"]
    _expect(loop.get("start_samples") is not None, "metadados de loop ausentes")
    _expect((run_dir / result["files"]["reference"]).exists(), "referência pré-master ausente")
    # Stems em disco somam a referência.
    stems = result["files"].get("stems") or {}
    _expect(stems, "stems não foram gravados")
    total = None
    for name in stems.values():
        audio = read_wav(run_dir / name)[0]
        total = audio if total is None else total + audio
    reference = read_wav(run_dir / result["files"]["reference"])[0]
    error_lsb = float(np.max(np.abs(total - reference))) * 32768
    _expect(error_lsb <= 2 * (len(stems) + 1), f"stems somam {error_lsb:.1f} LSB de erro")
    _expect(loop_seconds(result["primary_wav"]).get("loop_length_samples") == loop.get("length_samples"), "loop WAV diverge")
    midi_data = midiio.parse_smf(Path(result["midi"]).read_bytes())
    _expect(midi_data["time_signature"] == [brief.beats_per_bar, brief.beat_unit], "MIDI com métrica errada")
    if audio_utils.has_ffmpeg():
        _expect(result.get("ogg") and Path(result["ogg"]).exists(), "OGG não criado")
        _expect(result.get("ogg_tags_match"), "tags do OGG divergem")
    export = engines.export_engine(
        run_dir,
        "godot",
        files={"wav": result["files"]["wav"], "ogg": result["files"].get("ogg"), "stems": stems},
        manifest={"slug": result["slug"], "title": brief.title, "loop": result["loop"]},
    )
    _expect(Path(export["directory"]).exists(), "export Godot não criou pasta")
    _expect(export["status"] in ("ok", "partial"), f"export com status {export['status']}")
    return "WAV/MIDI/OGG/stems, soma da referência e export Godot"


def check_package_resources() -> str:
    library = resources.prompt_library()
    _expect(len(library) == 18, f"biblioteca de prompts deveria ter 18 entradas, tem {len(library)}")
    templates = resources.list_relatives("engine-templates", "*.md")
    _expect(len(templates) == 4, f"templates de engine: {templates}")
    blueprints = resources.blueprint_examples()
    _expect(len(blueprints) >= 3, f"blueprints empacotados: {blueprints}")
    for item in library:
        for key in ("symbolic_prompt", "title", "style", "beat_unit", "loop_type", "intro_bars", "loop_bars"):
            _expect(key in item, f"prompt {item.get('id')} sem {key}")
    ids = {item["id"] for item in library}
    _expect("tema-principal-concept-art" in ids, "prompt de concept art ausente")
    return f"18 prompts, 4 templates, {len(blueprints)} blueprints empacotados"


def check_catalog_static() -> str:
    table = catalog.role_table(offline=True)
    _expect(len(table) == 7, f"esperados 7 papéis, vieram {len(table)}")
    for entry in table:
        _expect(entry["chosen"], f"papel sem modelo: {entry['role']}")
        _expect(entry["chosen"] in catalog.ROLE_MODELS[entry["role"]], f"modelo fora da cadeia: {entry['role']}")
    neural = catalog.model_billing("google/lyria-3-pro-preview")
    _expect(neural["kind"] == "per_request" and neural["usd"] == 0.08, "Lyria cobrada como token")
    sonnet = catalog.model_billing("anthropic/claude-sonnet-5.5")
    _expect(sonnet["kind"] == "per_token", "Sonnet deveria cobrar por token")
    critic = catalog.resolve_role("critic", offline=True)
    _expect(critic["chosen_status"] in ("unknown", "capable"), "crítico estático inválido")
    return "7 papéis + Lyria por geração e Sonnet por token"


def check_prompt_library() -> str:
    library = prompts.load_prompt_library()
    _expect(len(library) >= 18, f"biblioteca curta: {len(library)}")
    styles = {item.get("style") for item in library}
    _expect(len(styles) >= 4, "biblioteca sem variedade de estilos")
    concept = next(item for item in library if item["id"] == "tema-principal-concept-art")
    _expect("2 minutos" not in concept["symbolic_prompt"], "prompt ainda promete 2 minutos com 48 compassos")
    village = next(item for item in library if item["id"] == "vila-camadas-16bit")
    _expect("passagens lídias" not in village["symbolic_prompt"], "prompt promete ponte modal não representável")
    return f"{len(library)} prompts carregados de {resources.data_root()}"


def check_number_math() -> str:
    # Em 96 BPM e 3/4, 48 compassos duram 90 s; 64 compassos duram 120 s.
    forty_eight = 48 * 3 * 60.0 / 96.0
    sixty_four = 64 * 3 * 60.0 / 96.0
    _expect(abs(forty_eight - 90.0) < 1e-9, "aritmética do tema de 90 s errada")
    _expect(abs(sixty_four - 120.0) < 1e-9, "aritmética do tema de 2 min errada")
    # 6/8 a 120 BPM: 4 compassos = 12 semínimas = 6 s.
    brief = schemas.MusicalBrief(title="x", style="snes_16bit", bpm=120, beats_per_bar=6, beat_unit=8)
    seconds = 4 * schemas.quarter_beats_per_bar(brief) * 60.0 / 120.0
    _expect(abs(seconds - 6.0) < 1e-9, "6/8 não dura 6 s")
    return "48 compassos=90 s, 64=120 s e 6/8 a 120 BPM=6 s"


def check_api_plumbing() -> str:
    _expect(detect_audio_format(b"ID3\x03\x00") == "mp3", "detecção MP3 falhou")
    _expect(detect_audio_format(b"RIFF\x00\x00\x00\x00WAVE") == "wav", "detecção WAV falhou")
    _expect(detect_audio_format(b"OggS\x00") == "ogg", "detecção OGG falhou")
    _expect(detect_audio_format(b"fLaC\x00") == "flac", "detecção FLAC falhou")
    _expect(detect_audio_format(b"\x00\x01\x02\x03") == "unknown", "bytes desconhecidos não podem virar PCM16")
    _expect(detect_image_format(b"\x89PNG\r\n\x1a\n") == "png", "PNG não detectado")
    _expect(detect_image_format(b"nope") is None, "imagem inválida aceita")
    key = "sk-or-v1-" + "a" * 64
    masked = mask_secret(key)
    _expect(key not in masked and masked.startswith("sk-or-v1-"), "mascaramento de chave falhou")
    resolution = resolve_api_key(validate=False)
    if resolution.ok:
        _expect("key" not in resolution.info.to_public(), "objeto público não deveria conter a chave")
    # Orçamento: teto zero e custo desconhecido não podem enviar POST.
    client = OpenRouterClient(key_info=KeyInfo(key="sk-or-v1-" + "b" * 64), dry_run=True)
    client.budget_usd = 0.0
    try:
        client.check_budget(0.04)
        raise CheckFailure("teto zero deveria bloquear")
    except BudgetError:
        pass
    usage = client.usage
    usage.add({}, estimated_cost=0.04)
    _expect(usage.calls == 1 and usage.cost_usd == 0.0 and usage.unverified_calls == 1, "custo desconhecido virou zero")
    redacted = client.redact("Authorization: Bearer " + key + " e " + "A" * 300)
    _expect(key not in redacted and "A" * 300 not in redacted, "redaction deixou segredo")
    return "magic bytes, imagem, mascaramento, redaction e orçamento pré-POST"


def check_paths() -> str:
    from . import SKILL_ROOT, config_dir

    data = resources.data_root()
    _expect(data.is_dir(), "recurso empacotado ausente")
    state = ensure_state_dir_for_test()
    probe = state / ".write-probe"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)
    docs = (SKILL_ROOT / "SKILL.md").is_file()
    return f"data={data} state={state} config={config_dir()} docs={'ok' if docs else 'instalado'}"


def ensure_state_dir_for_test() -> Path:
    from . import ensure_state_dir

    return ensure_state_dir()


def check_repo_secrets() -> str:
    """Varre o repositório (ou o pacote instalado) por chaves em claro."""
    key_pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{40,}")
    root = resources.repository_root()
    scope = "repositório" if root is not None else "pacote instalado"
    base = root if root is not None else resources.installed_package_root()
    skip_dirs = {".git", "output", "_probe", "tests", "__pycache__", "node_modules", ".venv", ".mypy_cache", ".ruff_cache"}
    exts = {".py", ".md", ".json", ".toml", ".yaml", ".yml", ".txt", ".sh", ".ps1", ".env"}
    offenders: list[str] = []
    scanned = 0
    for path in base.rglob("*"):
        if not path.is_file() or path.name == "guide.md":
            continue
        if skip_dirs & set(path.parts):
            continue
        if path.suffix.lower() not in exts and path.name not in (".env", ".env.example"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        if key_pattern.search(text):
            offenders.append(str(path.relative_to(base)))
    if offenders:
        raise CheckFailure(f"possível chave OpenRouter versionada: {offenders}")
    _expect(scanned > 5, f"varredura de segredos não cobriu arquivos suficientes ({scanned})")
    return f"{scanned} arquivos varridos ({scope}), nenhuma chave OpenRouter em claro"


# ---------------------------------------------------------------------------
# Checks live (rede)
# ---------------------------------------------------------------------------


def _live_client(budget_usd: float | None) -> OpenRouterClient:
    resolution = resolve_api_key(validate=True)
    _expect(resolution.ok, f"sem chave válida: {resolution.problem}")
    return OpenRouterClient(key_info=resolution.info, timeout=240, budget_usd=budget_usd)


def check_live_key(client: OpenRouterClient) -> str:
    info = client.key_info()
    _expect(isinstance(info, dict), "resposta de /key não é objeto")
    _expect("is_free_tier" in info or "usage" in info, "resposta de /key sem tier/usage")
    usage = info.get("usage")
    usage_value = usage.get("total") if isinstance(usage, dict) else usage
    return f"chave válida (tier free={info.get('is_free_tier')}, uso=US$ {float(usage_value or 0):.2f})"


def check_live_models(client: OpenRouterClient) -> str:
    models = catalog.fetch_catalog(client, force=True)
    _expect(len(models) > 100, f"catálogo suspeitosamente pequeno: {len(models)}")
    by_id = {model["id"] for model in models}
    missing = [slug for slug in catalog.ROLE_MODELS["director"][:1] + catalog.ROLE_MODELS["neural"][:1] if slug not in by_id]
    _expect(not missing, f"slugs ausentes do catálogo live: {missing}")
    return f"{len(models)} modelos no catálogo live"


def check_live_structured(client: OpenRouterClient) -> str:
    resolved = catalog.resolve_role("budget", client=client)
    model = resolved["chosen"]
    _expect(model, "sem modelo económico disponível")
    brief = schemas.require_brief(
        {
            "title": "Menu live",
            "style": "snes_16bit",
            "bpm": 96,
            "beats_per_bar": 4,
            "beat_unit": 4,
            "intro_bars": 2,
            "loop_bars": 4,
            "root_midi_pc": 0,
            "mode": "lydian",
            "chord_progression": ["I", "V"],
            "leitmotif_intervals": [0, 4, 7, 12],
            "arrangement_notes": "teste",
            "loop_type": "loop",
            "adaptive_layers": ["exploration"],
        }
    )
    data, meta = client.chat_structured(
        model,
        [
            {"role": "system", "content": "Responda apenas JSON conforme o schema."},
            {"role": "user", "content": "Devolva exatamente o brief aprovado a seguir, sem alterar:\n" + brief.model_dump_json()},
        ],
        BRIEF_SCHEMA,
        "MusicalBrief",
        max_tokens=1200,
        validator=_live_brief_validator,
    )
    _expect(isinstance(data, dict), "structured output vazio")
    return f"{model} devolveu JSON válido (custo conhecido={meta.get('cost_known')})"


def _live_brief_validator(data: dict[str, Any]) -> dict[str, Any]:
    schemas.require_brief(data)
    return data


def check_live_neural(client: OpenRouterClient, out_dir: Path) -> str:
    result = client.generate_music(
        "Short looping 8-bit NES boss battle theme, 150 BPM, urgent arpeggios, no vocals",
        "google/lyria-3-clip-preview",
        out_dir / "lyria_test",
        max_retries=2,
    )
    path = Path(result["path"])
    _expect(path.exists() and path.stat().st_size > 1000, "arquivo de áudio do Lyria inválido")
    _expect(result.get("format") in ("mp3", "wav", "ogg", "flac"), f"formato inesperado: {result.get('format')}")
    if audio_utils.has_ffmpeg() and path.suffix.lower() != ".wav":
        converted = audio_utils.convert_to_wav(path, out_dir / "lyria_test.wav")
        path = converted
    if path.suffix.lower() == ".wav":
        loop = audio_utils.detect_loop(path, min_seconds=5.0, max_seconds=20.0, max_candidates=4)
        detail = f"loop melhor candidato {loop['best'].get('length_seconds') if loop.get('best') else None} s"
    else:
        detail = "sem WAV para detectar loop"
    return f"Lyria gerou {result['format']} ({result['bytes']} bytes); {detail}"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


_OFFLINE_CHECKS: list[tuple[str, Callable[..., str], bool]] = [
    ("schemas", check_schemas, False),
    ("qa", check_scales_and_qa, False),
    ("offline-composer", check_offline_composer, False),
    ("dsp", check_dsp_render, False),
    ("wav-smpl-cue", check_wav_smpl_cue, True),
    ("midi", check_midi, True),
    ("loop-detection", check_loop_detection, True),
    ("master-ogg", check_master_and_ogg, True),
    ("render-files", check_render_files, True),
    ("package-resources", check_package_resources, False),
    ("catalog", check_catalog_static, False),
    ("prompt-library", check_prompt_library, False),
    ("number-math", check_number_math, False),
    ("api-plumbing", check_api_plumbing, False),
    ("secrets-scan", check_repo_secrets, False),
    ("paths", check_paths, False),
]


def run_selftest(
    *,
    offline: bool = False,
    live_key: bool = False,
    live_structure: bool = False,
    live_neural: bool = False,
    budget_usd: float | None = None,
    verbose: bool = False,
) -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []

    def record(name: str, status: str, detail: str, seconds: float) -> None:
        checks.append({"name": name, "status": status, "ok": status == "pass", "detail": detail, "seconds": round(seconds, 3)})
        if verbose:
            print(f"[selftest] {status.upper()} {name}: {detail}", file=sys.stderr)

    with tempfile.TemporaryDirectory(prefix="music-agent-selftest-") as temporary:
        tmp = Path(temporary)
        for name, function, needs_tmp in _OFFLINE_CHECKS:
            check_started = time.time()
            try:
                detail = function(tmp) if needs_tmp else function()
                record(name, "pass", detail, time.time() - check_started)
            except Exception as exc:  # noqa: BLE001
                record(name, "fail", f"{type(exc).__name__}: {exc}", time.time() - check_started)

        if offline and (live_key or live_structure or live_neural):
            record("live", "fail", "--offline não pode combinar com testes live", 0.0)
        elif live_key or live_structure or live_neural:
            live_started = time.time()
            try:
                client = _live_client(budget_usd)
            except Exception as exc:  # noqa: BLE001
                record("live", "fail", f"{type(exc).__name__}: {exc}", time.time() - live_started)
            else:
                try:
                    if live_key:
                        detail = check_live_key(client)
                        record("live-key", "pass", detail, time.time() - live_started)
                    else:
                        record("live-key", "skip", "não solicitado", 0.0)
                    if live_structure:
                        try:
                            record("live-models", "pass", check_live_models(client), time.time() - live_started)
                        except Exception as exc:  # noqa: BLE001
                            record("live-models", "fail", f"{type(exc).__name__}: {exc}", time.time() - live_started)
                        try:
                            record("live-structured", "pass", check_live_structured(client), time.time() - live_started)
                        except Exception as exc:  # noqa: BLE001
                            record("live-structured", "fail", f"{type(exc).__name__}: {exc}", time.time() - live_started)
                    else:
                        record("live-models", "skip", "não solicitado", 0.0)
                        record("live-structured", "skip", "não solicitado", 0.0)
                    if live_neural:
                        try:
                            record("live-neural", "pass", check_live_neural(client, tmp), time.time() - live_started)
                        except Exception as exc:  # noqa: BLE001
                            record("live-neural", "fail", f"{type(exc).__name__}: {exc}", time.time() - live_started)
                    else:
                        record("live-neural", "skip", "não solicitado", 0.0)
                finally:
                    if client.usage.calls:
                        try:
                            from .pipeline import append_usage

                            append_usage(
                                {
                                    "run_id": "selftest",
                                    "slug": "selftest",
                                    "mode": "live",
                                    "status": "selftest",
                                    "usage": client.usage.to_dict(),
                                }
                            )
                        except Exception:
                            # ledger do autoteste é best-effort
                            pass
    failed = [check for check in checks if check["status"] == "fail"]
    return (not failed, checks)


def run_selftest_dict(**kwargs: Any) -> dict[str, Any]:
    """Variante compatível para scripts que esperam um objeto único."""
    ok, checks = run_selftest(**kwargs)
    return {
        "ok": ok,
        "version": __version__,
        "checks": checks,
        "passed": sum(1 for check in checks if check["status"] == "pass"),
        "failed": sum(1 for check in checks if check["status"] == "fail"),
        "skipped": sum(1 for check in checks if check["status"] == "skip"),
    }


__all__ = [
    "CheckFailure",
    "run_selftest",
    "run_selftest_dict",
]
