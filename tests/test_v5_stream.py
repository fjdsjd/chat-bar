"""CPU-only V5 window and wire-format checks with numbered synthetic mel frames."""

import base64
import unittest
from unittest.mock import patch

import numpy as np

try:
    import torch
except ModuleNotFoundError as exc:
    if exc.name != "torch":
        raise
    torch = None
else:
    from voice import v5_stream as v5
    from voice.gsv_stream import Cancelled, Stream


HOP = 480
FADE = 4 * HOP


def tokens(count):
    return torch.arange(count, device="cpu").reshape(1, 1, -1)


class Voice:
    """Feature i becomes mel i+100 and PCM 1280+40*i for all 480 samples."""

    device = "cpu"

    def __init__(self, bias=0):
        self.bias = bias
        self.dtype = torch.float32
        self.acoustic = self.cfm = self
        self.flows, self.windows = [], []
        self.reference = (object(), object(), tokens(530).float() - 530, tokens(530).float() - 900)

    def decode_encp(self, codes, phones, spec, style):
        assert spec is self.reference[0] and style is self.reference[1]
        return tokens(codes.numel() * 4).float(), style

    def inference(self, mu, lengths, prompt, steps, inference_cfg_rate, generator):
        assert lengths.item() == mu.shape[1]
        features = mu.transpose(1, 2)
        self.flows.append((features.clone(), prompt.clone(), steps, inference_cfg_rate, generator))
        return features + 100

    def vocoder(self, mel):
        labels = (mel + 5) / 7 - 100
        level = (1280 + 40 * labels + self.bias * len(self.windows)) / 32767
        self.windows.append(labels.clone())
        return level.repeat_interleave(HOP, dim=-1)


