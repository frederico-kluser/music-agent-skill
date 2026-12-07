"""Documentação: receitas executáveis, links e alegações verificáveis."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from _util import DATA_DIR, REPO_ROOT, TempDirTestCase, cli_json

DOCS = [
    REPO_ROOT / "README.md",
    REPO_ROOT / "SKILL.md",
    *sorted((REPO_ROOT / "references").glob("*.md")),
    *sorted((REPO_ROOT / "assets").rglob("*.md")),
    *sorted((DATA_DIR / "engine-templates").glob("*.md")),
]


class TestDocumentation(unittest.TestCase):
    def test_relative_links_resolve(self) -> None:
        problems: list[str] = []
        link_re = re.compile(r"\[[^\]\n]+\]\(([^)\n]+)\)")
        for path in DOCS:
            text = path.read_text(encoding="utf-8")
            for target in link_re.findall(text):
                target = target.strip()
                if not target or target.startswith(("#", "http://", "https://", "mailto:", "<")):
                    continue
                if "{" in target or target.endswith("..."):
                    continue
                relative = target.split("#", 1)[0]
                if not relative:
                    continue
                destination = (path.parent / relative).resolve()
                if not destination.exists():
                    problems.append(f"{path.relative_to(REPO_ROOT)} -> {target}")
        self.assertEqual(problems, [], "links relativos quebrados:\n" + "\n".join(problems))

    def test_no_reference_to_undistributed_guide(self) -> None:
        for path in DOCS:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("](guide.md)", text, path)
            self.assertNotIn("](../guide.md)", text, path)
            self.assertNotIn("assets/prompts/library.json", text, path)
            if path.name != "errata-guia.md":
                self.assertNotIn("master_and_export_ogg", text, path)

    def test_templates_do_not_promise_missing_files(self) -> None:
        for name in ("godot", "unity", "rpgmaker", "unreal"):
            text = (DATA_DIR / "engine-templates" / f"{name}.md").read_text(encoding="utf-8")
            self.assertNotIn("| `<slug>_intro.wav`", text, name)
            self.assertNotIn("entrega `<slug>_intro.wav`", text, name)
            self.assertNotIn("assets/engine-templates", text, name)
            self.assertIn("loop.json", text, name)
            self.assertNotIn("--ogg", text.replace("--no-ogg", ""), name)
            self.assertNotIn("master --wav output/vila/vila.wav --out", text, name)

    def test_loops_reference_is_correct(self) -> None:
        text = (REPO_ROOT / "references" / "loops-e-engines.md").read_text(encoding="utf-8")
        self.assertIn("export_ogg", text)
        self.assertIn("inclusiv", text)
        self.assertIn("LOOPLENGTH", text)
        self.assertIn("contagem", text)
        self.assertNotIn("OggVorbis", text)
        self.assertIn("sem mutagen", text)

    def test_critic_reference_uses_3000_tokens(self) -> None:
        text = (REPO_ROOT / "references" / "critico-multimodal.md").read_text(encoding="utf-8")
        self.assertIn("3000", text)
        self.assertNotIn("900", text)

    def test_architecture_has_single_budget_sentence(self) -> None:
        text = (REPO_ROOT / "references" / "arquitetura.md").read_text(encoding="utf-8")
        self.assertLessEqual(text.count("aumente --budget-usd ou reduza --max-revisions"), 1)
        self.assertIn("revisions/rN", text)
        self.assertIn("relativos", text)

    def test_errata_documents_guide_problems(self) -> None:
        path = REPO_ROOT / "references" / "errata-guia.md"
        self.assertTrue(path.exists())
        text = path.read_text(encoding="utf-8")
        for needle in ("2 minutos", "90 s", "6/8", "5 canais", "mutagen", "Pydantic"):
            self.assertIn(needle, text)

    def test_library_prompts_were_corrected(self) -> None:
        library = json.loads((DATA_DIR / "prompts" / "library.json").read_text(encoding="utf-8"))["prompts"]
        self.assertEqual(len(library), 18)
        concept = next(item for item in library if item["id"] == "tema-principal-concept-art")
        self.assertIn("90 segundos", concept["symbolic_prompt"])
        self.assertNotIn("2 minutos", concept["symbolic_prompt"])
        self.assertNotIn("Lá menor", concept["symbolic_prompt"])
        village = next(item for item in library if item["id"] == "vila-camadas-16bit")
        self.assertNotIn("passagens lídias", village["symbolic_prompt"])
        market = next(item for item in library if item["id"] == "mercado-vila-noturna")
        self.assertEqual((market["beats_per_bar"], market["beat_unit"]), (6, 8))
        for item in library:
            self.assertIn("beat_unit", item)
            self.assertIn("loop_type", item)
            self.assertIn("intro_bars", item)
            self.assertIn("loop_bars", item)

    def test_license_and_disclosure_docs_are_honest(self) -> None:
        disclosure = (REPO_ROOT / "assets" / "credits" / "AI-DISCLOSURE.md").read_text(encoding="utf-8")
        self.assertIn("sem edição humana", disclosure)
        self.assertIn("com edição humana", disclosure)
        self.assertIn("Não declare se não aconteceu", disclosure)
        soundfonts = (REPO_ROOT / "references" / "soundfonts-licencas.md").read_text(encoding="utf-8")
        self.assertIn("https://", soundfonts)
        self.assertIn("não verificados", soundfonts)
        self.assertIn("não baixa", soundfonts)
        rights = (REPO_ROOT / "references" / "direitos-autorais.md").read_text(encoding="utf-8")
        self.assertIn("https://www.planalto.gov.br", rights)
        self.assertIn("https://www.copyright.gov/ai/", rights)
        self.assertIn("https://eur-lex.europa.eu", rights)
        self.assertIn("não parecer jurídico", rights)

    def test_skill_and_readme_do_not_claim_old_counts(self) -> None:
        skill = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for text in (skill, readme):
            self.assertNotIn("13 checks", text)
            self.assertNotIn("94 testes", text)
            self.assertNotIn("assets/engine-templates", text)
            self.assertIn("--offline", text)
        self.assertIn("18", readme)


class TestRecipes(TempDirTestCase):
    def test_documented_commands_run(self) -> None:
        out = self.tmp / "recipe"
        code, data = cli_json(
            "--offline", "theme", "vila calma snes", "--out", str(out), "--sr", "16000", "--json"
        )
        self.assertEqual(code, 0, data)
        wav = out / data["files"]["wav"]
        self.assertTrue(wav.exists())
        code, data = cli_json("master", "--wav", str(wav), "--json")
        self.assertEqual(code, 0, data)
        self.assertTrue(Path(data["master_wav"]).exists())
        code, data = cli_json("export", "--dir", str(out), "--engine", "godot", "--json")
        self.assertEqual(code, 0, data)
        self.assertTrue((out / "export" / "godot" / "loop.json").exists())
        self.assertTrue((out / "export" / "godot" / "README-IMPORT.md").exists())

    def test_assets_readme_commands_are_valid_flags(self) -> None:
        text = (REPO_ROOT / "assets" / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("master --ogg", text)
        self.assertIn("--no-ogg", text) if "--no-ogg" in text else self.assertIn("master --wav", text)
        # Nenhum exemplo de render aponta --out para um .wav (é diretório).
        for match in re.finditer(r"render[^\n]*--out\s+(\S+)", text):
            self.assertFalse(match.group(1).endswith(".wav"), match.group(0))


if __name__ == "__main__":
    unittest.main()
