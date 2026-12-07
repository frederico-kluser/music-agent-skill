"""Áudio: RIFF/loop, métricas, masterização, OGG, detector e MIDI."""

from __future__ import annotations

import math
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from _util import TempDirTestCase
from music_agent import audio, dsp, midiio, pipeline, qa, schemas, wavio
from music_agent.compose_offline import compose_offline
from music_agent.prompts import offline_brief


def tone(sr: int, seconds: float = 1.0, freq: float = 220.0) -> np.ndarray:
    t = np.arange(int(sr * seconds), dtype=np.float32) / sr
    signal = np.sin(2 * math.pi * freq * t).astype(np.float32) * 0.4
    return np.stack([signal, signal], axis=1)


def riff_with_extra_chunk(sr: int = 24000) -> bytes:
    """WAV PCM24 mono com fmt/data e um chunk desconhecido (preservação)."""
    frames = 100
    pcm = b"".join(struct.pack("<i", int(value))[:3] for value in range(frames))
    fmt = struct.pack("<HHIIHH", 1, 1, sr, sr * 3, 3, 24)
    extra = b"TEST" + b"payload"
    body = (
        b"fmt " + struct.pack("<I", len(fmt)) + fmt
        + b"data" + struct.pack("<I", len(pcm)) + pcm
        + b"TEST" + struct.pack("<I", len(extra)) + extra
    )
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


class TestWavIo(TempDirTestCase):
    def test_smpl_cue_and_roundtrip(self) -> None:
        sr = 22050
        audio_in = tone(sr)
        path = self.tmp / "loop.wav"
        wavio.write_wav(path, audio_in, sr, loop_start=1000, loop_end=12000, cue_markers=True)
        restored, sr2, info = wavio.read_wav(path)
        self.assertEqual(sr2, sr)
        self.assertEqual(info["smpl"]["loop_start"], 1000)
        self.assertEqual(info["smpl"]["loop_end"], 12000)
        self.assertEqual(len(info["cue_points"]), 2)
        self.assertEqual({cue["label"] for cue in info["cue_points"]}, {"LOOP_START", "LOOP_END"})
        self.assertTrue(all(cue["sample"] == cue["sample_offset"] for cue in info["cue_points"]))
        self.assertLess(float(np.max(np.abs(restored - audio_in))), 1e-3)
        loop = wavio.loop_seconds(path)
        self.assertEqual(loop["rpgmaker_looplength"], 11001)
        self.assertEqual(loop["loop_end_exclusive"], 12001)

    def test_mark_preserves_pcm_and_unknown_chunks(self) -> None:
        path = self.tmp / "pcm24.wav"
        path.write_bytes(riff_with_extra_chunk())
        before = wavio.data_sha256(path)
        marked = wavio.mark_loop_metadata(path, 10, 89, cue_markers=True)
        self.assertEqual(before, wavio.data_sha256(path))
        meta = wavio.read_metadata(path)
        self.assertEqual(meta["bits"], 24)
        self.assertEqual(meta["channels"], 1)
        self.assertIn("TEST", meta["chunks"])
        self.assertEqual(meta["smpl"]["loop_start"], 10)
        self.assertEqual(meta["smpl"]["loop_end"], 89)
        self.assertEqual(marked["loop_length"], 80)
        # segunda aplicação substitui os metadados, sem duplicar.
        wavio.mark_loop_metadata(path, 20, 80, cue_markers=True)
        meta2 = wavio.read_metadata(path)
        self.assertEqual(meta2["smpl"]["loop_start"], 20)
        self.assertIn("TEST", meta2["chunks"])
        self.assertEqual(len(meta2["cue_points"]), 2)

    def test_mark_out_of_bounds_fails_without_touching_file(self) -> None:
        path = self.tmp / "x.wav"
        wavio.write_wav(path, tone(8000, 0.1), 8000)
        original = path.read_bytes()
        with self.assertRaises(wavio.WavError):
            wavio.mark_loop_metadata(path, 0, 10_000)
        self.assertEqual(original, path.read_bytes())
        with self.assertRaises(wavio.WavError):
            wavio.write_wav(path, tone(8000, 0.1), 8000, loop_start=10, loop_end=5)

    def test_decode_rejects_invalid(self) -> None:
        with self.assertRaises(wavio.WavError):
            wavio.decode_wav(b"nope")
        with self.assertRaises(wavio.WavError):
            wavio.decode_wav(b"RIFF\x00\x00\x00\x00WAVE")

    def test_one_frame_loop(self) -> None:
        path = self.tmp / "one.wav"
        wavio.write_wav(path, tone(8000, 0.1), 8000, loop_start=400, loop_end=400)
        loop = wavio.loop_seconds(path)
        self.assertEqual(loop["loop_length_samples"], 1)
        self.assertEqual(loop["loop_end_samples"], 400)


