"""Exportação pronta para game engines (Godot 4, Unity, RPG Maker, Unreal).

Cada pacote é construído a partir do **inventário da execução atual**
(``run.json``/arquivos passados pelo pipeline), nunca por glob de diretório. Isso
evita o bug clássico de exportar a música anterior quando duas execuções
compartilham a pasta.

Estados de saída são explícitos por engine: ``ok``, ``partial`` (entregou o que
dá, mas falta áudio/ formato) ou ``failed`` (nada utilizável). A CLI decide o
exit code a partir deles.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from .audio import export_ogg, has_ffmpeg, read_vorbis_comments
from .resources import engine_template
from .schemas import slugify
from .wavio import WavError, loop_seconds, read_metadata, read_wav

ENGINES = ("godot", "unity", "rpgmaker", "unreal")

ENGINE_LABELS = {
    "godot": "Godot 4",
    "unity": "Unity",
    "rpgmaker": "RPG Maker MV/MZ",
    "unreal": "Unreal Engine 5 (MetaSounds)",
}

_ENGINE_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "godot": {"wav": True, "ogg": False, "loop_ogg": True},
    "unity": {"wav": True, "ogg": False, "loop_ogg": False},
    "rpgmaker": {"wav": False, "ogg": True, "loop_ogg": True},
    "unreal": {"wav": True, "ogg": False, "loop_ogg": False},
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_name(value: str, fallback: str = "tema") -> str:
    name = slugify(value or fallback)
    return name or fallback


def _load_manifest(run: Path) -> dict[str, Any]:
    path = run / "run.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"run.json ausente em {run}; o export exige um manifesto de execução "
            "(não escolha arquivos por glob)"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"run.json inválido: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("run.json não é um objeto")
    return data


def _resolve_inside(base: Path, candidate: str | Path) -> Path:
    path = Path(candidate)
    if not path.is_absolute():
        path = base / path
    resolved = path.resolve()
    base_resolved = base.resolve()
    if base_resolved != resolved and base_resolved not in resolved.parents:
        raise ValueError(f"caminho fora da execução: {candidate}")
    return resolved


def _inventory(run: Path, manifest: dict[str, Any], explicit: dict[str, Any] | None) -> dict[str, Any]:
    files = explicit or manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("run.json sem mapa 'files'; não é possível escolher o áudio correto")
    wav_value = files.get("wav")
    if not wav_value:
        raise ValueError("run.json.files.wav ausente (renderize antes de exportar)")
    wav = _resolve_inside(run, wav_value)
    if not wav.is_file():
        raise FileNotFoundError(f"WAV do manifesto não existe: {wav}")
    ogg_value = files.get("ogg")
    ogg = _resolve_inside(run, ogg_value) if ogg_value else None
    if ogg is not None and not ogg.is_file():
        ogg = None
    stems: dict[str, Path] = {}
    for layer, value in (files.get("stems") or {}).items():
        if not value:
            continue
        candidate = _resolve_inside(run, value)
        if candidate.is_file():
            stems[str(layer)] = candidate
    return {"wav": wav, "ogg": ogg, "stems": stems}


def _loop_from_manifest(manifest: dict[str, Any], wav: Path) -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        info = loop_seconds(wav)
    except (WavError, OSError):
        info = {}
    loop_meta = manifest.get("loop") if isinstance(manifest.get("loop"), dict) else {}
    loop_type = str(loop_meta.get("loop_type") or ("loop" if info.get("has_loop") else "one_shot"))
    if info.get("has_loop") and loop_type == "loop":
        for key in ("loop_start_samples", "loop_end_samples", "loop_length_samples"):
            if loop_meta.get(key) is not None and int(loop_meta[key]) != int(info[key]):
                info.setdefault("warnings", []).append(
                    f"manifesto e WAV divergem em {key}: {loop_meta[key]} != {info[key]}"
                )
    info["loop_type"] = loop_type
    return info


def _append_import_data(notes: str, data: dict[str, Any]) -> str:
    rows = [
        ("Arquivo principal", Path(data["audio"][0]).name if data.get("audio") else "—"),
        ("Sample rate", f"{data['sample_rate']} Hz"),
        ("Frames", str(data.get("frames"))),
        ("Duração", f"{data.get('duration_seconds')} s"),
        ("Tipo", "loop" if data.get("loop_type") == "loop" else "one-shot"),
    ]
    if data.get("loop_type") == "loop":
        rows += [
            ("Loop start (amostras)", str(data.get("loop_start_samples"))),
            ("Loop length (amostras)", str(data.get("loop_length_samples"))),
            ("Loop start (s)", str(data.get("loop_start_seconds"))),
            ("Loop length (s)", str(data.get("loop_length_seconds"))),
        ]
    table = "\n".join(f"| {label} | {value} |" for label, value in rows)
    return (
        notes.rstrip()
        + "\n\n## Dados desta faixa (gerado pelo export)\n\n"
        + "| Campo | Valor |\n|---|---|\n"
        + table
        + "\n\nEstado do pacote: **"
        + str(data.get("status"))
        + "**"
        + (f"\n\nAvisos: {', '.join(data['warnings'])}" if data.get("warnings") else "")
        + "\n"
    )


def _copy(source: Path, destination: Path) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if destination.stat().st_size != source.stat().st_size:
        raise OSError(f"cópia incompleta de {source.name}")
    return str(destination)


def _encode_untagged_ogg(wav: Path, out_ogg: Path, sr: int) -> Path | None:
    """Codifica um one-shot sem LOOPSTART/LOOPLENGTH (RPG Maker usa audio/me)."""
    if not has_ffmpeg():
        return None
    result = export_ogg(
        wav,
        out_ogg,
        loop_start=None,
        loop_length=None,
        sr=int(sr),
        normalize=False,
    )
    return Path(out_ogg) if result.get("available") and out_ogg.is_file() else None


def export_engine(
    run_dir: str | Path,
    engine: str,
    *,
    out_dir: str | Path | None = None,
    stem_name: str = "",
    files: dict[str, Any] | None = None,
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Cria a pasta de importação de uma engine a partir da execução atual."""
    run = Path(run_dir)
    if not run.is_dir():
        raise FileNotFoundError(f"diretório de execução não encontrado: {run}")
    key = engine.strip().lower()
    if key == "all":
        results = [
            export_engine(run, item, out_dir=out_dir, stem_name=stem_name, files=files, manifest=manifest)
            for item in ENGINES
        ]
        statuses = [result["status"] for result in results]
        overall = "failed" if any(status == "failed" for status in statuses) else (
            "partial" if any(status == "partial" for status in statuses) else "ok"
        )
        return {
            "engine": "all",
            "status": overall,
            "exported": results,
            "warnings": [warning for result in results for warning in result.get("warnings", [])],
        }
    if key not in ENGINES:
        raise ValueError(f"engine desconhecida: {engine} (use {', '.join(ENGINES)}, all)")

    manifest = dict(manifest or _load_manifest(run))
    inventory = _inventory(run, manifest, files)
    wav = inventory["wav"]
    try:
        audio, sr, wav_info = read_wav(wav)
        read_metadata(wav)
    except (WavError, OSError) as exc:
        raise ValueError(f"WAV inválido em {wav.name}: {exc}") from exc
    loop_info = _loop_from_manifest(manifest, wav)
    loop_type = loop_info.get("loop_type", "one_shot")
    slug_value = stem_name or str(manifest.get("slug") or wav.stem)
    name = _safe_name(slug_value)
    target_root = Path(out_dir) if out_dir else run / "export"
    target = target_root / key
    target.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    copied: list[str] = []
    missing: list[str] = []
    stem_copies: dict[str, str] = {}

    if inventory["stems"]:
        for layer, source in sorted(inventory["stems"].items()):
            destination = target / "stems" / f"{name}_{_safe_name(layer)}.wav"
            stem_copies[layer] = _copy(source, destination)
            copied.append(stem_copies[layer])

    if key == "rpgmaker":
        if loop_type == "loop":
            if inventory["ogg"] is not None:
                destination = target / "audio" / "bgm" / f"{name}.ogg"
                copied.append(_copy(inventory["ogg"], destination))
                tags = read_vorbis_comments(destination)
                if tags.get("LOOPSTART") is None or tags.get("LOOPLENGTH") is None:
                    missing.append("tags LOOPSTART/LOOPLENGTH no OGG de BGM")
                    warnings.append("OGG sem LOOPSTART/LOOPLENGTH: o RPG Maker não vai repetir o loop")
            else:
                missing.append("OGG com tags de loop para audio/bgm")
                warnings.append(
                    "loop sem OGG: rode 'master' com FFmpeg ou copie o WAV e ajuste o loop manualmente"
                )
        else:
            encoded = _encode_untagged_ogg(wav, target / "audio" / "me" / f"{name}.ogg", sr)
            if encoded is not None:
                copied.append(str(encoded))
                if read_vorbis_comments(encoded).get("LOOPSTART") is not None:
                    warnings.append("OGG de one-shot recebeu LOOPSTART indevido")
            else:
                destination = target / "audio" / "me" / f"{name}.wav"
                copied.append(_copy(wav, destination))
                warnings.append(
                    "sem FFmpeg: one-shot entregue como WAV em audio/me; converta para OGG para distribuir"
                )
    else:
        destination = target / f"{name}.wav"
        copied.append(_copy(wav, destination))
        if inventory["ogg"] is not None and key == "godot":
            copied.append(_copy(inventory["ogg"], target / f"{name}.ogg"))
        elif key == "godot" and loop_type == "loop":
            missing.append("OGG para o import dock do Godot")
            warnings.append(
                "loop sem OGG: no Godot importe o WAV e mantenha Loop Mode='Detect From WAV' (smpl presente)"
            )
        if key == "unreal" and loop_type == "loop":
            if not loop_info.get("has_loop"):
                warnings.append("Unreal: WAV sem smpl; confirme os cue markers LOOP_START/LOOP_END")
            if not any(cue.get("label") == "LOOP_START" for cue in (wav_info.get("cue_points") or [])):
                warnings.append("Unreal: cue markers ausentes neste WAV; o loop não será importado")

    status = "failed" if missing and not copied else ("partial" if missing else "ok")
    template = ""
    try:
        template = engine_template(key)
    except Exception:
        template = ""
    data = {
        "engine": key,
        "engine_label": ENGINE_LABELS[key],
        "status": status,
        "slug": name,
        "title": manifest.get("title"),
        "run": str(run.resolve()),
        "audio": copied,
        "stems": stem_copies,
        "sample_rate": int(sr),
        "channels": int(wav_info.get("channels", 2)),
        "bits": int(wav_info.get("bits", 16)),
        "frames": int(wav_info.get("frames", len(audio))),
        "duration_seconds": float(wav_info.get("duration", 0.0)),
        "loop_type": loop_type,
        "loop": loop_info,
        "loop_start_samples": loop_info.get("loop_start_samples"),
        "loop_end_samples": loop_info.get("loop_end_samples"),
        "loop_length_samples": loop_info.get("loop_length_samples"),
        "loop_start_seconds": loop_info.get("loop_start_seconds"),
        "loop_length_seconds": loop_info.get("loop_length_seconds"),
        "rpgmaker": {
            "loopstart": loop_info.get("rpgmaker_loopstart"),
            "looplength": loop_info.get("rpgmaker_looplength"),
        },
        "missing": missing,
        "warnings": warnings,
        "sha256": {Path(path).name: _sha256(Path(path)) for path in copied},
        "manifest": str((run / "run.json").resolve()),
    }
    notes = _append_import_data(template, data)
    readme = target / "README-IMPORT.md"
    readme.write_text(notes, encoding="utf-8")
    (target / "loop.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    data["directory"] = str(target)
    data["files"] = copied + [str(readme), str(target / "loop.json")]
    return data


def inspect_audio(path: str | Path) -> dict[str, Any]:
    """Resumo de um arquivo para o relatório de exportação."""
    audio, sr, info = read_wav(path)
    return {
        "path": str(path),
        "sample_rate": sr,
        "duration": info.get("duration"),
        "channels": info.get("channels"),
        "bits": info.get("bits"),
        "frames": info.get("frames"),
        "smpl": info.get("smpl"),
        "cue_points": info.get("cue_points"),
        "peak": round(float(abs(audio).max()), 4) if audio.size else 0.0,
    }


def engine_requirements(engine: str) -> dict[str, Any]:
    return dict(_ENGINE_REQUIREMENTS.get(engine.strip().lower(), {}))


__all__ = [
    "ENGINES",
    "ENGINE_LABELS",
    "engine_requirements",
    "export_engine",
    "inspect_audio",
]
