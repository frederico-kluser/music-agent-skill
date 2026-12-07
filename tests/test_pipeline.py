"""Pipeline offline, orçamento, revisão por crítica e identidade de execução."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from _util import TempDirTestCase
from music_agent import catalog, engines, pipeline, qa, schemas
from music_agent.compose_offline import compose_offline
from music_agent.openrouter import AuthError, BudgetError, NotFoundError, Usage
from music_agent.prompts import offline_brief
from music_agent.wavio import data_sha256, read_wav


class TestOfflineTheme(TempDirTestCase):
    def test_theme_end_to_end_review_status(self) -> None:
        out = self.tmp / "run"
        options = pipeline.RunOptions(offline=True, stems=True, sr=8000, out_dir=out, seed=3)
        manifest = pipeline.theme("vila calma em re dorico, 4/4, 100 bpm, SNES", options)
        self.assertEqual(manifest["status"], "review")
        self.assertTrue((out / "run.json").exists())
        for key in ("wav", "raw_wav", "midi", "reference", "ogg"):
            value = manifest["files"].get(key)
            if value:
                self.assertTrue((out / value).exists(), key)
        self.assertGreaterEqual(len(manifest["files"]["stems"]), 2)
        self.assertEqual(manifest["loop"]["inclusive_end"], True)
        self.assertEqual(manifest["mode"], "offline")
        self.assertIsNone(manifest["models"]["director"]["effective"])
        self.assertEqual(manifest["usage"]["calls"], 0)
        self.assertTrue((out / "README.md").exists())
        self.assertTrue(manifest["artifacts"])

    def test_stems_recompose_pre_master_in_files(self) -> None:
        out = self.tmp / "stems"
        options = pipeline.RunOptions(offline=True, stems=True, sr=8000, out_dir=out, seed=2)
        manifest = pipeline.theme("tema orquestral epico", options)
        stems = manifest["files"]["stems"]
        self.assertGreaterEqual(len(stems), 2)
        total = None
        for name in stems.values():
            audio = read_wav(out / name)[0]
            total = audio if total is None else total + audio
        reference = read_wav(out / manifest["files"]["reference"])[0]
        error_lsb = float(np.max(np.abs(total - reference))) * 32768
        self.assertLessEqual(error_lsb, 2 * (len(stems) + 1))

    def test_second_run_uses_new_directory(self) -> None:
        with patch.object(pipeline, "DEFAULT_OUTPUT_DIR", self.tmp / "output"):
            first = pipeline.theme("Alfa menu", pipeline.RunOptions(offline=True, sr=8000, seed=1))
            second = pipeline.theme("Zulu batalha", pipeline.RunOptions(offline=True, sr=8000, seed=1))
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertFalse(Path(first["files"]["wav"]).is_absolute())  # nome relativo ao run
        self.assertIn("Alfa", first["title"])
        self.assertIn("Zulu", second["title"])
        self.assertNotEqual(first["files"]["wav"], second["files"]["wav"])

    def test_occupied_out_dir_is_refused(self) -> None:
        out = self.tmp / "ocupado"
        out.mkdir()
        (out / "README.md").write_text("alheio", encoding="utf-8")
        options = pipeline.RunOptions(offline=True, sr=8000, out_dir=out)
        with self.assertRaises(Exception):
            pipeline.theme("qualquer", options)
        self.assertEqual((out / "README.md").read_text(encoding="utf-8"), "alheio")

    def test_dry_run_estimates_without_network(self) -> None:
        plan = pipeline.describe_run("batalha 8-bit", pipeline.RunOptions(offline=False, max_revisions=2))
        self.assertTrue(plan["dry_run"])
        self.assertIn("estimate", plan)
        self.assertIsNotNone(plan["estimated_cost_usd"])
        self.assertGreaterEqual(plan["estimated_cost_usd"], 0.0)
        offline = pipeline.describe_run("menu", pipeline.RunOptions(offline=True))
        self.assertEqual(offline["estimated_cost_usd"], 0.0)

    def test_fluidsynth_backend_is_used_when_selected(self) -> None:
        brief = offline_brief("vila snes", "snes_16bit", seed=2)
        brief.intro_bars, brief.loop_bars = 0, 4
        comp, _ = qa.sanitize_composition(compose_offline(brief))
        run = self.tmp / "backend"
        sf = self.tmp / "fake.sf2"
        sf.write_bytes(b"sf2")

        def fake_render(midi, soundfont, out_wav, **kwargs):
            frames = int(kwargs.get("expected_frames") or 1000)
            sample_rate = int(kwargs.get("sr") or 44100)
            wavio = __import__("music_agent.wavio", fromlist=["write_wav"])
            wavio.write_wav(out_wav, np.zeros((frames, 2), dtype=np.float32), sample_rate)
            return {"available": True, "output": str(out_wav), "frames": frames, "sample_rate": sample_rate}

        options = pipeline.RunOptions(
            offline=True, sr=8000, out_dir=run, backend="fluidsynth", soundfont=str(sf)
        )
        with patch("music_agent.audio.has_fluidsynth", return_value=True), patch(
            "music_agent.audio.find_soundfont", return_value=sf
        ), patch("music_agent.audio.render_with_fluidsynth", side_effect=fake_render):
            result = pipeline.render_to_files(comp, options, run)
        self.assertEqual(result["backend"]["effective"], "fluidsynth")
        self.assertIn("sha256", result["backend"]["soundfont"])
        self.assertTrue((run / result["files"]["work_midi"]).exists())

    def test_backend_fluidsynth_missing_is_dependency_error(self) -> None:
        brief = offline_brief("vila snes", "snes_16bit", seed=2)
        brief.intro_bars, brief.loop_bars = 0, 2
        comp, _ = qa.sanitize_composition(compose_offline(brief))
        options = pipeline.RunOptions(offline=True, sr=8000, backend="fluidsynth", out_dir=self.tmp / "x")
        with patch("music_agent.audio.has_fluidsynth", return_value=False):
            with self.assertRaises(pipeline.DependencyError):
                pipeline.render_to_files(comp, options, self.tmp / "x")


class FakeClient:
    """Substitui o cliente real: sem rede, responde contratos válidos."""

    def __init__(self, brief: schemas.MusicalBrief, *, reject_first: bool = False, raise_on_plan: bool = False, raise_on_compose: bool = False):
        self.brief = brief
        self.reject_first = reject_first
        self.raise_on_plan = raise_on_plan
        self.raise_on_compose = raise_on_compose
        self.usage = Usage()
        self.plan_calls = 0
        self.compose_calls = 0
        self.critique_calls = 0
        self.critique_scores: list[int] = []

    def redact(self, text: str) -> str:
        return text

    def chat_structured(self, model, messages, schema, schema_name, *, validator=None, **_kwargs):
        if schema_name == "MusicalBrief":
            self.plan_calls += 1
            if self.raise_on_plan:
                raise AuthError("credencial simulada", status=401)
            data = self.brief.to_dict()
        elif schema_name == "CompositionBlueprint":
            self.compose_calls += 1
            if self.raise_on_compose:
                raise BudgetError("orçamento simulado", status=402)
            blueprint, _ = qa.sanitize_composition(compose_offline(self.brief))
            data = blueprint.to_dict()
        else:
            raise AssertionError(f"schema inesperado: {schema_name}")
        if validator is not None:
            data = validator(data)
        return data, {"model": "fake/model", "usage": {}, "cost_known": False, "posts": 1}

    def critique_audio(self, model, path, prompt_text, schema, schema_name="AudioCritique", *, validator=None, **_kwargs):
        self.critique_calls += 1
        approved = not (self.reject_first and self.critique_calls == 1)
        score = 9 if approved else 2
        self.critique_scores.append(score)
        data = {
            "approved": approved,
            "score_1_to_10": score,
            "melody_feedback": "melodia avaliada na escuta simulada",
            "harmony_and_chip_feedback": "harmonia coerente com o chip",
            "rhythm_and_loop_feedback": "loop contínuo, sem estalo audível",
            "actionable_fixes": [] if approved else ["reduzir densidade do arpejo no compasso 3"],
        }
        if validator is not None:
            data = validator(data)
        return data, {"model": "fake/critic", "usage": {}, "cost_known": False, "posts": 1}


class TestRevisionAndBudget(TempDirTestCase):
    def _brief(self) -> schemas.MusicalBrief:
        brief = offline_brief("vila calma snes", "snes_16bit", seed=3)
        brief.intro_bars, brief.loop_bars = 0, 4
        return brief

    def test_critic_rejection_triggers_revision_even_with_high_qa(self) -> None:
        brief = self._brief()
        fake = FakeClient(brief, reject_first=True)
        options = pipeline.RunOptions(
            offline=False, sr=8000, out_dir=self.tmp / "run", max_revisions=2, timeout=5.0
        )
        with patch.object(pipeline, "_candidate_models", lambda *a, **k: ["fake/model"]), patch.object(
            pipeline, "OpenRouterClient", lambda **kwargs: fake
        ):
            manifest = pipeline.theme("vila calma snes", options)
        self.assertEqual(fake.plan_calls, 1)
        self.assertEqual(fake.compose_calls, 2)
        self.assertEqual(fake.critique_calls, 2)
        self.assertEqual(manifest["status"], "approved")
        self.assertEqual(len(manifest["revisions"]), 2)
        self.assertEqual(fake.critique_scores, [2, 9])
        self.assertEqual(manifest["models"].get("composer", {}).get("effective"), "fake/model")

    def test_budget_exhaustion_still_delivers_without_new_calls(self) -> None:
        brief = self._brief()
        fake = FakeClient(brief, raise_on_compose=True)
        options = pipeline.RunOptions(
            offline=False, sr=8000, out_dir=self.tmp / "run", max_revisions=2, timeout=5.0
        )
        with patch.object(pipeline, "_candidate_models", lambda *a, **k: ["fake/model"]), patch.object(
            pipeline, "OpenRouterClient", lambda **kwargs: fake
        ):
            manifest = pipeline.theme("vila calma snes", options)
        self.assertEqual(manifest["status"], "budget_exceeded")
        self.assertEqual(fake.critique_calls, 0)
        self.assertTrue(any("orçamento" in warning for warning in manifest["warnings"]))
        self.assertTrue(Path(manifest["files"]["wav"]).name.endswith(".wav"))

    def test_no_fallback_propagates_terminal_auth(self) -> None:
        brief = self._brief()
        fake = FakeClient(brief, raise_on_plan=True)
        options = pipeline.RunOptions(
            offline=False, sr=8000, out_dir=self.tmp / "run", fallback_offline=False, timeout=5.0
        )
        with patch.object(pipeline, "_candidate_models", lambda *a, **k: ["fake/model"]), patch.object(
            pipeline, "OpenRouterClient", lambda **kwargs: fake
        ):
            with self.assertRaises(AuthError):
                pipeline.theme("vila calma snes", options)
        partial = json.loads((self.tmp / "run" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(partial["status"], "error")
        self.assertIn("AuthError", partial["error"])


class _RouteClient:
    """Falha no modelo A e responde no B; registra a ordem das tentativas."""

    def __init__(self, blueprint: dict):
        self.blueprint = blueprint
        self.usage = Usage()
        self.models: list[str] = []
        self.terminal: Exception | None = None

    def redact(self, text: str) -> str:
        return text

    def chat_structured(self, model, messages, schema, schema_name, *, validator=None, **_kwargs):
        self.models.append(model)
        if self.terminal is not None:
            raise self.terminal
        if model == "a/model":
            raise NotFoundError("rota indisponível", status=404)
        data = self.blueprint
        if validator is not None:
            data = validator(data)
        return data, {"model": "b/model", "usage": {}, "cost_known": False, "posts": 1}


class TestModelRouting(TempDirTestCase):
    def test_catalog_skips_missing_capability(self) -> None:
        models = [
            {
                "id": "anthropic/claude-sonnet-5.5",
                "supported_parameters": [],
                "architecture": {"input_modalities": ["text"]},
            },
            {
                "id": "google/gemini-4-neon",
                "supported_parameters": ["structured_outputs", "response_format"],
                "architecture": {"input_modalities": ["text"]},
            },
        ]
        resolved = catalog.resolve_role("composer", models=models)
        self.assertEqual(resolved["chosen"], "google/gemini-4-neon")
        self.assertEqual(resolved["chain"][0]["status"], "missing_capability")
        critic = catalog.resolve_role(
            "critic",
            models=[
                {
                    "id": "google/gemini-3.8-flash",
                    "supported_parameters": ["structured_outputs", "response_format"],
                    "architecture": {"input_modalities": ["text"]},
                },
                {
                    "id": "google/gemini-3.1-pro-preview",
                    "supported_parameters": ["structured_outputs", "response_format"],
                    "architecture": {"input_modalities": ["text", "audio"]},
                },
            ],
        )
        self.assertEqual(critic["chosen"], "google/gemini-3.1-pro-preview")

    def test_compose_falls_back_to_next_model(self) -> None:
        brief = offline_brief("vila calma snes", "snes_16bit", seed=3)
        brief.intro_bars, brief.loop_bars = 0, 4
        blueprint, _ = qa.sanitize_composition(compose_offline(brief))
        client = _RouteClient(blueprint.to_dict())
        options = pipeline.RunOptions(offline=False, sr=8000, out_dir=self.tmp / "run")
        with patch.object(pipeline, "_candidate_models", lambda *a, **k: ["a/model", "b/model"]):
            result = pipeline.compose(brief, options, client)
        self.assertEqual(client.models, ["a/model", "b/model"])
        self.assertEqual(result["meta"]["effective"], "b/model")
        self.assertEqual(result["meta"]["source"], "openrouter")
        self.assertTrue(any("a/model" in warning for warning in result["warnings"]))

    def test_compose_terminal_error_does_not_try_next_model(self) -> None:
        brief = offline_brief("vila calma snes", "snes_16bit", seed=3)
        brief.intro_bars, brief.loop_bars = 0, 4
        client = _RouteClient({})
        client.terminal = AuthError("recusada", status=401)
        options = pipeline.RunOptions(offline=False, sr=8000, out_dir=self.tmp / "run")
        with patch.object(pipeline, "_candidate_models", lambda *a, **k: ["a/model", "b/model"]):
            with self.assertRaises(AuthError):
                pipeline.compose(brief, options, client)
        self.assertEqual(client.models, ["a/model"])


class TestExportSelection(TempDirTestCase):
    def test_export_uses_manifest_files_not_alphabetical_glob(self) -> None:
        a = self.tmp / "a"
        b = self.tmp / "b"
        for directory, name in ((a, "aa-old"), (b, "zz-new")):
            directory.mkdir()
            wav = directory / f"{name}.wav"

            from music_agent.wavio import write_wav

            sr = 8000
            signal = np.full((sr, 2), 0.1 if name == "aa-old" else 0.2, dtype=np.float32)
            write_wav(wav, signal, sr, loop_start=0, loop_end=sr - 1, cue_markers=True)
            manifest = {
                "slug": name,
                "title": name,
                "loop": {"loop_type": "loop", "start_samples": 0, "end_samples": sr - 1, "length_samples": sr},
                "files": {"wav": wav.name, "ogg": None, "stems": {}},
            }
            (directory / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = engines.export_engine(b, "godot")
        copied = [Path(path) for path in result["files"] if path.endswith(".wav")]
        self.assertTrue(copied)
        self.assertEqual(data_sha256(copied[0]), data_sha256(b / "zz-new.wav"))
        self.assertNotEqual(data_sha256(copied[0]), data_sha256(a / "aa-old.wav"))

    def test_rpgmaker_loop_and_one_shot_paths(self) -> None:
        run = self.tmp / "rpg"
        run.mkdir()
        sr = 8000
        from music_agent.wavio import write_wav

        loop_wav = run / "tema.wav"
        write_wav(loop_wav, np.zeros((sr, 2), dtype=np.float32), sr, loop_start=0, loop_end=sr - 1, cue_markers=True)
        manifest = {
            "slug": "tema",
            "title": "Tema",
            "loop": {"loop_type": "loop", "start_samples": 0, "length_samples": sr},
            "files": {"wav": "tema.wav", "ogg": None, "stems": {}},
        }
        (run / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        with patch("music_agent.audio.has_ffmpeg", return_value=False):
            result = engines.export_engine(run, "rpgmaker")
        self.assertIn(result["status"], ("partial", "failed"))
        self.assertTrue(result["missing"])


if __name__ == "__main__":
    unittest.main()
