"""Contratos (schemas/timing), harmonia e guardrails determinísticos (QA)."""

from __future__ import annotations

import unittest

from _util import load_example_blueprint
from music_agent import qa, schemas
from music_agent.compose_offline import compose_offline
from music_agent.prompts import offline_brief


class TestSchemas(unittest.TestCase):
    def test_repair_clamps_but_strict_rejects(self) -> None:
        data = {
            "title": "  ",
            "style": "NES",
            "bpm": 300,
            "beats_per_bar": 13,
            "beat_unit": 4,
            "intro_bars": -3,
            "loop_bars": 99,
            "root_midi_pc": 25,
            "mode": "invalido",
            "chord_progression": [],
            "leitmotif_intervals": [],
            "arrangement_notes": "",
        }
        brief, adjustments = schemas.validate_brief(data)
        self.assertEqual(brief.title, "Tema sem título")
        self.assertEqual(brief.style, "nes_8bit")
        self.assertEqual(brief.bpm, 200)
        self.assertEqual(brief.beats_per_bar, 12)
        self.assertEqual(brief.intro_bars, 0)
        self.assertEqual(brief.loop_bars, 64)
        self.assertEqual(brief.root_midi_pc, 11)
        self.assertEqual(brief.mode, "major")
        self.assertEqual(brief.chord_progression, ["I", "V", "vi", "IV"])
        self.assertGreater(len(adjustments), 5)
        with self.assertRaises(schemas.SchemaError):
            schemas.require_brief(data)

    def test_strict_rejects_missing_and_non_finite(self) -> None:
        good = {
            "title": "x",
            "style": "nes_8bit",
            "bpm": 120,
            "beats_per_bar": 4,
            "beat_unit": 4,
            "intro_bars": 0,
            "loop_bars": 4,
            "root_midi_pc": 0,
            "mode": "major",
            "chord_progression": ["I"],
            "leitmotif_intervals": [0, 4],
            "arrangement_notes": "x",
            "loop_type": "loop",
            "adaptive_layers": [],
        }
        schemas.require_brief(good)
        for key in ("title", "style", "bpm", "mode", "chord_progression"):
            broken = dict(good)
            broken.pop(key)
            with self.assertRaises(schemas.SchemaError, msg=key):
                schemas.require_brief(broken)
        for value in (float("nan"), float("inf")):
            broken = dict(good, bpm=value)
            with self.assertRaises(schemas.SchemaError):
                schemas.require_brief(broken)

    def test_one_shot_and_loop_limits(self) -> None:
        base = {
            "title": "Vitoria",
            "style": "snes_16bit",
            "bpm": 120,
            "beats_per_bar": 4,
            "beat_unit": 4,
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
        brief, adjustments = schemas.validate_brief(dict(base))
        self.assertEqual(brief.loop_type, "one_shot")
        self.assertEqual(brief.loop_bars, 30)
        self.assertFalse([item for item in adjustments if item["path"] == "brief.loop_bars"])

    def test_blueprint_structural_errors_and_repair(self) -> None:
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint({"brief": {}, "tracks": []})
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint({"tracks": []})
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint([])
        data = load_example_blueprint("example-nes-boss.json")
        data["tracks"][0]["notes"][0]["pitch"] = 999
        data["tracks"][0]["nes_duty"] = 0.33
        data["tracks"][0]["pan"] = 5
        blueprint, warnings = schemas.validate_blueprint(data)
        self.assertLessEqual(blueprint.tracks[0].notes[0].pitch, 108)
        self.assertEqual(blueprint.tracks[0].nes_duty, 0.25)
        self.assertEqual(blueprint.tracks[0].pan, 1.0)
        self.assertTrue(warnings)
        # Estrito rejeita os mesmos valores.
        with self.assertRaises(schemas.SchemaError):
            schemas.validate_blueprint(data, repair=False)

    def test_example_blueprints_validate(self) -> None:
        for name in (
            "example-nes-boss.json",
            "example-snes-village.json",
            "example-genesis-street.json",
        ):
            data = load_example_blueprint(name)
            blueprint = schemas.require_blueprint(data)
            blueprint, _ = qa.sanitize_composition(blueprint)
            errors = [issue for issue in qa.validate_composition(blueprint) if issue.severity == "error"]
            self.assertEqual(errors, [], f"{name}: {errors}")

    def test_meter_helpers(self) -> None:
        def make(numerator: int, denominator: int) -> schemas.MusicalBrief:
            return schemas.MusicalBrief(
                title="m", style="snes_16bit", bpm=120,
                beats_per_bar=numerator, beat_unit=denominator, intro_bars=2, loop_bars=4,
            )

        self.assertEqual(schemas.quarter_beats_per_bar(make(4, 4)), 4.0)
        self.assertEqual(schemas.quarter_beats_per_bar(make(3, 4)), 3.0)
        self.assertEqual(schemas.quarter_beats_per_bar(make(6, 8)), 3.0)
        self.assertEqual(schemas.quarter_beats_per_bar(make(7, 8)), 3.5)
        self.assertEqual(schemas.total_beats(make(6, 8)), 18.0)

    def test_chord_functions(self) -> None:
        self.assertEqual(qa.chord_root_pc("V", 0, "major"), 7)
        # Em mixolídio, VII é o Si♭ diatônico; bVII (Lá) é alteração explícita.
        self.assertEqual(qa.chord_root_pc("VII", 0, "mixolydian"), 10)
        self.assertEqual(qa.chord_root_pc("bVII", 0, "mixolydian"), 9)
        self.assertEqual(qa.chord_root_pc("II", 0, "phrygian_dominant"), 1)
        self.assertTrue(qa.chord_supported("i", "pentatonic_minor"))
        self.assertFalse(qa.chord_supported("VII", "pentatonic_minor"))
        seventh = qa.chord_tone_pcs("V7", 0, "major")
        self.assertIn(5, seventh)  # Fá, a sétima de G7
        sus = qa.chord_tone_pcs("Isus4", 0, "major")
        self.assertIn(5, sus)
        self.assertNotIn(4, sus)
        # Sem sufixo, a qualidade é a diatônica do grau.
        self.assertEqual(qa.chord_root_pc("vii", 0, "locrian"), 10)
        tones = qa.chord_tone_pcs("v", 0, "locrian")
        self.assertTrue(tones.issubset(qa.scale_pitch_classes(0, "locrian") | {0}))

    def test_parse_and_schema_strictness(self) -> None:
        self.assertEqual(schemas.parse_json_content({"a": 1}), {"a": 1})
        self.assertEqual(schemas.parse_json_content('```json\n{"a": 2}\n```'), {"a": 2})
        nested = 'texto antes {"a": {"b": [1, 2, {"c": "}"}]}} texto depois'
        self.assertEqual(schemas.parse_json_content(nested)["a"]["b"][2]["c"], "}")
        with self.assertRaises(schemas.SchemaError):
            schemas.parse_json_content("sem json nenhum")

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
        self.assertIn("beat_unit", schemas.BRIEF_SCHEMA["properties"])
        self.assertIn("arp_step_beats", schemas.BLUEPRINT_SCHEMA["properties"]["tracks"]["items"]["properties"])

    def test_slugify_and_aliases(self) -> None:
        self.assertEqual(schemas.slugify("Tema de Batalha — Chefe Final!"), "tema-de-batalha-chefe-final")
        self.assertEqual(schemas.slugify("   "), "tema")
        self.assertLessEqual(len(schemas.slugify("a" * 200)), 48)
        self.assertEqual(schemas.normalize_style("Mega Drive"), "genesis_16bit")
        self.assertEqual(schemas.normalize_style("Game Boy"), "gb_8bit")
        self.assertEqual(schemas.normalize_style("snes"), "snes_16bit")


class TestQA(unittest.TestCase):
    def test_snap_and_range_intersection(self) -> None:
        self.assertEqual(qa.snap_to_scale(61, 0, "major"), 60)
        self.assertEqual(qa.snap_to_scale(66, 0, "major"), 65)
        fixed = qa.snap_pitch_into_range(35, 2, "major", 36, 60)
        self.assertIn(fixed % 12, qa.scale_pitch_classes(2, "major"))
        self.assertTrue(36 <= fixed <= 60)
        low = qa.snap_pitch_into_range(30, 2, "major", 36, 60)
        self.assertTrue(36 <= low <= 60 and low % 12 in qa.scale_pitch_classes(2, "major"))

    def test_monophonic_and_percussion(self) -> None:
        events = [
            schemas.NoteEvent(60, 0.0, 4.0),
            schemas.NoteEvent(62, 1.0, 4.0),
            schemas.NoteEvent(64, 1.0, 1.0),
            schemas.NoteEvent(67, 5.0, 1.0),
        ]
        fixed = qa.enforce_monophonic(events)
        self.assertEqual([note.pitch for note in fixed], [60, 64, 67])
        self.assertAlmostEqual(fixed[0].duration_beats, 1.0)
        kicks = [schemas.NoteEvent(36, 0.0, 0.25), schemas.NoteEvent(36, 2.0, 0.25)]
        snares = [schemas.NoteEvent(38, 1.0, 0.25), schemas.NoteEvent(38, 3.0, 0.25)]
        hats = [schemas.NoteEvent(42, index * 0.5, 0.1) for index in range(8)]
        percussion = qa.enforce_percussion(kicks + snares + hats)
        pitches = {note.pitch for note in percussion}
        self.assertIn(36, pitches)
        self.assertIn(38, pitches)

    def test_arpeggio_step_and_idempotence(self) -> None:
        notes = qa.expand_chiptune_arpeggio([60, 64, 67], 0.0, 1.0, step_beats=0.125)
        self.assertEqual(len(notes), 8)
        self.assertEqual([note.pitch for note in notes[:4]], [60, 64, 67, 60])
        self.assertEqual(qa.expand_chiptune_arpeggio([60], 0.0, 1.0), [])
        brief = offline_brief("chefe 8-bit", "nes_8bit", seed=3)
        brief.intro_bars, brief.loop_bars = 0, 8
        comp = compose_offline(brief)
        arp = next(track for track in comp.tracks if track.chords_for_arp)
        arp.arp_step_beats = 0.25
        once, fixes = qa.sanitize_composition(comp)
        self.assertTrue(fixes)
        expanded = once.notes_by_beat()
        twice, fixes2 = qa.sanitize_composition(once)
        self.assertEqual(twice.notes_by_beat(), expanded)
        self.assertFalse([item for item in fixes2 if "arpejo" in item["message"]])

    def test_nested_chip_limits_and_pan(self) -> None:
        brief = offline_brief("teste", "nes_8bit", seed=11)
        brief.intro_bars, brief.loop_bars = 2, 8
        blueprint = compose_offline(brief)
        blueprint.tracks.extend(
            [
                schemas.TrackScore(
                    name=f"extra{i}",
                    role="strings",
                    notes=[schemas.NoteEvent(61 + i, 0.0, 1.0) for i in range(4)],
                )
                for i in range(3)
            ]
        )
        blueprint.tracks[0].notes.append(schemas.NoteEvent(61, 0.5, 0.5))
        fixed, fixes = qa.sanitize_composition(blueprint)
        self.assertLessEqual(len(fixed.tracks), 4)
        self.assertTrue(fixes)
        self.assertNotIn("strings", {track.role for track in fixed.tracks})
        for track in fixed.tracks:
            self.assertEqual(track.pan, 0.0)
        errors = [issue for issue in qa.validate_composition(fixed) if issue.severity == "error"]
        self.assertEqual(errors, [])

    def test_gb_valid_pan_is_preserved(self) -> None:
        brief = offline_brief("game boy", "gb_8bit", seed=2)
        brief.intro_bars, brief.loop_bars = 0, 4
        blueprint = compose_offline(brief)
        blueprint.tracks[0].pan = -1.0
        blueprint.tracks[1].pan = 1.0
        fixed, _ = qa.sanitize_composition(blueprint)
        pans = {track.role: track.pan for track in fixed.tracks}
        self.assertEqual(pans["lead"], -1.0)
        self.assertEqual(pans["harmony_arp"], 1.0)

    def test_unsupported_role_is_not_become_drums(self) -> None:
        brief = offline_brief("nes", "nes_8bit", seed=1)
        brief.intro_bars, brief.loop_bars = 0, 4
        comp = compose_offline(brief)
        comp.tracks.append(
            schemas.TrackScore(
                name="Cordas",
                role="strings",
                notes=[schemas.NoteEvent(64, 0.0, 1.0)],
            )
        )
        fixed, fixes = qa.sanitize_composition(comp)
        self.assertNotIn("Cordas", {track.name for track in fixed.tracks})
        self.assertTrue(any("Cordas" in item.get("path", "") or "Cordas" in item["message"] for item in fixes))

    def test_voice_budget_and_dac(self) -> None:
        brief = offline_brief("vozes", "snes_16bit", seed=4)
        brief.intro_bars, brief.loop_bars = 0, 4
        blueprint = compose_offline(brief)
        for index in range(12):
            blueprint.tracks[0].notes.append(
                schemas.NoteEvent(pitch=60 + index, start_beat=1.0, duration_beats=2.0)
            )
        fixed, fixes = qa.sanitize_composition(blueprint)
        self.assertTrue(fixes)
        polyphony = [issue for issue in qa.validate_composition(fixed) if issue.code == "polyphony"]
        self.assertEqual(polyphony, [])
        genesis = offline_brief("genesis", "genesis_16bit", seed=1)
        genesis.intro_bars, genesis.loop_bars = 0, 4
        gcomp = compose_offline(genesis)
        self.assertLessEqual(len(gcomp.tracks), 6)
        self.assertLessEqual(
            len([track for track in gcomp.tracks if track.role != "drums"]), 5
        )

    def test_all_styles_and_meters_validate(self) -> None:
        for style in schemas.STYLES:
            for numerator, denominator in ((4, 4), (3, 4), (6, 8), (5, 4), (7, 8)):
                brief = offline_brief(f"teste {style}", style, seed=5)
                brief.beats_per_bar, brief.beat_unit = numerator, denominator
                brief.intro_bars, brief.loop_bars = 2, 8
                blueprint, _ = qa.sanitize_composition(compose_offline(brief))
                errors = [issue for issue in qa.validate_composition(blueprint) if issue.severity == "error"]
                self.assertEqual(
                    errors, [], f"{style} {numerator}/{denominator}: {[issue.message for issue in errors]}"
                )
                self.assertGreaterEqual(qa.score_issues(qa.validate_composition(blueprint))["score"], 90)

    def test_motif_intervals_are_real_semitones(self) -> None:
        brief = offline_brief("motivo", "nes_8bit", seed=4)
        brief.mode, brief.root_midi_pc = "major", 0
        brief.leitmotif_intervals = [0, 4, 7, 12]
        brief.intro_bars, brief.loop_bars = 0, 4
        comp, _ = qa.sanitize_composition(compose_offline(brief))
        lead = next(track for track in comp.tracks if track.role == "lead")
        first_phrase = sorted(lead.notes, key=lambda note: note.start_beat)[:4]
        intervals = [note.pitch - first_phrase[0].pitch for note in first_phrase]
        self.assertEqual(intervals, [0, 4, 7, 12])

    def test_repair_plan_and_stats(self) -> None:
        brief = offline_brief("x", "nes_8bit", seed=2)
        blueprint = compose_offline(brief)
        blueprint.tracks[0].notes.append(schemas.NoteEvent(61, 0.0, 1.0))
        suggestions = qa.repair_plan(qa.validate_composition(blueprint))
        self.assertTrue(any("escala" in suggestion for suggestion in suggestions))
        stats = qa.music_stats(qa.sanitize_composition(compose_offline(brief))[0])
        self.assertEqual(stats["style"], "nes_8bit")
        self.assertGreater(stats["notes"], 0)


class TestNoNaNJson(unittest.TestCase):
    def test_pipeline_rejects_nan(self) -> None:
        from music_agent import pipeline

        path = __import__("tempfile").NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        path.write('{"brief": {"bpm": NaN}}')
        path.close()
        try:
            with self.assertRaises(schemas.SchemaError):
                pipeline.load_json(path.name)
        finally:
            __import__("os").unlink(path.name)


if __name__ == "__main__":
    unittest.main()