class TestMetrics(TempDirTestCase):
    def test_bandwidth_is_resolution_independent(self) -> None:
        sr = 44100
        t = np.arange(int(sr * 3), dtype=np.float32) / sr
        signal = 0.3 * np.sin(2 * math.pi * 500 * t) + 0.3 * np.sin(2 * math.pi * 1500 * t)
        short = audio.measure_audio(np.stack([signal[:sr], signal[:sr]], axis=1), sr)
        long = audio.measure_audio(np.stack([signal, signal], axis=1), sr)
        self.assertAlmostEqual(short["spectral_centroid_hz"], 1000.0, delta=2.0)
        self.assertAlmostEqual(long["spectral_centroid_hz"], 1000.0, delta=2.0)
        self.assertAlmostEqual(short["spectral_bandwidth_hz"], 500.0, delta=3.0)
        self.assertAlmostEqual(long["spectral_bandwidth_hz"], 500.0, delta=3.0)

    def test_stereo_rms_survives_phase_inversion(self) -> None:
        sr = 22050
        mono = tone(sr)[:, 0]
        inverted = np.stack([mono, -mono], axis=1)
        measured = audio.measure_audio(inverted, sr)
        self.assertGreater(measured["rms_dbfs"], -20)
        self.assertLess(measured["stereo_correlation"], -0.99)

    def test_silence_is_finite(self) -> None:
        measured = audio.measure_audio(np.zeros((1000, 2), dtype=np.float32), 22050)
        self.assertTrue(math.isfinite(measured["peak_dbfs"]))
        self.assertEqual(measured["spectral_bandwidth_hz"], 0.0)

    def test_seam_metric_sees_inclusive_end_spike(self) -> None:
        sr = 22050
        signal = np.zeros(sr, dtype=np.float32)
        signal[0:900] = 0.2 * np.sin(2 * math.pi * 220 * np.arange(900) / sr)
        signal[999] = 0.8
        jump = audio.seam_click_metric(signal, 100, 999)
        self.assertGreater(jump, 0.1)

    def test_critic_excerpt_no_ffmpeg_is_bounded(self) -> None:
        path = self.tmp / "long.wav"
        wavio.write_wav(path, tone(8000, 60.0), 8000, loop_start=8000, loop_end=40000, cue_markers=True)
        with patch.object(audio, "which", return_value=None):
            excerpt = audio.make_critic_excerpt(path, self.tmp / "excerpt.mp3", max_seconds=20.0)
        self.assertTrue(excerpt.exists())
        self.assertLessEqual(excerpt.stat().st_size, 20 * 8000 * 2 * 2 + 128)  # frames*2ch*2B + header
        restored, sr, info = wavio.read_wav(excerpt)
        self.assertLessEqual(info["duration"], 20.0)
        self.assertEqual(sr, 8000)

    def test_peak_fallback_without_ffmpeg(self) -> None:
        path = self.tmp / "quiet.wav"
        wavio.write_wav(path, tone(22050, 1.0) * 0.1, 22050)
        out = self.tmp / "out.wav"
        with patch.object(audio, "which", return_value=None):
            result = audio.loudnorm_two_pass(path, out, target_lufs=-16.0, sr=22050)
        self.assertTrue(out.exists())
        self.assertEqual(result.get("fallback"), "peak")
        peak = float(np.max(np.abs(wavio.read_wav(out)[0])))
        self.assertLess(abs(peak - 10 ** (-1.5 / 20)), 1e-3)

    @unittest.skipUnless(audio.has_ffmpeg(), "FFmpeg não instalado")
    def test_detect_loop_reliable_and_near_end(self) -> None:
        sr = 22050
        period = 2.4
        t = np.arange(int(sr * period * 3), dtype=np.float32) / sr
        phase = np.mod(t, period)
        signal = (
            0.3 * np.sin(2 * math.pi * 220 * t) + 0.2 * np.sin(2 * math.pi * 440 * t)
        ) * np.exp(-6.0 * phase)
        path = self.tmp / "periodic.wav"
        wavio.write_wav(path, np.stack([signal, signal], axis=1), sr)
        result = audio.detect_loop(path, min_seconds=1.0, max_seconds=3.0)
        self.assertTrue(result["reliable"])
        self.assertIsNotNone(result["best"])
        self.assertGreater(result["best"]["end"], result["best"]["start"])
        # tom curto perto da borda: não pode estourar shape.
        short = np.arange(int(sr * 2.5), dtype=np.float32) / sr
        tone_sig = (0.3 * np.sin(2 * math.pi * 220 * short) * np.exp(-9 * short)).astype(np.float32)
        tone_path = self.tmp / "tone.wav"
        wavio.write_wav(tone_path, np.stack([tone_sig, tone_sig], axis=1), sr)
        candidates = audio.detect_loop(tone_path, min_seconds=1.0, max_seconds=2.0)
        self.assertIn("candidates", candidates)


