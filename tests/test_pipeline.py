"""Testes de integração do pipeline offline (sem rede) e do export por engine."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from _util import TempDirTestCase, load_example_blueprint
from music_agent import audio, engines, pipeline, prompts
from music_agent.pipeline import RunOptions


class TestOfflineTheme(TempDirTestCase):
    def _run_theme(self, **overrides):
        out = self.tmp / "run"
        options = RunOptions(offline=True, sr=16000, out_dir=out, max_revisions=1, **overrides)
        manifest = pipeline.theme(
            "Tema de batalha contra chefe mecanico em fortaleza flutuante, NES 8-bit urgente", options
        )
        return manifest, out

    def test_theme_end_to_end(self) -> None:
        manifest, out = self._run_theme(stems=True, engine="godot")
        self.assertEqual(manifest["mode"], "offline")
        self.assertEqual(manifest["usage"]["cost_usd"], 0.0)
        self.assertIn(manifest["status"], ("approved", "review"))
        for key in ("wav", "raw_wav", "midi", "brief", "blueprint"):
            self.assertTrue(manifest["files"][key], key)
            self.assertTrue(Path(manifest["files"][key]).exists(), key)
        self.assertTrue((out / "run.json").exists())
        self.assertTrue((out / "README.md").exists())
        self.assertTrue((out / "brief.json").exists())
        self.assertTrue((out / "blueprint.json").exists())
        self.assertTrue(manifest["loop"]["start_samples"] is not None)
        self.assertTrue(manifest["validation"]["score"]["ok"])
        self.assertGreaterEqual(len(manifest["stems"]), 1)
        # export
        self.assertTrue(Path(manifest["export"]["directory"]).exists())
        loop_meta = json.loads((Path(manifest["export"]["directory"]) / "loop.json").read_text(encoding="utf-8"))
        self.assertEqual(loop_meta["loop_start_samples"], manifest["loop"]["start_samples"])

    def test_theme_one_shot(self) -> None:
        options = RunOptions(offline=True, sr=16000, out_dir=self.tmp / "shot", max_revisions=1)
        manifest = pipeline.theme(
            "Fanfarra de vitoria curta e triunfal, 8-bit, one shot", options
        )
        # O brief offline é sempre loop; mas one_shot é suportado pelo render:
        self.assertTrue(manifest["loop"]["loop_type"] in ("loop", "one_shot"))

    def test_theme_without_ffmpeg_still_works(self) -> None:
        original = audio.has_ffmpeg
        audio.has_ffmpeg = lambda: False  # type: ignore[assignment]
        try:
            manifest, out = self._run_theme()
        finally:
            audio.has_ffmpeg = original  # type: ignore[assignment]
        self.assertTrue(Path(manifest["files"]["wav"]).exists())
        self.assertEqual(manifest["master"].get("fallback"), "raw")

    def test_budget_never_spent_offline(self) -> None:
        options = RunOptions(offline=True, sr=16000, out_dir=self.tmp / "b", budget_usd=0.0)
        manifest = pipeline.theme("menu calmo 8-bit", options)
        self.assertEqual(manifest["usage"]["calls"], 0)


class TestOfflineSteps(TempDirTestCase):
    def test_plan_compose_validate(self) -> None:
        options = RunOptions(offline=True, seed=42, style="gb_8bit")
        planned = pipeline.plan("vila portatil calma e aconchegante", options)
        brief = planned["brief"]
        self.assertEqual(brief.style, "gb_8bit")
        composed = pipeline.compose(brief, options)
        blueprint = composed["blueprint"]
        self.assertGreater(len(blueprint.tracks), 0)
        self.assertTrue(composed["score"]["ok"])
        # determinismo do mesmo seed
        again = pipeline.compose(pipeline.plan("vila portatil calma e aconchegante", options)["brief"], options)
        self.assertEqual(blueprint.model_dump_json(), again["blueprint"].model_dump_json())

    def test_describe_run(self) -> None:
        options = RunOptions(offline=True, dry_run=True)
        plan = pipeline.describe_run("chefe 8-bit", options)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["planned_calls"]["director"], 0)
        self.assertIn("title", plan["estimated_brief"])
        self.assertEqual(plan["estimated_brief"]["style"], "nes_8bit")

    def test_render_command_with_example(self) -> None:
        data = load_example_blueprint("example-snes-village.json")
        path = self.tmp / "bp.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        options = RunOptions(offline=True, sr=16000, out_dir=self.tmp / "render", stems=True)
        result = pipeline.render_command(path, options)
        self.assertTrue(Path(result["render"]["primary_wav"]).exists())
        self.assertTrue(Path(result["render"]["midi"]).exists())
        self.assertIsNotNone(result["render"]["loop"]["start_samples"])
        self.assertTrue(result["render"]["loop"]["start_samples"] < result["render"]["loop"]["end_samples"])

    def test_master_command(self) -> None:
        source = self.tmp / "in.wav"
        import numpy as np
        from music_agent.wavio import write_wav

        t = np.arange(22050, dtype=np.float32) / 22050
        write_wav(source, np.stack([0.2 * np.sin(2 * np.pi * 300 * t)] * 2, axis=1), 22050, 0, 22049)
        result = pipeline.master_command(source, RunOptions(offline=True), make_ogg=False)
        self.assertTrue(Path(result["master_wav"]).exists())
        self.assertIn("loudnorm", result)

    def test_loop_command_detect_and_apply(self) -> None:

        import numpy as np
        from music_agent.wavio import write_wav

        sr = 16000
        t = np.arange(int(sr * 6), dtype=np.float32) / sr
        signal = (0.3 * np.sin(2 * np.pi * 220 * t) * np.exp(-5 * np.mod(t, 2.0))).astype(np.float32)
        path = self.tmp / "x.wav"
        write_wav(path, np.stack([signal, signal], axis=1), sr)
        result = pipeline.loop_command(path, detect=True, min_seconds=1.0, max_seconds=3.0, apply_mode="wav")
        self.assertGreater(result["loop_end"], result["loop_start"])
        info = __import__("music_agent.wavio", fromlist=["wav_info"]).wav_info(path)
        self.assertIsNotNone(info["smpl"])

    def test_cost_summary_structure(self) -> None:
        summary = pipeline.cost_summary()
        self.assertIn("entries", summary)
        self.assertIn("total_usd", summary)

    def test_cost_summary_sums_nested_usage(self) -> None:
        import os

        state = self.tmp / "state"
        state.mkdir(parents=True)
        (state / "usage.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"kind": "neural", "usage": {"cost_usd": 0.04}}),
                    json.dumps({"slug": "x", "usage": {"cost_usd": 0.1546}}),
                    "linha inválida",
                    json.dumps({"kind": "offline", "usage": {"cost_usd": 0}}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        previous = os.environ.get("MUSIC_AGENT_STATE_DIR")
        os.environ["MUSIC_AGENT_STATE_DIR"] = str(state)
        try:
            summary = pipeline.cost_summary()
        finally:
            if previous is None:
                os.environ.pop("MUSIC_AGENT_STATE_DIR", None)
            else:
                os.environ["MUSIC_AGENT_STATE_DIR"] = previous
        self.assertEqual(summary["entries"], 3)
        self.assertAlmostEqual(summary["total_usd"], 0.1946, places=4)


class TestEngines(TempDirTestCase):
    def _make_run(self) -> Path:
        out = self.tmp / "run"
        options = RunOptions(offline=True, sr=16000, out_dir=out, max_revisions=1)
        pipeline.theme("tema de aventura 8-bit", options)
        return out

    def test_export_each_engine(self) -> None:
        run = self._make_run()
        for engine in engines.ENGINES:
            result = engines.export_engine(run, engine)
            directory = Path(result["directory"])
            self.assertTrue(directory.exists(), engine)
            self.assertTrue((directory / "README-IMPORT.md").exists(), engine)
            self.assertTrue((directory / "loop.json").exists(), engine)
            self.assertTrue(result["files"], engine)
        all_result = engines.export_engine(run, "all")
        self.assertEqual(len(all_result["exported"]), 4)

    def test_rpgmaker_ogg_has_loop_tags_when_ffmpeg_available(self) -> None:
        if not audio.has_ffmpeg():
            self.skipTest("FFmpeg não instalado")
        run = self._make_run()
        result = engines.export_engine(run, "rpgmaker")
        ogg_files = list((Path(result["directory"]) / "audio" / "bgm").glob("*.ogg"))
        self.assertTrue(ogg_files)
        comments = audio.read_vorbis_comments(ogg_files[0])
        self.assertIn("LOOPSTART", comments)
        self.assertIn("LOOPLENGTH", comments)

    def test_unknown_engine(self) -> None:
        with self.assertRaises(ValueError):
            engines.export_engine(self.tmp, "nintendo64")

    def test_inspect_audio(self) -> None:
        run = self._make_run()
        wav = next(iter(run.glob("*.wav")))
        info = engines.inspect_audio(wav)
        self.assertGreater(info["duration"], 0)
        self.assertIsNotNone(info["smpl"])


class TestPromptLibrary(unittest.TestCase):
    def test_library_assets(self) -> None:
        library = prompts.load_prompt_library()
        self.assertGreaterEqual(len(library), 10)
        styles = {prompts.normalize_style(item["style"]) for item in library}
        self.assertEqual(styles, set(["nes_8bit", "gb_8bit", "genesis_16bit", "snes_16bit", "orchestral_theme"]))
        for item in library:
            self.assertTrue(item["symbolic_prompt"])
            self.assertTrue(item["neural_prompt"])

    def test_library_filtered_by_style(self) -> None:
        filtered = prompts.load_prompt_library("genesis_16bit")
        self.assertTrue(filtered)
        for item in filtered:
            self.assertEqual(prompts.normalize_style(item["style"]), "genesis_16bit")

    def test_offline_brief_heuristics(self) -> None:
        self.assertEqual(prompts.offline_brief("floresta antiga e melancolica").mode, "dorian")
        self.assertEqual(prompts.offline_brief("chefe sinistro no deserto").mode, "phrygian_dominant")
        self.assertEqual(prompts.offline_brief("vila alegre e heroica").mode, "major")
        self.assertEqual(prompts.offline_brief("horror cosmico no abismo").mode, "locrian")
        brief = prompts.offline_brief("chefe final NES 8-bit urgente")
        self.assertEqual(brief.style, "nes_8bit")
        self.assertGreaterEqual(brief.bpm, 60)
        self.assertLessEqual(brief.bpm, 200)


if __name__ == "__main__":
    unittest.main()
