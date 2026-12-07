"""Testes da CLI (subprocessos, sem rede) e do cliente OpenRouter (offline)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from _util import REPO_ROOT, TempDirTestCase
from music_agent.openrouter import (
    AuthError,
    BudgetError,
    KeyInfo,
    NetworkError,
    NotFoundError,
    OpenRouterClient,
    PayloadError,
    _summarize_payload,
    detect_audio_format,
    mask_secret,
    resolve_api_key,
)

MUSIC = REPO_ROOT / "scripts" / "music.py"


def run_cli(*args: str, timeout: int = 180, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.pop("OPENROUTER_API_KEY", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(MUSIC), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


class TestCLI(TempDirTestCase):
    def test_version_json(self) -> None:
        result = run_cli("version", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["version"], "0.1.1")
        self.assertTrue(Path(data["skill_root"]).exists())

    def test_style_guide_json(self) -> None:
        result = run_cli("style-guide", "--json", "--style", "genesis_16bit")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["style"], "genesis_16bit")
        self.assertEqual(data["profile"]["max_tracks"], 7)

    def test_prompt_library_json(self) -> None:
        result = run_cli("prompt-library", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertGreaterEqual(data["count"], 10)
        self.assertTrue(data["prompts"][0]["symbolic_prompt"])

    def test_models_offline_json(self) -> None:
        result = run_cli("--offline", "models", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["offline"])
        self.assertEqual(len(data["roles"]), 7)
        self.assertEqual(data["roles"][0]["source"], "static")

    def test_doctor_offline_json(self) -> None:
        result = run_cli("--offline", "doctor", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        names = {check["name"] for check in data["checks"]}
        self.assertIn("numpy", names)
        self.assertIn("ffmpeg", names)
        self.assertIn("state-dir", names)

    def test_selftest_json(self) -> None:
        result = run_cli("selftest", "--json", timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["failed"], 0)

    def test_validate_example(self) -> None:
        result = run_cli(
            "validate", "--blueprint", str(REPO_ROOT / "assets" / "blueprints" / "example-nes-boss.json"), "--json"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["score"]["score"], 90)

    def test_plan_text_mode(self) -> None:
        """Regressão: o modo texto do plan usava um atributo inexistente."""
        result = run_cli("--offline", "plan", "chefe de ferro 8-bit urgente", "--style", "nes_8bit")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Leitmotiv:", result.stdout)
        self.assertIn("nes_8bit", result.stdout)

    def test_plan_rejects_unknown_style(self) -> None:
        result = run_cli("--offline", "plan", "teste", "--style", "super-nintendo-64")
        self.assertEqual(result.returncode, 2)
        self.assertIn("estilo desconhecido", result.stderr + result.stdout)

    def test_render_json_engine_exports(self) -> None:
        out = self.tmp / "render"
        result = run_cli(
            "render", "--offline", "--json", "--sr", "16000",
            "--blueprint", str(REPO_ROOT / "assets" / "blueprints" / "example-nes-boss.json"),
            "--out", str(out), "--engine", "godot",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNotNone(data["export"])
        self.assertTrue(Path(data["export"]["directory"]).exists())
        self.assertTrue((out / "export" / "godot" / "loop.json").exists())

    def test_loop_bounds_are_validated(self) -> None:
        import numpy as np
        from music_agent.wavio import write_wav

        sr = 16000
        wav = self.tmp / "tone.wav"
        write_wav(wav, np.zeros((sr, 2), dtype=np.float32), sr)
        result = run_cli("loop", "--wav", str(wav), "--start", "99999999", "--length", "5000", "--apply", "wav")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Solução:", result.stderr)
        negative = run_cli("loop", "--wav", str(wav), "--start", "0", "--length", "-5")
        self.assertEqual(negative.returncode, 2)

    def test_invalid_json_blueprint_exit_6(self) -> None:
        bad = self.tmp / "truncated.json"
        bad.write_text('{"brief": {"title": "x"}, "tracks": [', encoding="utf-8")
        result = run_cli("validate", "--blueprint", str(bad), "--json")
        self.assertEqual(result.returncode, 6, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["kind"], "schema")

    def test_validate_invalid_blueprint_exit_6(self) -> None:
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({"brief": {"title": "x"}}), encoding="utf-8")
        result = run_cli("validate", "--blueprint", str(bad), "--json")
        self.assertEqual(result.returncode, 6, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["ok"])

    def test_missing_file_exit_2(self) -> None:
        result = run_cli("validate", "--blueprint", str(self.tmp / "nao-existe.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Erro:", result.stderr)
        self.assertIn("Solução:", result.stderr)

    def test_no_command_usage(self) -> None:
        result = run_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.returncode, 2)

    def test_theme_offline_json(self) -> None:
        out = self.tmp / "tema"
        result = run_cli(
            "theme", "--offline", "--json", "--sr", "16000", "--out", str(out),
            "--engine", "godot", "vila costeira calma para SNES 16-bit", timeout=300,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["mode"], "offline")
        self.assertTrue(Path(data["files"]["wav"]).exists())
        self.assertTrue(Path(data["files"]["midi"]).exists())
        self.assertTrue((out / "run.json").exists())

    def test_theme_dry_run(self) -> None:
        result = run_cli("theme", "--offline", "--dry-run", "--json", "menu heroico 8-bit")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["dry_run"])

    def test_neural_dry_run(self) -> None:
        result = run_cli("neural", "--dry-run", "--prompt", "teste", "--model", "lyria-clip")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("DRY-RUN", result.stdout)

    def test_loop_detect_json(self) -> None:
        import numpy as np
        from music_agent.wavio import write_wav

        sr = 16000
        t = np.arange(int(sr * 5), dtype=np.float32) / sr
        signal = (0.2 * np.sin(2 * np.pi * 200 * t) * np.exp(-4 * np.mod(t, 2.0))).astype(np.float32)
        wav = self.tmp / "x.wav"
        write_wav(wav, np.stack([signal, signal], axis=1), sr)
        result = run_cli("loop", "--wav", str(wav), "--detect", "--json", "--min-sec", "1", "--max-sec", "2.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertGreater(data["loop_end"], data["loop_start"])

    def test_export_missing_dir_message(self) -> None:
        result = run_cli("export", "--dir", str(self.tmp / "nada"), "--engine", "godot")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Solução", result.stderr)


class TestOpenRouterOffline(unittest.TestCase):
    def _client(self) -> OpenRouterClient:
        return OpenRouterClient(key_info=KeyInfo(key="sk-or-v1-" + "a" * 64, source="test"), max_retries=1)

    def test_detect_audio_format(self) -> None:
        self.assertEqual(detect_audio_format(b"ID3\x03\x00"), "mp3")
        self.assertEqual(detect_audio_format(b"\xff\xfb\x90"), "mp3")
        self.assertEqual(detect_audio_format(b"RIFF\x00\x00\x00\x00WAVEfmt "), "wav")
        self.assertEqual(detect_audio_format(b"OggS\x00\x02"), "ogg")
        self.assertEqual(detect_audio_format(b"fLaC\x00"), "flac")
        self.assertEqual(detect_audio_format(b"\x00\x00\x01"), "pcm16")

    def test_mask_secret(self) -> None:
        secret = "sk-or-v1-" + "b" * 64
        masked = mask_secret(secret)
        self.assertNotIn(secret, masked)
        self.assertTrue(masked.startswith("sk-or-v1-"))
        self.assertEqual(mask_secret("short"), "*****")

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

    def test_payload_summary_redacts_audio(self) -> None:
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
        self.assertLessEqual(len(summary), 1250)

    def test_key_public_never_contains_secret(self) -> None:
        client = self._client()
        public = client.key_public()
        self.assertNotIn("a" * 64, json.dumps(public))
        self.assertIn("masked", public["key"])

    def test_key_resolution_offline_shape(self) -> None:
        resolution = resolve_api_key(validate=False)
        if resolution.info is not None:
            self.assertNotIn("key", resolution.info.to_public())
            self.assertNotIn(resolution.info.key, json.dumps(resolution.tried))

    def test_dry_run_raises(self) -> None:
        from music_agent.openrouter import DryRunError

        client = OpenRouterClient(key_info=KeyInfo(key="sk-or-v1-" + "c" * 64), dry_run=True)
        with self.assertRaises(DryRunError):
            client.chat({"model": "x", "messages": []})

    def test_budget_blocks_before_network(self) -> None:
        """Orçamento estourado não pode disparar mais uma chamada paga."""
        from music_agent.openrouter import BudgetError

        client = self._client()
        client.budget_usd = 0.001
        client.usage.cost_usd = 0.002
        with self.assertRaises(BudgetError):
            client.chat({"model": "x", "messages": []})
        with self.assertRaises(BudgetError):
            client.chat_structured(
                "x",
                [{"role": "user", "content": "oi"}],
                {"type": "object", "properties": {}, "additionalProperties": False},
                "Empty",
            )

    def test_retry_delay_honours_retry_after(self) -> None:
        class Headers(dict):
            pass

        headers = Headers({"Retry-After": "3"})
        self.assertEqual(OpenRouterClient._retry_delay(1, headers), 3.0)
        self.assertGreater(OpenRouterClient._retry_delay(3, None), 1.0)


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
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8") if (REPO_ROOT / ".gitignore").exists() else ""
        if not gitignore:
            self.skipTest(".gitignore ainda não criado")
        for pattern in (".env", "output/", "__pycache__/", "*.wav"):
            self.assertIn(pattern, gitignore, pattern)


if __name__ == "__main__":
    unittest.main()
