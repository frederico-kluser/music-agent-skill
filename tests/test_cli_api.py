"""CLI (subprocessos isolados) e cliente OpenRouter sem rede."""

from __future__ import annotations

import base64
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _util import DATA_DIR, REPO_ROOT, TempDirTestCase, cli_json, run_cli
from music_agent import openrouter
from music_agent.openrouter import (
    AudioGenerationError,
    AuthError,
    BudgetError,
    KeyInfo,
    NetworkError,
    NotFoundError,
    OpenRouterClient,
    PayloadError,
    Usage,
    _summarize_payload,
    detect_audio_format,
    detect_image_format,
    mask_secret,
    resolve_api_key,
)


class TestCLI(TempDirTestCase):
    def test_version_json_and_agreement(self) -> None:
        code, data = cli_json("version", "--json")
        self.assertEqual(code, 0)
        self.assertRegex(data["version"], r"^\d+\.\d+\.\d+")
        import music_agent

        self.assertEqual(data["version"], music_agent.__version__)
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{data["version"]}"', pyproject)
        skill = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(skill, rf'version:\s*"?{re.escape(data["version"])}"?')

    def test_style_guide_filter(self) -> None:
        code, data = cli_json("style-guide", "--json", "--style", "genesis_16bit")
        self.assertEqual(code, 0)
        self.assertEqual(data["style"], "genesis_16bit")
        self.assertEqual(data["profile"]["max_tracks"], 6)
        self.assertNotIn("percussion", data["profile"]["roles"])

    def test_prompt_library_18(self) -> None:
        code, data = cli_json("prompt-library", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(data["count"], 18)
        self.assertEqual(len(data["prompts"]), 18)
        self.assertTrue(all(item["symbolic_prompt"] for item in data["prompts"]))
        ids = {item["id"] for item in data["prompts"]}
        self.assertIn("vitoria-one-shot", ids)
        self.assertIn("mercado-vila-noturna", ids)

    def test_models_offline(self) -> None:
        code, data = cli_json("--offline", "models", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(data["offline"])
        self.assertEqual(len(data["roles"]), 7)
        self.assertEqual(data["roles"][0]["source"], "static")
        for role in data["roles"]:
            billing = role["chosen_info"]["billing"]
            self.assertIn(billing["kind"], ("per_token", "per_request", "unknown"))

    def test_doctor_offline(self) -> None:
        code, data = cli_json("--offline", "doctor", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        names = {check["name"] for check in data["checks"]}
        self.assertIn("numpy", names)
        self.assertIn("package-data", names)
        self.assertIn("state-dir", names)

    def test_selftest_json(self) -> None:
        code, data = cli_json("selftest", "--json", timeout=600)
        self.assertEqual(code, 0, data)
        self.assertTrue(data["ok"], [check for check in data.get("checks", []) if check["status"] != "pass"])
        self.assertEqual(data["failed"], 0)
        self.assertGreaterEqual(data["passed"], 15)
        self.assertEqual(data["skipped"], 0)

    def test_selftest_rejects_offline_plus_live(self) -> None:
        code, data = cli_json("--offline", "selftest", "--live-neural", "--json")
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])

    def test_validate_example(self) -> None:
        code, data = cli_json(
            "validate", "--blueprint", str(DATA_DIR / "blueprints" / "example-nes-boss.json"), "--json"
        )
        self.assertEqual(code, 0, data)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["score"]["score"], 90)
        self.assertFalse([issue for issue in data["issues"] if issue["severity"] == "error"])

    def test_validate_fix_and_exit_consistency(self) -> None:
        data = json.loads((DATA_DIR / "blueprints" / "example-nes-boss.json").read_text(encoding="utf-8"))
        data["brief"]["bpm"] = 999
        data["tracks"][0]["notes"][0]["velocity"] = 555
        source = self.tmp / "bad.json"
        source.write_text(json.dumps(data), encoding="utf-8")
        # Sem --fix: erro de contrato, exit 6 nos dois formatos.
        code_json, payload = cli_json("validate", "--blueprint", str(source), "--json")
        self.assertEqual(code_json, 6)
        self.assertFalse(payload["ok"])
        text = run_cli("validate", "--blueprint", str(source))
        self.assertEqual(text.returncode, 6)
        self.assertIn("Erro:", text.stderr)
        # Com --fix: reparos registrados e estado final válido.
        fixed = self.tmp / "fixed.json"
        code_fix, payload_fix = cli_json("validate", "--blueprint", str(source), "--fix", "--out", str(fixed), "--json")
        self.assertEqual(code_fix, 0, payload_fix)
        self.assertTrue(payload_fix["ok"])
        self.assertTrue(payload_fix["fixes"])
        repaired = json.loads(fixed.read_text(encoding="utf-8"))
        self.assertEqual(repaired["brief"]["bpm"], 200)
        self.assertLessEqual(repaired["tracks"][0]["notes"][0]["velocity"], 127)
        # Hash da entrada não muda.
        self.assertEqual(source.read_text(encoding="utf-8"), json.dumps(data))

    def test_validate_out_requires_fix(self) -> None:
        code, data = cli_json(
            "validate", "--blueprint", str(DATA_DIR / "blueprints" / "example-nes-boss.json"), "--out", str(self.tmp / "x.json"), "--json"
        )
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])

    def test_plan_offline_explicit_one_shot(self) -> None:
        code, data = cli_json(
            "--offline", "plan", "Vitoria em Fa maior, 4 compassos, one-shot, 132 BPM, NES", "--json"
        )
        self.assertEqual(code, 0, data)
        brief = data["brief"]
        self.assertEqual(brief["loop_type"], "one_shot")
        self.assertEqual(brief["intro_bars"], 0)
        self.assertEqual(brief["loop_bars"], 4)
        self.assertEqual(brief["bpm"], 132)
        self.assertEqual(brief["root_midi_pc"], 5)
        self.assertEqual(brief["beats_per_bar"], 4)

    def test_plan_meter_and_style(self) -> None:
        code, data = cli_json("--offline", "plan", "horror em si locrio, 5/4, 64 bpm, NES", "--json")
        self.assertEqual(code, 0, data)
        brief = data["brief"]
        self.assertEqual(brief["beats_per_bar"], 5)
        self.assertEqual(brief["beat_unit"], 4)
        self.assertEqual(brief["bpm"], 64)
        self.assertEqual(brief["style"], "nes_8bit")
        self.assertEqual(brief["mode"], "locrian")

    def test_plan_unknown_style(self) -> None:
        result = run_cli("--offline", "plan", "teste", "--style", "super-nintendo-64")
        self.assertEqual(result.returncode, 2)
        self.assertIn("estilo inválido", result.stderr)

    def test_render_engine_and_manifest(self) -> None:
        out = self.tmp / "render"
        code, data = cli_json(
            "render", "--offline", "--json", "--sr", "16000",
            "--blueprint", str(DATA_DIR / "blueprints" / "example-nes-boss.json"),
            "--out", str(out), "--engine", "godot",
        )
        self.assertEqual(code, 0, data)
        self.assertIsNotNone(data["export"])
        self.assertTrue(Path(data["export"]["directory"]).exists())
        self.assertTrue((out / "export" / "godot" / "loop.json").exists())
        self.assertTrue((out / "run.json").exists())
        self.assertIn("wav", data["files"])

    def test_loop_bounds_and_one_frame(self) -> None:
        import numpy as np
        from music_agent.wavio import write_wav

        sr = 16000
        wav = self.tmp / "tone.wav"
        write_wav(wav, np.zeros((sr, 2), dtype=np.float32), sr)
        code, data = cli_json("loop", "--wav", str(wav), "--start", "99999999", "--length", "5000", "--json")
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])
        code, data = cli_json("loop", "--wav", str(wav), "--start", "400", "--length", "1", "--apply", "wav", "--json")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["loop_length"], 1)
        self.assertEqual(data["loop_end"], 400)
        self.assertEqual(data["applied"], ["wav"])
        from music_agent.wavio import loop_seconds

        self.assertEqual(loop_seconds(wav)["loop_length_samples"], 1)

    def test_loop_detect_no_reliable_candidate(self) -> None:
        import numpy as np
        from music_agent.wavio import write_wav

        wav = self.tmp / "silence.wav"
        write_wav(wav, np.zeros((8000, 2), dtype=np.float32), 8000)
        code, data = cli_json("loop", "--wav", str(wav), "--detect", "--json", "--min-sec", "5")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["applied"], [])
        self.assertTrue(data["warnings"])

    def test_invalid_json_exit_6(self) -> None:
        bad = self.tmp / "truncated.json"
        bad.write_text('{"brief": {"title": "x"}, "tracks": [', encoding="utf-8")
        code, data = cli_json("validate", "--blueprint", str(bad), "--json")
        self.assertEqual(code, 6)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["kind"], "data")

    def test_missing_file_exit_2(self) -> None:
        result = run_cli("validate", "--blueprint", str(self.tmp / "nao-existe.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Erro:", result.stderr)
        self.assertIn("Solução:", result.stderr)

    def test_no_command_usage(self) -> None:
        result = run_cli()
        self.assertEqual(result.returncode, 2)

    def test_theme_offline_json_flattens_manifest(self) -> None:
        out = self.tmp / "tema"
        code, data = cli_json(
            "theme", "--offline", "--json", "--sr", "16000", "--out", str(out),
            "--engine", "godot", "vila costeira calma para SNES 16-bit", timeout=600,
        )
        self.assertEqual(code, 0, data)
        self.assertEqual(data["mode"], "offline")
        self.assertEqual(data["status"], "review")
        self.assertTrue((out / data["files"]["wav"]).exists())
        self.assertTrue((out / data["files"]["midi"]).exists())
        self.assertTrue((out / "run.json").exists())
        self.assertTrue((out / "export" / "godot" / "loop.json").exists())

    def test_theme_dry_run_is_json_only(self) -> None:
        result = run_cli("theme", "--offline", "--dry-run", "--json", "menu heroico 8-bit")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["estimated_cost_usd"], 0.0)

    def test_neural_dry_run(self) -> None:
        result = run_cli("neural", "--dry-run", "--prompt", "teste", "--model", "lyria-clip")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("DRY-RUN", result.stdout)

    def test_export_missing_dir(self) -> None:
        result = run_cli("export", "--dir", str(self.tmp / "nada"), "--engine", "godot")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Solução", result.stderr)

    def test_json_stdout_is_single_document(self) -> None:
        result = run_cli("--offline", "plan", "menu 8-bit", "--json", "--verbose")
        self.assertEqual(result.returncode, 0, result.stderr)
        json.loads(result.stdout)  # não pode haver linhas de log antes/depois


