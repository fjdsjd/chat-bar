"""CPU-only: actual streaming protocol and PSOLA, synthetic codec/audio."""
import base64
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from voice import qwen_stream as qs, worker


class Codec:
    def __init__(self, frames=19):
        self.frames = frames
        self.calls = []
        self.decoded = self.closed = 0
        self.fail_at = None
        self.wave = (.15 * np.sin(2 * np.pi * 278 * np.arange(1920*frames)/qs.SR)).astype("float32")
        self.generate_voice_clone = Mock(return_value=([self.wave], qs.SR))

    def generate_voice_clone_streaming(self, **args):
        self.calls.append(args)
        step = args["chunk_size"]
        try:
            for start in range(0, self.frames, step):
                if start == self.fail_at:
                    raise RuntimeError("Codec failure")
                end = self.decoded = min(start + step, self.frames)
                yield self.wave[1920*start:1920*end], qs.SR, dict(
                    total_steps_so_far=end, is_final=end-start < step)
        finally:
            self.closed += 1


class QwenStreamTests(unittest.TestCase):
    def setUp(self):
        paths = [str(worker.ROOT/"voice"), str(worker.RUNTIME/"metrics")]
        self.enterContext(patch.object(sys, "path", paths + sys.path +
                                       [str(worker.RUNTIME/"python/Lib/site-packages")]))
        try:
            import parselmouth
            import soundfile
        except ImportError:
            self.skipTest("Requires the local voice runtime's parselmouth and soundfile")
        stub = SimpleNamespace(VoiceClonePromptItem=SimpleNamespace)
        self.enterContext(patch.dict(sys.modules, {
            "qwen_stream": qs, "torch": SimpleNamespace(manual_seed=Mock(), long=int),
            "qwen_tts.inference.qwen3_tts_model": stub,
        }))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wav = folder/"test.wav"
        self.cancel = folder/".cancel-1"
        self.req = dict(path=str(self.wav), text="乾杯しよっか？", language="ja",
                        stream=True, cancel_path=str(self.cancel), story_key="test", delivery={"ear":"left"})
        self.v = worker.Voice.__new__(worker.Voice)
        self.v.checkpoint = "fanxuner-709"
        self.v.model = Codec()
        self.v.anchor = 1.
        self.v.embeddings = {"ref": SimpleNamespace(to=lambda *a: 1.)}
        self.goal = np.zeros(5)
        self.curve = np.linspace(-.5, .5, 30)
        row = dict(key="ref", text="はい。")
        self.v.prosody = SimpleNamespace(choose=Mock(return_value=(
            row, SimpleNamespace(to=lambda **k: "codes"), self.goal, self.curve)))

    def test_early_audio_partial_final_exact_multiple_and_short_phrase(self):
        for frames in (19, 24, 4, 8):
            with self.subTest(frames=frames):
                self.v.model = m = Codec(frames)
                parts = []
                result = self.v.request(self.req, lambda part: parts.append((m.decoded, part)))
                self.assertTrue(result["ok"])
                self.assertEqual(m.closed, 1)
                m.generate_voice_clone.assert_not_called()
                if frames > qs.CHUNK:
                    self.assertLess(parts[0][0], frames)
                self.assertTrue(all(p["sample_rate"] == 24000 and p["checkpoint"] == self.v.checkpoint
                                    for _, p in parts))
                pcm = b"".join(base64.b64decode(p["chunk"]) for _, p in parts)
                with wave.open(str(self.wav), "rb") as f:
                    self.assertEqual((f.getframerate(), f.getnchannels(), f.getsampwidth()), (24000, 1, 2))
                    self.assertEqual(f.readframes(f.getnframes()), pcm)
                data = np.frombuffer(pcm, "<i2")
                self.assertEqual(result["duration"], round(len(data)/qs.SR, 3))
                self.assertEqual(result["segments"], [dict(frames=frames, samples=len(data))])
                self.assertAlmostEqual(len(data)/qs.SR, frames*.08, delta=.04)
                self.assertEqual((data[0], data[-1]), (0, 0))
                self.assertLess(np.max(np.abs(np.diff(data.astype(int)))), 2000)
                self.assertGreater(np.max(np.abs(data[-1000:])), 1000)
        self.v.prosody.choose.assert_called_with(self.req["text"], "ja", {"ear":"left"}, "test")

    def test_language_warmup_and_both_model_settings(self):
        for large in (False, True):
            with patch.object(worker, "LARGE", large):
                self.v.model = Codec()
                steps = []
                self.v.warmup(lambda value, stage: steps.append(value))
                self.assertEqual(steps, [82, 92])
                self.assertFalse(self.wav.exists())
                zh, ja = self.v.model.calls
                self.assertEqual([zh["language"], ja["language"]], ["Chinese", "Japanese"])
                self.assertEqual(zh["temperature"], .8 if large else .72)
                self.assertEqual(ja["non_streaming_mode"], not large)
                self.assertTrue(zh["voice_clone_prompt"][0].x_vector_only_mode)
                self.assertIsNone(zh["voice_clone_prompt"][0].ref_code)
                self.assertTrue(ja["voice_clone_prompt"][0].icl_mode)
                self.assertEqual(ja["voice_clone_prompt"][0].ref_code, "codes")
                self.v.model.generate_voice_clone.assert_not_called()

    def test_cancel_before_or_during_stream_closes_generator_without_publishing(self):
        self.cancel.touch()
        self.assertEqual(self.v.request(self.req, self.fail), dict(ok=False, cancelled=True))
        self.assertFalse(self.v.model.calls)
        self.cancel.unlink()
        self.assertEqual(self.v.request(self.req, lambda _: self.cancel.touch()), dict(ok=False, cancelled=True))
        self.assertEqual(self.v.model.closed, 1)
        self.v.model.generate_voice_clone.assert_not_called()
        self.assertFalse(self.wav.exists())

    def test_no_replay_after_a_packet_and_early_failure_can_fallback(self):
        self.v.model.fail_at = qs.CHUNK
        parts = []
        with self.assertRaisesRegex(RuntimeError, "Codec failure"):
            self.v.request(self.req, parts.append)
        self.assertEqual(len(parts), 1)
        self.v.model.generate_voice_clone.assert_not_called()
        self.assertFalse(self.wav.exists())
        self.v.model.fail_at = 0
        self.assertTrue(self.v.request(self.req, self.fail)["ok"])
        self.v.model.generate_voice_clone.assert_called_once()
        self.assertTrue(self.wav.exists())

    def test_rate_is_continuous_and_initial_silence_is_not_a_packet(self):
        durations = []
        for speed in (1., -1.):
            self.goal[1] = speed
            self.v.model = Codec(qs.CHUNK*3-1)
            self.v.model.wave[:qs.CHUNK*1920] = 0
            parts = []
            durations.append(self.v.request(self.req, parts.append)["duration"])
            self.assertGreater(len(parts), 1)
            self.assertGreater(np.max(np.abs(np.frombuffer(base64.b64decode(parts[0]["chunk"]), "<i2"))), 1000)
        self.assertGreater(durations[1], durations[0]+.15)

    def test_nonstream_and_gsv_parent_save_are_unchanged(self):
        self.assertTrue(self.v.request(dict(self.req, stream=False), self.fail)["ok"])
        self.v.model.generate_voice_clone.assert_called_once()
        self.assertFalse(self.v.model.calls)
        # GPT-SoVITS calls super().request(req) with no emit argument.
        self.v.synthesize = lambda text, lang, delivery, key: (np.zeros(3200, "<i2"), 32000, key)
        self.assertEqual(self.v.request(self.req)["sample_rate"], 32000)


if __name__ == "__main__":
    unittest.main()
