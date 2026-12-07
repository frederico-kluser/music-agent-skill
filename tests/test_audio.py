"""Testes de WAV/smpl/cue, MIDI, síntese DSP e pós-produção."""

from __future__ import annotations

import math
import struct
import unittest

import numpy as np
from _util import TempDirTestCase
from music_agent import audio, dsp, midiio, wavio
from music_agent.compose_offline import compose_offline
from music_agent.prompts import offline_brief
from music_agent.qa import sanitize_composition


def _test_tone(sr: int = 22050, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(sr * seconds), dtype=np.float32) / sr
    left = 0.4 * np.sin(2 * math.pi * 220 * t)
    right = 0.4 * np.sin(2 * math.pi * 330 * t)
    return np.stack([left, right], axis=1).astype(np.float32)


class TestWavIO(TempDirTestCase):
    def test_smpl_and_cue_roundtrip(self) -> None:
        audio_in = _test_tone()
        path = self.tmp / "loop.wav"
        wavio.write_wav(path, audio_in, 22050, loop_start=500, loop_end=8000, cue_markers=True)
        restored, sr, info = wavio.read_wav(path)
        self.assertEqual(sr, 22050)
        self.assertEqual(info["smpl"]["loop_start"], 500)
        self.assertEqual(info["smpl"]["loop_end"], 8000)
        self.assertEqual(info["smpl"]["num_loops"], 1)
        self.assertEqual([cue["position"] for cue in info["cue_points"]], [500, 8000])
        self.assertEqual(restored.shape, audio_in.shape)
        self.assertLess(float(np.max(np.abs(restored - audio_in))), 1e-3)

    def test_wav_chunks_are_well_formed(self) -> None:
        path = self.tmp / "x.wav"
        wavio.write_wav(path, _test_tone(seconds=0.2), 22050)
        raw = path.read_bytes()
        self.assertEqual(raw[:4], b"RIFF")
        riff_size = struct.unpack_from("<I", raw, 4)[0]
        self.assertEqual(riff_size, len(raw) - 8)
        self.assertEqual(raw[8:12], b"WAVE")
        self.assertIn(b"data", raw)
        self.assertNotIn(b"smpl", raw)

    def test_loop_seconds(self) -> None:
        path = self.tmp / "loop.wav"
        wavio.write_wav(path, _test_tone(), 22050, loop_start=1000, loop_end=11000)
        info = wavio.loop_seconds(path)
        self.assertTrue(info["has_loop"])
        self.assertEqual(info["rpgmaker_loopstart"], 1000)
        # loop_end é inclusivo: contagem = end - start + 1
        self.assertEqual(info["rpgmaker_looplength"], 10001)
        self.assertAlmostEqual(info["loop_start_seconds"], 1000 / 22050, places=5)
        self.assertAlmostEqual(info["loop_length_seconds"], 10001 / 22050, places=5)

    def test_invalid_wav(self) -> None:
        with self.assertRaises(wavio.WavError):
            wavio.decode_wav(b"nope")
        with self.assertRaises(wavio.WavError):
            wavio.decode_wav(b"RIFF\x00\x00\x00\x00WAVE")

    def test_mono_input_becomes_stereo(self) -> None:
        path = self.tmp / "f.wav"
        mono = 0.3 * np.sin(np.arange(2205, dtype=np.float32) / 22050 * 2 * math.pi * 440)
        wavio.write_wav(path, mono, 22050)
        restored, _sr, info = wavio.read_wav(path)
        self.assertEqual(restored.shape[1], 2)
        self.assertEqual(info["channels"], 2)