class TestOpenRouterOffline(unittest.TestCase):
    def _client(self, **kwargs) -> OpenRouterClient:
        return OpenRouterClient(key_info=KeyInfo(key="sk-or-v1-" + "a" * 64, source="test"), max_retries=1, **kwargs)

    def test_detect_audio_and_image_formats(self) -> None:
        self.assertEqual(detect_audio_format(b"ID3\x03\x00"), "mp3")
        self.assertEqual(detect_audio_format(b"\xff\xfb\x90"), "mp3")
        self.assertEqual(detect_audio_format(b"RIFF\x00\x00\x00\x00WAVEfmt "), "wav")
        self.assertEqual(detect_audio_format(b"OggS\x00\x02"), "ogg")
        self.assertEqual(detect_audio_format(b"fLaC\x00"), "flac")
        self.assertEqual(detect_audio_format(b"\x00\x00\x01"), "unknown")
        self.assertEqual(detect_image_format(b"\x89PNG\r\n\x1a\n"), "png")
        self.assertEqual(detect_image_format(b"\xff\xd8\xff\xe0"), "jpeg")
        self.assertIsNone(detect_image_format(b"nope"))

    def test_mask_and_redaction(self) -> None:
        secret = "sk-or-v1-" + "b" * 64
        masked = mask_secret(secret)
        self.assertNotIn(secret, masked)
        self.assertTrue(masked.startswith("sk-or-v1-"))
        client = self._client()
        text = client.redact("Authorization: Bearer " + secret + " " + "A" * 500)
        self.assertNotIn(secret, text)
        self.assertNotIn("A" * 500, text)

    def test_error_classification(self) -> None:
        client = self._client()
        cases = {
            401: AuthError,
            402: BudgetError,
            403: AuthError,
            404: NotFoundError,
            413: PayloadError,
            429: NetworkError,
            500: NetworkError,
        }
        for status, expected in cases.items():
            error = client._classify_http(status, '{"error":{"message":"m","code":1}}', None)
            self.assertIsInstance(error, expected, status)
            self.assertTrue(error.user_message().startswith("Erro:"))

    def test_body_200_error_with_secret_is_redacted(self) -> None:
        client = self._client()
        secret = "sk-or-v1-" + "c" * 64
        error = client._classify_body_error({"code": 401, "message": f"chave {secret} inválida"})
        self.assertIsInstance(error, AuthError)
        self.assertNotIn(secret, str(error))

    def test_payload_summary_redacts_audio_and_image(self) -> None:
        payload = {
            "model": "x",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "oi"},
                        {"type": "input_audio", "input_audio": {"data": "A" * 5000, "format": "wav"}},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "B" * 5000}},
                    ],
                }
            ],
        }
        summary = _summarize_payload(payload)
        self.assertNotIn("A" * 5000, summary)
        self.assertNotIn("B" * 5000, summary)
        self.assertIn("<base64 omitido>", summary)

    def test_key_public_never_contains_secret(self) -> None:
        client = self._client()
        public = client.key_public()
        self.assertNotIn("a" * 64, json.dumps(public))
        self.assertIn("masked", public["key"])

    def test_dry_run_raises(self) -> None:
        from music_agent.openrouter import DryRunError

        client = OpenRouterClient(key_info=KeyInfo(key="sk-or-v1-" + "c" * 64), dry_run=True)
        with self.assertRaises(DryRunError):
            client.chat({"model": "x", "messages": []})

    def test_budget_zero_blocks_before_post(self) -> None:
        client = self._client(budget_usd=0.0, price_estimator=lambda payload: 0.04)
        called = {"request": 0}

        def fail_request(*args, **kwargs):
            called["request"] += 1
            raise AssertionError("não podia enviar POST com orçamento zero")

        with patch.object(client, "_request", side_effect=fail_request):
            with self.assertRaises(BudgetError):
                client.chat({"model": "x", "messages": []})
        self.assertEqual(called["request"], 0)

    def test_unknown_cost_is_not_zero(self) -> None:
        usage = Usage()
        usage.add({}, estimated_cost=0.04)
        self.assertEqual(usage.calls, 1)
        self.assertEqual(usage.cost_usd, 0.0)
        self.assertEqual(usage.unverified_calls, 1)
        self.assertEqual(usage.assumed_usd, 0.04)
        self.assertEqual(usage.committed_usd, 0.04)

    def test_structured_repair_resends_feedback(self) -> None:
        class Fake(OpenRouterClient):
            def __init__(self):
                super().__init__(key_info=KeyInfo("sk-or-v1-" + "d" * 64), dry_run=True)
                self.payloads: list[dict] = []

            def chat(self, payload, **kwargs):
                self.payloads.append(payload)
                if len(self.payloads) == 1:
                    content = "não é json"
                else:
                    content = '{"value": 2}'
                return {"model": "m", "choices": [{"message": {"content": content}}], "usage": {"cost": 0.0}}

        fake = Fake()

        def validator(data):
            if data.get("value") != 2:
                raise ValueError("value deve ser 2")
            return data

        result, meta = fake.chat_structured(
            "m", [{"role": "user", "content": "x"}], {"type": "object"}, "Toy",
            validator=validator, repair_attempts=1,
        )
        self.assertEqual(result, {"value": 2})
        self.assertEqual(len(fake.payloads), 2)
        self.assertGreater(len(fake.payloads[1]["messages"]), 1)
        self.assertIn("JSON", json.dumps(fake.payloads[1]["messages"], ensure_ascii=False))
        self.assertEqual(meta["posts"], 2)

    def test_structured_terminal_auth_single_post(self) -> None:
        class Fake(OpenRouterClient):
            def __init__(self):
                super().__init__(key_info=KeyInfo("sk-or-v1-" + "e" * 64), dry_run=True)
                self.calls = 0

            def chat(self, payload, **kwargs):
                self.calls += 1
                raise AuthError("credencial simulada", status=401)

        fake = Fake()
        with self.assertRaises(AuthError):
            fake.chat_structured("m", [{"role": "user", "content": "x"}], {"type": "object"}, "Toy")
        self.assertEqual(fake.calls, 1)

    def test_explicit_key_failure_does_not_read_lower_sources(self) -> None:
        def candidates():
            yield "env:OPENROUTER_API_KEY", "sk-or-v1-" + "f" * 64

        with patch.object(openrouter, "_iter_candidate_sources", candidates), patch.object(
            openrouter, "_raw_get_key_info", side_effect=AuthError("recusada", status=401)
        ):
            resolution = resolve_api_key(validate=True)
        self.assertFalse(resolution.ok)
        self.assertEqual(len(resolution.tried), 1)
        self.assertIn("não procura chaves", resolution.problem)

    def test_generate_music_partial_stream_is_rejected(self) -> None:
        class FakeResponse:
            def __init__(self, lines):
                self.lines = lines

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __iter__(self):
                return iter(self.lines)

        audio_bytes = base64.b64encode(b"ID3\x03\x00" + b"\x00" * 200).decode()
        lines = [
            ("data: " + json.dumps({"choices": [{"delta": {"audio": {"data": audio_bytes}}}], "usage": {"cost": 0.04}}) + "\n").encode(),
        ]
        client = self._client()
        out = Path(__file__).parent / "_tmp_lyria_no_file"
        with patch.object(client, "_request", return_value=FakeResponse(lines)):
            with self.assertRaises(AudioGenerationError):
                client.generate_music("x", "google/lyria-3-clip-preview", out, max_retries=1)
        self.assertFalse(out.with_suffix(".mp3").exists())
        self.assertFalse(out.with_suffix(".wav").exists())

    def test_generate_music_complete_stream_is_written_atomically(self) -> None:
        class FakeResponse:
            def __init__(self, lines):
                self.lines = lines

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __iter__(self):
                return iter(self.lines)

        audio_bytes = base64.b64encode(b"ID3\x03\x00" + b"\x00" * 500).decode()
        lines = [
            ("data: " + json.dumps({"choices": [{"delta": {"audio": {"data": audio_bytes}}}]}) + "\n").encode(),
            ("data: " + json.dumps({"choices": [{"delta": {}}], "usage": {"cost": 0.04}}) + "\n").encode(),
            b"data: [DONE]\n",
        ]
        client = self._client()
        stem = Path(tempfile.mkdtemp(prefix="lyria-ok-")) / "faixa"
        with patch.object(client, "_request", return_value=FakeResponse(lines)):
            result = client.generate_music("x", "google/lyria-3-clip-preview", stem, max_retries=1)
        path = Path(result["path"])
        self.assertTrue(path.exists())
        self.assertEqual(result["format"], "mp3")
        self.assertEqual(path.read_bytes()[:3], b"ID3")
        self.assertAlmostEqual(result["cost_usd"], 0.04)
        self.assertEqual(client.usage.calls, 1)
        self.assertEqual(client.usage.cost_usd, 0.04)

    def test_image_validation_before_post(self) -> None:
        client = self._client()
        bad = Path(__file__).parent / "_tmp_fake.png"
        bad.write_bytes(b"not an image")
        try:
            with self.assertRaises(PayloadError):
                client.generate_music("x", "google/lyria-3-pro-preview", Path(__file__).parent / "_tmp_x", image_path=bad)
        finally:
            bad.unlink(missing_ok=True)


class TestSecretsHygiene(unittest.TestCase):
    def test_repository_has_no_openrouter_key(self) -> None:
        pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{40,}")
        offenders: list[str] = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in {".git", "output", "_probe", "tests", "node_modules", "__pycache__"} for part in path.parts):
                continue
            if path.name == "guide.md":
                continue
            if path.suffix.lower() not in {".py", ".md", ".json", ".toml", ".yaml", ".yml", ".txt", ".env"}:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if pattern.search(text):
                offenders.append(str(path.relative_to(REPO_ROOT)))
        self.assertEqual(offenders, [], f"possível chave OpenRouter commitada: {offenders}")

    def test_gitignore_covers_secrets_and_outputs(self) -> None:
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in (".env", "output/", "__pycache__/", "*.wav"):
            self.assertIn(pattern, gitignore, pattern)


if __name__ == "__main__":
    unittest.main()
