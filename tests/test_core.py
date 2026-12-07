"""Testes de contratos (schemas) e dos guardrails determinísticos (qa)."""

from __future__ import annotations

import unittest

from _util import load_example_blueprint
from music_agent import qa, schemas
from music_agent.compose_offline import compose_offline
from music_agent.prompts import offline_brief


class TestSchemas(unittest.TestCase):
    def test_brief_defaults_and_clamps(self) -> None:
        brief, warnings = schemas.validate_brief(
            {
                "title": "  ",
                "style": "NES",
                "bpm": 300,
                "beats_per_bar": 9,
                "intro_bars": -3,
                "loop_bars": 99,
                "root_midi_pc": 25,
                "mode": "invalido",
                "chord_progression": [],
                "leitmotif_intervals": [],
                "arrangement_notes": "",
            }
        )
        self.assertEqual(brief.title, "Tema sem título")
        self.assertEqual(brief.style, "nes_8bit")
        self.assertEqual(brief.bpm, 200)
        self.assertEqual(brief.beats_per_bar, 7)
        self.assertEqual(brief.intro_bars, 0)
        self.assertEqual(brief.loop_bars, 32)
        self.assertEqual(brief.root_midi_pc, 1)
        self.assertEqual(brief.mode, "major")
        self.assertEqual(brief.chord_progression, ["I", "V", "vi", "IV"])
        self.assertGreater(len(warnings), 5)

    def test_one_shot_loop_bounds(self) -> None:
        brief, _ = schemas.validate_brief(
            {
                "title": "Vitoria",
                "style": "snes_16bit",
                "bpm": 120,
                "beats_per_bar": 4,
                "intro_bars": 0,
                "loop_bars": 30,
                "root_midi_pc": 0,
                "mode": "major",
                "chord_progression": ["I"],
                "leitmotif_intervals": [0, 4],
                "arrangement_notes": "one shot",
                "loop_type": "one_shot",
                "adaptive_layers": [],
            }
        )
        self.assertEqual(brief.loop_type, "one_shot")
        self.assertEqual(brief.loop_bars, 8)

    def test_blueprint_structural_errors(self) -> None:
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint({"brief": {}, "tracks": []})
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint({"tracks": []})
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint([])

    def test_example_blueprints_are_valid(self) -> None:
        for name in (
            "example-nes-boss.json",
            "example-snes-village.json",
            "example-genesis-street.json",
        ):
            data = load_example_blueprint(name)
            blueprint, warnings = schemas.validate_blueprint(data)
            self.assertGreater(len(blueprint.tracks), 0, name)
            errors = [issue for issue in qa.validate_composition(blueprint) if issue.severity == "error"]
            self.assertEqual(errors, [], f"{name}: {errors}")
            self.assertLessEqual(len(warnings), 2, f"{name} gerou muitos avisos de schema")

    def test_blueprint_normalizes_bad_values(self) -> None:
        data = load_example_blueprint("example-nes-boss.json")
        data["tracks"][0]["notes"][0]["pitch"] = 999
        data["tracks"][0]["nes_duty"] = 0.33
        data["tracks"][0]["pan"] = 5
        blueprint, warnings = schemas.validate_blueprint(data)
        self.assertLessEqual(blueprint.tracks[0].notes[0].pitch, 108)
        self.assertEqual(blueprint.tracks[0].nes_duty, 0.25)
        self.assertEqual(blueprint.tracks[0].pan, 1.0)
        self.assertTrue(warnings)

    def test_parse_json_content(self) -> None:
        self.assertEqual(schemas.parse_json_content({"a": 1}), {"a": 1})
        self.assertEqual(schemas.parse_json_content('```json\n{"a": 2}\n```'), {"a": 2})
        nested = 'texto antes {"a": {"b": [1, 2, {"c": "}"}]}} texto depois'
        self.assertEqual(schemas.parse_json_content(nested)["a"]["b"][2]["c"], "}")
        with self.assertRaises(schemas.SchemaError):
            schemas.parse_json_content("sem json nenhum")

    def test_json_schemas_are_strict(self) -> None:
        def walk(node: dict) -> None:
            if node.get("type") == "object":
                self.assertEqual(node.get("additionalProperties"), False)
                self.assertEqual(set(node.get("required", [])), set(node.get("properties", {}).keys()))
                for child in (node.get("properties") or {}).values():
                    walk(child)
            if node.get("type") == "array":
                walk(node["items"])

        for schema in (schemas.BRIEF_SCHEMA, schemas.BLUEPRINT_SCHEMA, schemas.CRITIQUE_SCHEMA):
            walk(schema)

    def test_slugify(self) -> None:
        self.assertEqual(schemas.slugify("Tema de Batalha — Chefe Final!"), "tema-de-batalha-chefe-final")
        self.assertEqual(schemas.slugify("   "), "tema")
        self.assertLessEqual(len(schemas.slugify("a" * 200)), 48)

    def test_style_aliases(self) -> None:
        self.assertEqual(schemas.normalize_style("Mega Drive"), "genesis_16bit")
        self.assertEqual(schemas.normalize_style("Game Boy"), "gb_8bit")
        self.assertEqual(schemas.normalize_style("snes"), "snes_16bit")
        self.assertEqual(schemas.normalize_style("???", "orchestral_theme"), "orchestral_theme")