class TestMidi(TempDirTestCase):
    def _blueprint(self):
        brief = offline_brief("midi test", "snes_16bit", seed=2)
        brief.intro_bars, brief.loop_bars = 1, 2
        return sanitize_composition(compose_offline(brief))[0]

    def test_type1_header_and_tracks(self) -> None:
        blueprint = self._blueprint()
        path = midiio.write_midi(blueprint, self.tmp / "t.mid", repeat_loop_twice=False)
        raw = path.read_bytes()
        header = midiio.parse_headers(raw)
        self.assertEqual(header["format"], 1)
        self.assertEqual(header["division"], midiio.TPQ)
        self.assertEqual(header["tracks"], len(blueprint.tracks) + 1)
        self.assertTrue(raw.endswith(b"\xff\x2f\x00"))

    def test_repeat_loop_twice_increases_size(self) -> None:
        blueprint = self._blueprint()
        once = midiio.write_midi(blueprint, self.tmp / "once.mid", repeat_loop_twice=False).read_bytes()
        twice = midiio.write_midi(blueprint, self.tmp / "twice.mid", repeat_loop_twice=True).read_bytes()
        self.assertGreater(len(twice), len(once))

    def test_channel_allocation_never_uses_drum_channel_for_melody(self) -> None:
        blueprint = self._blueprint()
        channels = midiio._channel_allocation([track for track in blueprint.tracks if track.notes])
        drum_indexes = [index for index, track in enumerate([t for t in blueprint.tracks if t.notes]) if track.role == "drums"]
        for index, channel in channels.items():
            if index in drum_indexes:
                self.assertEqual(channel, 9)
            else:
                self.assertNotEqual(channel, 9)

    def test_stems(self) -> None:
        blueprint = self._blueprint()
        written = midiio.write_midi_stems(blueprint, self.tmp / "stems", stem="tema")
        self.assertTrue(written)
        for path in written:
            midiio.parse_headers(path.read_bytes())

    def test_varlen(self) -> None:
        self.assertEqual(midiio._varlen(0), b"\x00")
        self.assertEqual(midiio._varlen(0x7F), b"\x7f")
        self.assertEqual(midiio._varlen(0x80), b"\x81\x00")
        self.assertEqual(midiio._varlen(0x3FFF), b"\xff\x7f")


class TestDSP(TempDirTestCase):
    def test_generators_are_finite(self) -> None:
        generators = [
            dsp.render_pulse(440.0, 0.2, duty=0.125),
            dsp.render_pulse(440.0, 0.2, duty=0.25),
            dsp.render_pulse(440.0, 0.2, duty=0.5),
            dsp.render_triangle(110.0, 0.2),
            dsp.render_noise(0.1, rate_hz=9000.0),
            dsp.render_noise(0.1, rate_hz=9000.0, metallic=True),
            dsp.render_wave_channel(220.0, 0.2, "saw"),
            dsp.render_fm(220.0, 0.2, preset="slap_bass"),
            dsp.render_wavetable(220.0, 0.2, preset="harp"),
            dsp.render_drum(36, 0.1, "nes_8bit"),
            dsp.render_drum(38, 0.1, "genesis_16bit"),
            dsp.render_drum(42, 0.05, "orchestral_theme"),
        ]
        for signal in generators:
            self.assertTrue(np.isfinite(signal).all())
            self.assertGreater(len(signal), 0)
            self.assertLessEqual(float(np.max(np.abs(signal))), 1.5)

    def test_render_all_styles_with_bounds(self) -> None:
        for style in ("nes_8bit", "gb_8bit", "genesis_16bit", "snes_16bit", "orchestral_theme"):
            brief = offline_brief(f"render {style}", style, seed=9)
            brief.intro_bars, brief.loop_bars = 1, 2
            blueprint, _ = sanitize_composition(compose_offline(brief))
            result = dsp.render_composition(blueprint, 16000)
            audio = result["audio"]
            self.assertEqual(audio.shape[1], 2)
            self.assertTrue(np.isfinite(audio).all())
            self.assertGreater(float(np.max(np.abs(audio))), 0.05)
            self.assertLessEqual(float(np.max(np.abs(audio))), 1.0)
            self.assertGreater(result["duration"], 1.0)
            self.assertIsNotNone(result["loop_start"])
            self.assertLess(result["loop_start"], result["loop_end"])
            # a emenda do loop deve ser praticamente contínua
            mono = np.mean(audio, axis=1)
            jump = abs(float(mono[result["loop_end"]]) - float(mono[result["loop_start"]]))
            self.assertLess(jump, 0.5, f"{style}: clique na emenda do loop ({jump:.3f})")

    def test_determinism(self) -> None:
        brief = offline_brief("determinismo dsp", "gb_8bit", seed=3)
        brief.intro_bars, brief.loop_bars = 0, 2
        blueprint, _ = sanitize_composition(compose_offline(brief))
        first = dsp.render_composition(blueprint, 22050)["audio"]
        second = dsp.render_composition(blueprint, 22050)["audio"]
        np.testing.assert_array_equal(first, second)

    def test_wrap_around_for_reverb_styles(self) -> None:
        brief = offline_brief("wrap", "snes_16bit", seed=3)
        brief.intro_bars, brief.loop_bars = 1, 2
        blueprint, _ = sanitize_composition(compose_offline(brief))
        result = dsp.render_composition(blueprint, 16000)
        self.assertTrue(result["wrap"])
        sr = result["sr"]
        intro_frames = int(round(brief.intro_bars * brief.beats_per_bar * 60.0 / brief.bpm * sr))
        loop_frames = int(round(brief.loop_bars * brief.beats_per_bar * 60.0 / brief.bpm * sr))
        self.assertAlmostEqual(result["loop_start"], intro_frames + loop_frames, delta=2)
        self.assertAlmostEqual(result["loop_end"], len(result["audio"]) - 1, delta=2)

    def test_one_shot_has_no_loop(self) -> None:
        brief = offline_brief("vitoria", "nes_8bit", seed=1)
        brief.intro_bars, brief.loop_bars = 0, 2
        brief.loop_type = "one_shot"
        blueprint, _ = sanitize_composition(compose_offline(brief))
        result = dsp.render_composition(blueprint, 16000)
        self.assertIsNone(result["loop_start"])
        self.assertIsNone(result["loop_end"])

    def test_stems(self) -> None:
        brief = offline_brief("stems", "snes_16bit", seed=8)
        brief.intro_bars, brief.loop_bars = 0, 2
        blueprint, _ = sanitize_composition(compose_offline(brief))
        result = dsp.render_composition(blueprint, 16000, stems=True)
        self.assertGreaterEqual(len(result["stems"]), 2)
        for stem in result["stems"].values():
            self.assertEqual(stem.shape, result["audio"].shape)


