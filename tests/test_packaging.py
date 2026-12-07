"""Prova que o wheel instalado contém os recursos usados pela CLI.

O teste constrói um wheel a partir de uma cópia limpa da árvore, extrai em um
diretório isolado e roda a CLI **fora** do checkout, com ``PYTHONPATH`` apontando
para o conteúdo do wheel. Não usa rede nem instala no ambiente do desenvolvedor.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from _util import REPO_ROOT

EXCLUDED = {".git", "output", "_probe", "__pycache__", ".venv", ".ruff_cache", ".pytest_cache", "node_modules"}


def copy_tree(source: Path, destination: Path) -> None:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in EXCLUDED}

    shutil.copytree(source, destination, ignore=ignore)


class TestPackaging(unittest.TestCase):
    def test_wheel_contains_runtime_resources_and_cli_works_elsewhere(self) -> None:
        with tempfile.TemporaryDirectory(prefix="music-agent-wheel-") as temporary:
            tmp = Path(temporary)
            source = tmp / "src"
            copy_tree(REPO_ROOT, source)
            wheel_dir = tmp / "wheel"
            wheel_dir.mkdir()
            env = dict(os.environ)
            env.update(
                {
                    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "HOME": str(tmp / "home"),
                    "USERPROFILE": str(tmp / "home"),
                }
            )
            base = [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheel_dir)]
            build = subprocess.run(
                [*base, "--no-build-isolation", "--no-index", str(source)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                env=env,
            )
            if build.returncode != 0:
                # Ambiente sem setuptools local (ex.: Python 3.12 do CI): usa a
                # build isolation padrão, que baixa as build-dependencies.
                build = subprocess.run(
                    [*base, str(source)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=600,
                    env=env,
                )
            self.assertEqual(build.returncode, 0, build.stdout[-3000:] + build.stderr[-3000:])
            wheels = list(wheel_dir.glob("*.whl"))
            self.assertEqual(len(wheels), 1, wheels)
            wheel = wheels[0]
            names = zipfile.ZipFile(wheel).namelist()
            for required in (
                "music_agent/data/prompts/library.json",
                "music_agent/data/engine-templates/godot.md",
                "music_agent/data/engine-templates/rpgmaker.md",
                "music_agent/data/blueprints/example-nes-boss.json",
            ):
                self.assertIn(required, names)
            self.assertFalse(any(name.endswith("guide.md") for name in names))
            self.assertFalse(any("assets/README" in name for name in names))
            site = tmp / "site"
            with zipfile.ZipFile(wheel) as archive:
                archive.extractall(site)
            project = tmp / "projeto-alheio"
            project.mkdir()
            cli_env = dict(env)
            cli_env["PYTHONPATH"] = str(site)
            cli_env["MUSIC_AGENT_STATE_DIR"] = str(tmp / "state")
            cli_env["MUSIC_AGENT_CONFIG_DIR"] = str(tmp / "config")
            cli_env.pop("OPENROUTER_API_KEY", None)

            def run(*args: str) -> subprocess.CompletedProcess:
                return subprocess.run(
                    [sys.executable, "-X", "utf8", "-m", "music_agent", *args],
                    cwd=str(project),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                    env=cli_env,
                )

            version = run("version", "--json")
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("version", json.loads(version.stdout))
            library = run("prompt-library", "--json")
            self.assertEqual(library.returncode, 0, library.stderr)
            payload = json.loads(library.stdout)
            self.assertEqual(payload["count"], 18)
            self.assertEqual(len(payload["prompts"]), 18)
            doctor = run("--offline", "doctor", "--json")
            self.assertEqual(doctor.returncode, 0, doctor.stderr + doctor.stdout)
            checks = {check["name"]: check for check in json.loads(doctor.stdout)["checks"]}
            self.assertTrue(checks["package-data"]["ok"], checks.get("package-data"))
            # Nenhum arquivo do projeto do usuário deve aparecer na árvore do pacote.
            self.assertFalse((project / "scripts").exists())
            # Blueprints empacotados são válidos fora do checkout.
            plan = run("--offline", "plan", "menu 8-bit", "--json")
            self.assertEqual(plan.returncode, 0, plan.stderr)


if __name__ == "__main__":
    unittest.main()