class TestQA(unittest.TestCase):
    def test_snap_to_scale(self) -> None:
        self.assertEqual(qa.snap_to_scale(61, 0, "major"), 60)
        self.assertEqual(qa.snap_to_scale(61, 0, "minor"), 60)
        self.assertEqual(qa.snap_to_scale(66, 0, "major"), 65)
        self.assertEqual(qa.snap_to_scale(60, 0, "major"), 60)

    def test_enforce_monophonic(self) -> None:
        events = [
            schemas.NoteEvent(60, 0.0, 4.0),
            schemas.NoteEvent(62, 1.0, 4.0),
            schemas.NoteEvent(64, 1.0, 1.0),
            schemas.NoteEvent(67, 5.0, 1.0),
        ]
        fixed = qa.enforce_monophonic(events)
        self.assertEqual([note.pitch for note in fixed], [60, 64, 67])
        self.assertAlmostEqual(fixed[0].duration_beats, 1.0)
        for previous, current in zip(fixed, fixed[1:]):
            self.assertLessEqual(previous.end_beat(), current.start_beat + 1e-6)

    def test_arpeggio_expansion(self) -> None:
        notes = qa.expand_chiptune_arpeggio([60, 64, 67], 0.0, 1.0, step_beats=0.125)
        self.assertEqual(len(notes), 8)
        self.assertEqual([note.pitch for note in notes[:4]], [60, 64, 67, 60])
        self.assertEqual(notes[0].duration_beats, 0.125)
        self.assertEqual(qa.expand_chiptune_arpeggio([60], 0.0, 1.0), [])

    def test_chord_symbols(self) -> None:
        self.assertEqual(qa.parse_chord_symbol("i")["quality"], "minor")
        self.assertEqual(qa.parse_chord_symbol("bVII")["accidental"], -1)
        self.assertIsNone(qa.parse_chord_symbol("H?7"))
        self.assertEqual(qa.chord_root_pc("V", 0, "major"), 7)
        self.assertEqual(qa.chord_root_pc("bII", 0, "major"), 1)
        self.assertEqual(qa.chord_tone_pcs("i", 0, "minor"), {0, 3, 7})

    def test_sanitize_8bit_chip_limits(self) -> None:
        brief = offline_brief("teste", "nes_8bit", seed=11)
        brief.intro_bars, brief.loop_bars = 2, 8
        blueprint = compose_offline(brief)
        # injeta pistas a mais e notas fora da escala
        blueprint.tracks.extend(
            [
                schemas.TrackScore(
                    name=f"extra{i}",
                    role="pad",
                    notes=[schemas.NoteEvent(61 + i, 0.0, 1.0) for i in range(4)],
                )
                for i in range(3)
            ]
        )
        blueprint.tracks[0].notes.append(schemas.NoteEvent(61, 0.5, 0.5))
        fixed, fixes = qa.sanitize_composition(blueprint)
        self.assertLessEqual(len(fixed.tracks), 4)
        self.assertTrue(fixes)
        errors = [issue for issue in qa.validate_composition(fixed) if issue.severity == "error"]
        self.assertEqual(errors, [])
        for note in fixed.tracks[0].notes:
            self.assertIn(note.pitch % 12, qa.scale_pitch_classes(brief.root_midi_pc, brief.mode))

    def test_voice_budget_enforced(self) -> None:
        brief = offline_brief("vozes", "snes_16bit", seed=4)
        brief.intro_bars, brief.loop_bars = 0, 4
        blueprint = compose_offline(brief)
        # Aumenta artificialmente a polifonia: 12 vozes simultâneas no compasso 1.
        for index in range(12):
            blueprint.tracks[0].notes.append(
                schemas.NoteEvent(pitch=60 + index, start_beat=1.0, duration_beats=2.0)
            )
        fixed, fixes = qa.sanitize_composition(blueprint)
        issues = qa.validate_composition(fixed)
        polyphony = [issue for issue in issues if issue.code == "polyphony"]
        self.assertEqual(polyphony, [], f"orçamento de vozes não aplicado: {polyphony}")
        self.assertTrue(fixes)

    def test_all_styles_validate_after_sanitize(self) -> None:
        for style in schemas.STYLES:
            brief = offline_brief(f"teste {style}", style, seed=5)
            brief.intro_bars, brief.loop_bars = 2, 4
            blueprint, _ = qa.sanitize_composition(compose_offline(brief))
            issues = qa.validate_composition(blueprint)
            errors = [issue for issue in issues if issue.severity == "error"]
            self.assertEqual(errors, [], f"{style}: {[issue.message for issue in errors]}")
            report = qa.score_issues(issues)
            self.assertGreaterEqual(report["score"], 90, style)

    def test_repair_plan_mentions_errors(self) -> None:
        brief = offline_brief("x", "nes_8bit", seed=2)
        blueprint = compose_offline(brief)
        blueprint.tracks[0].notes.append(
            schemas.NoteEvent(61, 0.0, 1.0)  # fora da escala
        )
        issues = qa.validate_composition(blueprint)
        suggestions = qa.repair_plan(issues)
        self.assertTrue(any("escala" in suggestion for suggestion in suggestions))

    def test_music_stats(self) -> None:
        brief = offline_brief("stats", "genesis_16bit", seed=1)
        brief.intro_bars, brief.loop_bars = 1, 2
        blueprint, _ = qa.sanitize_composition(compose_offline(brief))
        stats = qa.music_stats(blueprint)
        self.assertEqual(stats["style"], "genesis_16bit")
        self.assertGreater(stats["notes"], 0)
        self.assertGreater(stats["duration_seconds"], 0)
        self.assertLessEqual(stats["peak_polyphony"], schemas.STYLE_PROFILE["genesis_16bit"]["max_voices"])


if __name__ == "__main__":
    unittest.main()
