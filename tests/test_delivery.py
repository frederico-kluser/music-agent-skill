"""Entrega: checagem de commits, versão única e governança portátil."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _util import REPO_ROOT

COMMIT_SCRIPT = REPO_ROOT / "scripts" / "check_commits.py"


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Teste",
            "GIT_AUTHOR_EMAIL": "teste@example.com",
            "GIT_COMMITTER_NAME": "Teste",
            "GIT_COMMITTER_EMAIL": "teste@example.com",
        }
    )
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env
    )


class TestCommitCheck(unittest.TestCase):
    def _repo(self) -> tuple[Path, str]:
        tmp = tempfile.TemporaryDirectory(prefix="commit-check-")
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        self.assertEqual(git(repo, "init", "-q").returncode, 0)
        self.assertEqual(git(repo, "config", "user.email", "teste@example.com").returncode, 0)
        self.assertEqual(git(repo, "config", "user.name", "Teste").returncode, 0)
        (repo / "a.txt").write_text("a", encoding="utf-8")
        self.assertEqual(git(repo, "add", ".").returncode, 0)
        self.assertEqual(git(repo, "commit", "-q", "-m", "feat: base inicial").returncode, 0)
        base = git(repo, "rev-parse", "HEAD").stdout.strip()
        return repo, base

    def _run(self, repo: Path, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, str(COMMIT_SCRIPT), *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    def test_valid_and_invalid_push_range(self) -> None:
        repo, base = self._repo()
        (repo / "b.txt").write_text("b", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "fix: corrige o loop")
        result = self._run(repo, "--event", "push", "--before", base)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        (repo / "c.txt").write_text("c", encoding="utf-8")
        git(repo, "add", ".")
        # Usa --no-verify apenas para criar um commit inválido no repositório
        # temporário do teste; o gate real continua ativo fora daqui.
        git(repo, "commit", "-q", "--no-verify", "-m", "mensagem fora do padrão e muito longa " + "x" * 60)
        bad = self._run(repo, "--event", "push", "--before", base)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("Conventional Commits", bad.stderr)

    def test_unreachable_base_fails_instead_of_passing(self) -> None:
        repo, _base = self._repo()
        result = self._run(repo, "--event", "push", "--before", "f" * 40)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Solução", result.stderr)

    def test_pull_request_without_base_fails(self) -> None:
        repo, _base = self._repo()
        result = self._run(repo, "--event", "pull_request")
        self.assertEqual(result.returncode, 1)
        self.assertIn("base", result.stderr)


class TestVersionAndGovernance(unittest.TestCase):
    def test_version_single_source_agreement(self) -> None:

        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        init = (REPO_ROOT / "scripts" / "music_agent" / "__init__.py").read_text(encoding="utf-8")
        skill = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r'(?m)^version = "([^"]+)"', pyproject)
        self.assertIsNotNone(match, "versão ausente no pyproject")
        version = match.group(1)
        self.assertIn(f'__version__ = "{version}"', init)
        self.assertRegex(skill, rf'version:\s*"?{re.escape(version)}"?')
        manifest = __import__("json").loads((REPO_ROOT / "release-please-config.json").read_text(encoding="utf-8"))
        extra = [item for item in manifest.get("packages", {}).get(".", {}).get("extra-files", [])]
        paths = {item.get("path") if isinstance(item, dict) else item for item in extra}
        self.assertIn("pyproject.toml", paths)
        self.assertIn("scripts/music_agent/__init__.py", paths)
        self.assertIn("SKILL.md", paths)

    def test_ci_uses_portable_commit_checker_and_data_paths(self) -> None:
        ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/check_commits.py", ci)
        self.assertIn("scripts/music_agent/data/blueprints", ci)
        self.assertNotIn("assets/blueprints", ci)
        self.assertIn("fetch-depth: 0", ci)
        # YAML simples: todo job com timeout-minutes e permissions mínimos.
        self.assertGreaterEqual(ci.count("timeout-minutes"), 3)
        self.assertIn("permissions:\n  contents: read", ci)

    def test_governance_instructions_are_portable(self) -> None:
        for name in ("AGENTS.md", "CLAUDE.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("C:/Users/kluse", text, name)
            self.assertNotIn("C:\\Users\\kluse", text, name)
            self.assertIn("OPENSOURCE_SKILL", text, name)
            self.assertIn("merge", text, name)
            self.assertIn("rebase", text.lower(), name)


if __name__ == "__main__":
    unittest.main()