@unittest.skipIf(torch is None, "Run with the local voice runtime for CPU PyTorch")
class V5WindowTests(unittest.TestCase):
    def reset(self, bias=0):
        self.voice = Voice(bias)
        self.packets = []
        self.out = Stream({}, self.packets.append, "stub", rate=48000)

    def render(self, updates, speed=0):
        contour = v5.Contour([0, speed, 0, 0, 0], np.zeros(30), "ja", 20, 48000)
        self.spans = []

        def passthrough(audio, offset, final):
            self.spans.append((offset, final))
            return audio

        # Keep the real rate control and interpolation. Do not run Praat on frame IDs.
        contour.apply = passthrough
        return v5.render(self.voice, self.out, updates, self.voice.reference, tokens(8), 41, contour)

    def check_wire(self, result, count, speed=0):
        pcm, n = result
        self.assertEqual(n, count)
        self.assertEqual(pcm.dtype, np.dtype("<i2"))
        self.assertEqual(len(pcm), round(count * 4 * (1 - .105 * speed)) * HOP)
        self.assertEqual(self.out.sent, len(self.packets))
        self.assertEqual([packet["more"] for packet in self.packets],
                         [True] * (len(self.packets)-1) + [False])
        self.assertTrue(all(p["sample_rate"] == 48000 and p["chunk"] for p in self.packets))
        wire = b"".join(base64.b64decode(p["chunk"], validate=True) for p in self.packets)
        self.assertEqual(wire, pcm.tobytes())
        self.assertEqual((pcm[0], pcm[-1]), (0, 0))
        self.assertEqual([last for _, last in self.spans], [False] * (len(self.packets)-1) + [True])
        return pcm

    def check_labels(self, pcm):
        # Ignore only the 6 ms fade at the ends of the utterance.
        expected = np.repeat(1280 + 40 * np.arange(len(pcm) // HOP), HOP)
        np.testing.assert_array_equal(pcm[288:-288], expected[288:-288])

    def test_short_exact_and_partial_final_windows(self):
        for n in (5, 19, 20, 21, 39, 40, 41, 50, 51, 80, 81):
            with self.subTest(tokens=n):
                self.reset()
                pcm = self.check_wire(self.render([(tokens(n), True)]), n)
                self.check_labels(pcm)

    def test_first_packet_precedes_eos_and_history_excludes_lookahead(self):
        core, count, steps, cfg = 80, 500, 4, 0.
        self.reset()
        boundary = (core + 12 + 20) // 4

        def updates():
            yield tokens(boundary - 1), False
            self.assertFalse(self.packets)
            yield tokens(boundary), False
            self.assertEqual(len(self.packets), 1)
            first = base64.b64decode(self.packets[0]["chunk"])
            self.assertEqual(len(first), (core - 4) * HOP * 2)
            yield tokens(80), True

        self.check_labels(self.check_wire(self.render(updates()), 80))
        flows = self.voice.flows
        self.assertEqual(flows[0][0].shape[-1], count + core + 12)
        self.assertEqual(self.spans[1][0], (core - 32) * HOP)
        self.assertTrue(all(f[2:4] == (steps, cfg) and f[4] is flows[0][4] for f in flows))
        ref_features, ref_mel = self.voice.reference[2:]
        features, prompt = flows[1][:2]
        torch.testing.assert_close(prompt[..., :-32], ref_mel[..., -count:-32])
        torch.testing.assert_close(features[..., :count-32], ref_features[..., -count:-32])
        tail = tokens(core).float()[..., -32:]
        torch.testing.assert_close(features[..., count-32:count], tail)
        torch.testing.assert_close(prompt[..., -32:], tail + 100)
        torch.testing.assert_close(self.voice.windows[1][..., :32], tail)

    def test_overlap_blends_aligned_samples_exactly_once(self):
        self.reset(bias=2000)
        pcm = self.check_wire(self.render([(tokens(32), False), (tokens(50), True)]), 50)
        edge = 80 * HOP
        base = np.repeat(1280 + 40 * np.arange(200), HOP)
        delta = pcm - base
        np.testing.assert_array_equal(delta[288:edge-FADE], 0)
        self.assertTrue(np.all(np.diff(delta[edge-FADE:edge]) >= 0))
        self.assertAlmostEqual(delta[edge-FADE//2], 1000, delta=2)
        np.testing.assert_array_equal(delta[edge:-288], 2000)

    def test_continuous_speed_with_cumulative_prefixes_and_rounding(self):
        for speed in (-1., 1.):
            with self.subTest(speed=speed):
                self.reset()
                updates = [(tokens(n), False) for n in range(24, 97, 8)] + [(tokens(97), True)]
                pcm = self.check_wire(self.render(updates, speed), 97, speed)
                self.assertGreater(len(self.packets), 1)
                # Changing the prefix length may round the final frame, but
                # should not change the source positions before that ending.
                stretch = 1 - .105 * speed
                center = pcm[HOP//2::HOP][1:-1]
                pos = (center.astype(float) - 1280) / 40
                ideal = (np.arange(1, len(center)+1) + .5) / stretch - .5
                self.assertTrue(np.all(np.diff(pos) > 0))
                np.testing.assert_allclose(pos, ideal, atol=.013)

    def test_cancel_before_or_after_first_packet(self):
        for after in (0, 1):
            with self.subTest(after=after):
                self.reset()

                def check():
                    if self.out.sent >= after:
                        raise Cancelled()

                self.out.check = check
                with self.assertRaises(Cancelled):
                    self.render([(tokens(32), False), (tokens(100), True)])
                self.assertEqual(len(self.packets), after)
                self.assertEqual(len(self.voice.windows), after)

    def test_truncated_acoustic_window_and_missing_eos_are_rejected(self):
        self.reset()
        vocode = self.voice.vocoder
        with patch.object(self.voice, "vocoder", lambda mel: vocode(mel)[..., :-1]):
            with self.assertRaisesRegex(RuntimeError, "Incomplete V5 acoustic"):
                self.render([(tokens(10), True)])
        self.assertFalse(self.packets)
        with self.assertRaisesRegex(RuntimeError, "Incomplete V5 semantic"):
            self.render([(tokens(32), False)])
        self.assertEqual(len(self.packets), 1)

    def test_bad_prefix_retries_only_before_first_write_and_closes_updates(self):
        for heard in (False, True):
            with self.subTest(heard=heard):
                self.reset()
                closed = []

                def generate(*args, **kwargs):
                    try:
                        if not closed:
                            if heard:
                                yield tokens(32), False
                            raise v5.InvalidPrefix()
                        yield tokens(20), True
                    finally:
                        closed.append(True)

                def sentence():
                    return v5.sentence(self.voice, self.out, None, set(), tokens(15), tokens(2),
                                       tokens(15), tokens(8), 250, 41, self.voice.reference,
                                       np.zeros(5), np.zeros(30), "ja", "test", True, False)

                with (patch.object(v5, "semantic_windows", generate),
                      patch.object(torch, "manual_seed"),
                      patch.object(v5.Contour, "apply", lambda self, y, offset, final: y)):
                    if heard:
                        with self.assertRaisesRegex(ValueError, "Invalid V5 continuation"):
                            sentence()
                        self.assertFalse(self.out.segments)
                    else:
                        pcm = sentence()
                        self.check_labels(pcm)
                        self.assertEqual(self.out.segments[0]["retries"], 1)
                        self.assertEqual(self.out.segments[0]["samples"], 20 * 4 * HOP)
                self.assertEqual(len(closed), 1 if heard else 2)
                self.assertEqual(len(self.packets), 1)


if __name__ == "__main__":
    unittest.main()