class TestAudioProcessing(TempDirTestCase):
    def test_measure_audio(self) -> None:
        tone = _test_tone(seconds=1.0)
        stats = audio.measure_audio(tone, 22050, loop_start=0, loop_end=len(tone) - 1)
        self.assertGreater(stats["peak_dbfs"], -20)
        self.assertEqual(stats["clipping_samples"], 0)
        self.assertGreater(stats["spectral_centroid_hz"], 100)
        self.assertLessEqual(stats["stereo_correlation"], 1.0)
        self.assertIsNotNone(stats["seam_click"])
        identical = np.repeat(tone[:, :1], 2, axis=1)
        stats_same = audio.measure_audio(identical, 22050)
        self.assertAlmostEqual(stats_same["stereo_correlation"], 1.0, places=2)

    def test_offline_critique(self) -> None:
        path = self.tmp / "x.wav"
        wavio.write_wav(path, _test_tone(), 22050, loop_start=0, loop_end=2204)
        critique = audio.offline_critique(path)
        self.assertIn("approved", critique)
        self.assertTrue(1 <= critique["score_1_to_10"] <= 10)
        self.assertEqual(critique["source"], "offline")
        self.assertIn("measured", critique)

    def test_clipping_detected(self) -> None:
        loud = np.clip(_test_tone() * 4.0, -1.0, 1.0)
        stats = audio.measure_audio(loud, 22050)
        self.assertGreater(stats["clipping_samples"], 0)
        critique_path = self.tmp / "loud.wav"
        wavio.write_wav(critique_path, loud, 22050)
        critique = audio.offline_critique(critique_path)
        self.assertFalse(critique["approved"])
        self.assertTrue(critique["actionable_fixes"])

    def test_seam_metric(self) -> None:
        mono = np.zeros(1000, dtype=np.float32)
        self.assertLess(audio.seam_click_metric(mono, 100, 500), 0.01)
        mono[499] = 0.9
        self.assertGreater(audio.seam_click_metric(mono, 100, 500), 0.1)

    def test_vorbis_comment_parser_rejects_non_ogg(self) -> None:
        path = self.tmp / "fake.ogg"
        path.write_bytes(b"not ogg")
        self.assertEqual(audio.read_vorbis_comments(path), {})

    def test_detect_loop_on_periodic_signal(self) -> None:
        sr = 16000
        period = 2.0
        total = period * 3
        t = np.arange(int(sr * total), dtype=np.float32) / sr
        envelope = np.exp(-5.0 * np.mod(t, period))
        signal = (0.3 * np.sin(2 * math.pi * 220 * t) * envelope).astype(np.float32)
        path = self.tmp / "periodic.wav"
        wavio.write_wav(path, np.stack([signal, signal], axis=1), sr)
        result = audio.detect_loop(path, min_seconds=1.0, max_seconds=2.8)
        best = result["best"]
        self.assertIsNotNone(best)
        self.assertGreater(best["end"], best["start"])
        self.assertGreater(best["length_seconds"], 0.5)

    @unittest.skipUnless(audio.has_ffmpeg(), "FFmpeg não instalado")
    def test_loudnorm_and_ogg_tags(self) -> None:
        path = self.tmp / "in.wav"
        wavio.write_wav(path, _test_tone(seconds=2.0), 22050)
        measured = audio.measure_loudness(path)
        self.assertTrue(measured.get("available"), measured.get("reason"))
        out = self.tmp / "out.wav"
        result = audio.loudnorm_two_pass(path, out, sr=22050)
        self.assertTrue(result.get("available"), result.get("reason"))
        self.assertTrue(out.exists())
        ogg = audio.export_ogg(out, self.tmp / "out.ogg", loop_start=123, loop_length=456, sr=22050, normalize=False)
        self.assertTrue(ogg.get("available"), ogg.get("reason"))
        self.assertEqual(ogg["comments"].get("LOOPSTART"), "123")
        self.assertEqual(ogg["comments"].get("LOOPLENGTH"), "456")
        self.assertTrue(ogg["loop_tags_ok"])

    @unittest.skipUnless(audio.has_ffmpeg(), "FFmpeg não instalado")
    def test_critic_excerpt(self) -> None:
        path = self.tmp / "in.wav"
        wavio.write_wav(path, _test_tone(seconds=3.0), 22050)
        excerpt = audio.make_critic_excerpt(path, self.tmp / "excerpt.mp3", max_seconds=1.0)
        self.assertEqual(excerpt.suffix, ".mp3")
        self.assertGreater(excerpt.stat().st_size, 1000)
        self.assertLess(excerpt.stat().st_size, path.stat().st_size)

    def test_find_soundfont_explicit_missing(self) -> None:
        self.assertIsNone(audio.find_soundfont(self.tmp / "nao-existe.sf2"))

    @unittest.skipUnless(audio.has_ffmpeg(), "FFmpeg não instalado")
    def test_convert_to_wav(self) -> None:
        import wave as wave_module

        source = self.tmp / "tone.wav"
        wavio.write_wav(source, _test_tone(seconds=1.0), 22050)
        mp3 = self.tmp / "tone.mp3"
        result = audio._run(
            ["ffmpeg", "-y", "-hide_banner", "-i", str(source), "-b:a", "96k", str(mp3)], timeout=120
        )
        if result.returncode != 0 or not mp3.exists():
            self.skipTest("FFmpeg sem encoder MP3 disponível")
        wav = audio.convert_to_wav(mp3, self.tmp / "tone2.wav", sr=44100)
        self.assertTrue(wav.exists())
        with wave_module.open(str(wav), "rb") as handle:
            self.assertEqual(handle.getframerate(), 44100)
            self.assertEqual(handle.getnchannels(), 2)

    def test_detect_loop_default_cap(self) -> None:
        """Sem max_seconds, o detector não deve degenerar em (0, fim da faixa)."""
        sr = 16000
        period = 2.0
        total = 8.0
        t = np.arange(int(sr * total), dtype=np.float32) / sr
        envelope = np.exp(-5.0 * np.mod(t, period))
        signal = (0.3 * np.sin(2 * math.pi * 220 * t) * envelope).astype(np.float32)
        path = self.tmp / "long.wav"
        wavio.write_wav(path, np.stack([signal, signal], axis=1), sr)
        result = audio.detect_loop(path, min_seconds=1.0)
        best = result["best"]
        self.assertIsNotNone(best)
        self.assertLess(best["end"], len(signal) - 1)
        self.assertGreater(best["length_seconds"], 0.5)


if __name__ == "__main__":
    unittest.main()
