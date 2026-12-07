"""Exportação pronta para game engines (Godot 4, Unity, RPG Maker, Unreal).

Cada engine lê o loop de forma diferente; o export copia os arquivos certos e
gera um README de importação com os números exatos (amostras e segundos) para
que ninguém deixe a opção errada na tela de import.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from . import ASSETS_DIR
from .wavio import loop_seconds, read_wav

ENGINES = ("godot", "unity", "rpgmaker", "unreal")

ENGINE_LABELS = {
    "godot": "Godot 4",
    "unity": "Unity",
    "rpgmaker": "RPG Maker MV/MZ",
    "unreal": "Unreal Engine 5 (MetaSounds)",
}


def _template(engine: str) -> str:
    path = Path(ASSETS_DIR) / "engine-templates" / f"{engine}.md"
    if path.exists():
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""
    return ""


def _builtin_notes(engine: str) -> str:
    notes = {
        "godot": (
            "# Godot 4\n\n"
            "1. Copie o WAV/OGG para o projeto.\n"
            "2. No WAV, mantenha **Loop Mode = Detect From WAV** (o chunk `smpl` já vem gravado).\n"
            "3. No OGG, marque **Loop** no Import dock e preencha **Loop Offset** com o valor em "
            "segundos do `loop.json`; depois **Reimport**.\n"
            "4. Em GDScript use `$Music.play()` com `AudioStreamPlayer` e `finished` para one-shots."
        ),
        "unity": (
            "# Unity\n\n"
            "1. Selecione o WAV no Project window.\n"
            "2. **Compression Format = PCM** (ou **Decompress On Load**); Vorbis re-codifica e "
            "desloca o loop.\n"
            "3. O loop do chunk `smpl` é aplicado automaticamente ao clicar Play.\n"
            "4. Para crossfade de camadas, agende dois `AudioSource` com `PlayScheduled`."
        ),
        "rpgmaker": (
            "# RPG Maker MV/MZ\n\n"
            "1. Copie o OGG para `audio/bgm/` — o engine lê `LOOPSTART`/`LOOPLENGTH` nativamente.\n"
            "2. Vinhetas one-shot vão para `audio/me/` (sem tags de loop).\n"
            "3. Não converta para MP3: o padding quebra a emenda."
        ),
        "unreal": (
            "# Unreal Engine 5\n\n"
            "1. Importe o WAV; os **cue markers** `LOOP_START`/`LOOP_END` viram loop points.\n"
            "2. O Unreal ignora `smpl` e `LOOPSTART`: use o WAV com cue markers (já incluído).\n"
            "3. No MetaSound, use `Trigger`/`Loop` e o marker para a grade rítmica."
        ),
    }
    return notes.get(engine, "")


def export_engine(
    run_dir: str | Path,
    engine: str,
    *,
    out_dir: str | Path | None = None,
    stem_name: str = "",
) -> dict[str, Any]:
    """Cria a pasta de importação de uma engine a partir de uma execução."""
    run = Path(run_dir)
    if not run.exists():
        raise FileNotFoundError(f"diretório de execução não encontrado: {run}")
    key = engine.strip().lower()
    if key == "all":
        results = [export_engine(run, item, out_dir=out_dir, stem_name=stem_name) for item in ENGINES]
        return {"engine": "all", "exported": results}
    if key not in ENGINES:
        raise ValueError(f"engine desconhecida: {engine} (use {', '.join(ENGINES)}, all)")

    manifest_path = run / "run.json"
    manifest: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
    name = stem_name or str(manifest.get("slug") or run.name)
    target_root = Path(out_dir) if out_dir else run / "export"
    target = target_root / key
    target.mkdir(parents=True, exist_ok=True)

    wav = next(iter(sorted(run.glob("*.wav"))), None)
    ogg = next(iter(sorted(run.glob("*.ogg"))), None)
    if wav is None:
        raise FileNotFoundError("nenhum WAV no diretório de execução (rode render/master antes)")
    try:
        read_wav(wav)  # falha cedo se o arquivo não for um RIFF/WAVE válido
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"WAV inválido em {wav.name}: {exc}") from exc
    if ogg is None and shutil.which("ffmpeg") and wav:
        ogg = run / (wav.stem + ".ogg")

    warnings: list[str] = []
    if ogg is None or not Path(ogg).exists():
        if key in ("godot", "rpgmaker"):
            warnings.append(
                f"{ENGINE_LABELS[key]}: OGG ausente (one_shot sem loop ou FFmpeg indisponível); "
                "use o WAV com smpl ou gere o OGG com 'master --wav ...'."
            )

    loop_info: dict[str, Any] = {}
    try:
        loop_info = loop_seconds(wav)
    except Exception:  # noqa: BLE001 - metadados são informativos
        loop_info = {}

    copied: list[str] = []
    engines_need = {
        "godot": [wav, ogg],
        "unity": [wav],
        "rpgmaker": [ogg],
        "unreal": [wav],
    }
    for source in engines_need[key]:
        if source is None or not source.exists():
            continue
        if key == "rpgmaker":
            destination = target / "audio" / "bgm" / f"{name}.ogg"
        else:
            destination = target / source.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied.append(str(destination))

    notes = _template(key) or _builtin_notes(key)
    readme = target / "README-IMPORT.md"
    readme.write_text(notes, encoding="utf-8")

    metadata = {
        "engine": key,
        "engine_label": ENGINE_LABELS[key],
        "run": str(run.resolve()),
        "title": manifest.get("title"),
        "slug": name,
        "audio": copied,
        "loop": loop_info,
        "loop_start_seconds": loop_info.get("loop_start_seconds"),
        "loop_length_seconds": loop_info.get("loop_length_seconds"),
        "loop_start_samples": loop_info.get("loop_start_samples"),
        "loop_length_samples": loop_info.get("loop_length_samples"),
        "rpgmaker": {
            "loopstart": loop_info.get("rpgmaker_loopstart"),
            "looplength": loop_info.get("rpgmaker_looplength"),
        },
    }
    (target / "loop.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "engine": key,
        "engine_label": ENGINE_LABELS[key],
        "directory": str(target),
        "files": copied + [str(readme), str(target / "loop.json")],
        "loop": loop_info,
        "warnings": warnings,
    }


def inspect_audio(path: str | Path) -> dict[str, Any]:
    """Resumo de um arquivo para o relatório de exportação."""
    audio, sr, info = read_wav(path)
    return {
        "path": str(path),
        "sample_rate": sr,
        "duration": info.get("duration"),
        "channels": info.get("channels"),
        "smpl": info.get("smpl"),
        "cue_points": info.get("cue_points"),
        "peak": round(float(abs(audio).max()), 4) if audio.size else 0.0,
    }