class TestMasterAndMidi(TempDirTestCase):
    def test_master_uses_single_loudnorm_and_ogg_without_second(self) -> None:
        sr = 22050
        path = self.tmp / "in.wav"
        wavio.write_wav(path, tone(sr, 2.0), sr, loop_start=100, loop_end=10000, cue_markers=True)
        calls: list[dict] = []
        ogg_calls: list[dict] = []

        def fake_loudnorm(in_wav, out_wav, **kwargs):
            calls.append({"in": Path(in_wav), "out": Path(out_wav), **kwargs})
            wavio.write_wav(Path(out_wav), tone(sr, 2.0) * 0.2, sr, loop_start=100, loop_end=10000)
            return {"available": True, "fallback": None}

        def fake_ogg(in_wav, out_ogg, **kwargs):
            ogg_calls.append({"in": Path(in_wav), "out": Path(out_ogg), **kwargs})
            Path(out_ogg).write_bytes(b"OggS fake")
            return {"available": True, "output": str(out_ogg), "loop_tags_ok": True}

        options = pipeline.RunOptions(offline=True, sr=sr)
        with patch.object(audio, "loudnorm_two_pass", side_effect=fake_loudnorm), patch.object(
            audio, "export_ogg", side_effect=fake_ogg
        ):
            pipeline.master_command(path, options, make_ogg=True, lufs=-23.0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["target_lufs"], -23.0)
        self.assertEqual(len(ogg_calls), 1)
        self.assertFalse(ogg_calls[0]["normalize"])
        self.assertEqual(ogg_calls[0]["loop_length"], 9901)

    def test_midi_one_shot_and_meter(self) -> None:
        brief = offline_brief("midi", "snes_16bit", seed=2)
        brief.beats_per_bar, brief.beat_unit = 6, 8
        brief.intro_bars, brief.loop_bars = 1, 2
        comp, _ = qa.sanitize_composition(compose_offline(brief))
        data = midiio.parse_smf(midiio.midi_bytes(comp))
        self.assertEqual(data["time_signature"], [6, 8])
        self.assertAlmostEqual(float(data["tempo_bpm"]), brief.bpm, places=2)
        expected = (brief.intro_bars + brief.loop_bars) * schemas.quarter_beats_per_bar(brief)
        self.assertAlmostEqual(
            max(track["end_quarter"] for track in data["tracks_info"]), expected, places=2
        )
        shot = offline_brief("vitoria one-shot", "nes_8bit")
        shot.intro_bars, shot.loop_bars, shot.loop_type = 0, 4, "one_shot"
        shot_comp, _ = qa.sanitize_composition(compose_offline(shot))
        shot_data = midiio.parse_smf(midiio.midi_bytes(shot_comp, loop_passes=2))
        self.assertAlmostEqual(
            max(track["end_quarter"] for track in shot_data["tracks_info"]),
            4 * schemas.quarter_beats_per_bar(shot),
            places=2,
        )
        paths = midiio.write_midi_stems(comp, self.tmp, stem="tema")
        layers = sorted({track.layer for track in comp.tracks if track.notes})
        self.assertEqual(len(paths), len(layers))
        self.assertTrue(all(path.exists() for path in paths))


class TestTimbres(unittest.TestCase):
    def test_drum_dispatch_is_by_gm_note_family(self) -> None:
        sr = 16000
        hat = dsp.render_drum(42, 0.2, "snes_16bit", sr=sr)
        open_hat = dsp.render_drum(46, 0.3, "snes_16bit", sr=sr)
        tom = dsp.render_drum(47, 0.2, "snes_16bit", sr=sr)
        crash = dsp.render_drum(49, 0.5, "snes_16bit", sr=sr)
        self.assertFalse(np.array_equal(hat, tom), "chimbal e tom não podem ser idênticos")
        self.assertFalse(np.array_equal(hat, open_hat), "chimbal fechado/aberto precisam diferir")
        self.assertFalse(np.array_equal(tom, crash), "tom e prato não podem ser idênticos")
        # 42 é curto (chimbal), 49 é longo (prato).
        self.assertLess(np.count_nonzero(np.abs(hat) > 1e-4), np.count_nonzero(np.abs(crash) > 1e-4))

    def test_fm_modulators_change_the_waveform(self) -> None:
        cfg = dict(dsp._fm_preset("fm_lead"))
        zeroed = {**cfg, "index": (0.0, 0.0, 0.0, 0.0)}
        with patch.object(dsp, "_fm_preset", return_value=cfg):
            with_modulation = dsp.render_fm(220.0, 0.3, "fm_lead", sr=16000)
        with patch.object(dsp, "_fm_preset", return_value=zeroed):
            without = dsp.render_fm(220.0, 0.3, "fm_lead", sr=16000)
        self.assertGreater(float(np.max(np.abs(with_modulation - without))), 0.01)
        self.assertGreater(float(np.max(np.abs(with_modulation))), 0.01)
        # A portadora deve soar na fundamental pedida (220 Hz), não em metade dela.
        spectrum = np.abs(np.fft.rfft(with_modulation))
        freqs = np.fft.rfftfreq(len(with_modulation), 1 / 16000)
        peak = float(freqs[int(np.argmax(spectrum))])
        self.assertLess(abs(peak - 220.0), 8.0)

    def test_nes_triangle_has_fixed_volume(self) -> None:
        track = schemas.TrackScore(name="bass", role="bass")
        loud = dsp.render_note("nes_8bit", track, 45, 0.2, 127, sr=16000)
        quiet = dsp.render_note("nes_8bit", track, 45, 0.2, 20, sr=16000)
        self.assertTrue(np.allclose(loud, quiet), "triângulo do NES não tem controle de volume por velocity")
        wave = dsp.render_wave_channel(220.0, 0.2, "square", volume=0.4, sr=16000)
        middle = np.abs(wave[200:-200])
        levels = np.unique(np.round(middle[middle > 1e-6], 4))
        self.assertLessEqual(len(levels), 4, f"níveis de volume do Wave inesperados: {levels}")

    def test_lfsr_cycles_differ_between_consoles(self) -> None:
        nes_short = dsp._lfsr_sequence(15, 6)
        gb_short = dsp._lfsr_sequence(7, 6)
        nes_long = dsp._lfsr_sequence(15, 1)
        self.assertEqual(len(nes_short), 93)
        self.assertEqual(len(gb_short), 127)
        self.assertEqual(len(nes_long), 32767)
        self.assertFalse(np.array_equal(nes_short[:93], gb_short[:93]))


if __name__ == "__main__":
    unittest.main()
