"""CPU-only reference and contour checks. No TTS engine or audio device."""
import json
import unittest

import numpy as np

from voice.performance import AXES, CATALOG, WEIGHTS, Performance, _whisper_cost, radial


def selector(rows, x, y, coef, center, scale):
    # The selector only looks up the chosen code. Avoid importing torch or
    # opening hundreds of real speaker tensors for a reference search.
    p = Performance.__new__(Performance)
    p.rows = rows
    p.keys = {r["key"]: i for i, r in enumerate(rows)}
    p.items = np.array([i for i, r in enumerate(rows) if not r["excluded"]])
    p.codes = {k: object() for k in p.keys}
    p.lengths = np.array([r["duration"] for r in rows])
    p.x, p.y, p.coef, p.center, p.scale = [a.astype("float32") for a in (x, y, coef, center, scale)]
    return p


class WhisperProsodyTests(unittest.TestCase):
    def setUp(self):
        rows = [dict(key=key, duration=4., pause_ratio=.25, voiced=v, dbfs=db, excluded=[])
                for key, v, db in (("regular", .72, -16.), ("soft", .63, -19.))]
        x = np.array([[0.] * 5, [-.2, -.2, -.85, -.5, -.25]])
        y = np.stack([np.zeros(30), np.linspace(-.8, .5, 30)])
        self.p = selector(rows, x, y, y, np.zeros(30), np.ones(30))

    def test_only_valid_ear_changes_reference_and_prosody(self):
        p = self.p
        for language in ("ja", "zh"):
            text = "聞こえる？" if language == "ja" else "听得清吗？"
            normal = p.choose(text, language, None, "regular")
            self.assertEqual(normal[0]["key"], "regular")
            for ear in (None, "", "center", "both", "Left", True):
                row, code, goal, curve = p.choose(text, language, {"ear": ear}, "regular")
                self.assertIs(row, normal[0])
                self.assertIs(code, normal[1])
                np.testing.assert_array_equal(goal, normal[2])
                np.testing.assert_array_equal(curve, normal[3])
            left = p.choose(text, language, {"ear": "left"}, "regular")
            right = p.choose(text, language, {"ear": "right"}, "regular")
            self.assertEqual(left[0]["key"], "soft")
            self.assertIs(left[1], p.codes["soft"])
            self.assertIs(left[1], right[1])
            np.testing.assert_array_equal(left[2], right[2])
            np.testing.assert_array_equal(left[3], right[3])
            self.assertFalse(np.array_equal(left[3], normal[3]))
            # A whispered request must not change a later ordinary request.
            np.testing.assert_array_equal(p.choose(text, language, {}, "regular")[2], normal[2])

    def test_silent_padding_does_not_make_a_loud_clip_a_better_reference(self):
        rows = [dict(pause_ratio=1 - fraction, voiced=.92 * fraction,
                     dbfs=-15 + 10 * np.log10(fraction)) for fraction in (.8, .4)]
        rows.append(dict(pause_ratio=.2, voiced=.68, dbfs=-19.))
        costs = _whisper_cost(rows, np.arange(3))
        self.assertAlmostEqual(costs[0], costs[1])
        self.assertLess(costs[2], costs[0])

    def test_extreme_delivery_keeps_speed_and_pitch_bounded_without_gain_change(self):
        for control in (-1., 1.):
            delivery = dict.fromkeys(AXES, control)
            delivery["ear"] = "right"
            _, _, goal, curve = self.p.choose("秘密だよ。", "ja", delivery, None)
            self.assertLess(abs(goal[0]), .5)
            self.assertLess(abs(.105 * goal[1]), .05)
            self.assertEqual(goal[2], control)
            self.assertLess(abs(goal[4]), .7)
            self.assertTrue(np.isfinite(curve).all())

    @unittest.skipUnless(CATALOG.exists() and WEIGHTS.exists(), "Local Japanese reference catalogue unavailable")
    def test_original_catalogue_and_native_reference_limits(self):
        rows = json.loads(CATALOG.read_text("utf8"))["rows"]
        self.assertEqual(len(rows), 709)
        with np.load(WEIGHTS, allow_pickle=False) as weights:
            p = selector(rows, *(weights[k] for k in ("x", "y", "coef", "center", "scale")))
        eligible = p.items
        for minimum in (0., 3.):  # Qwen and GPT-SoVITS eligibility
            p.items = eligible[(p.lengths[eligible] >= minimum) & (p.lengths[eligible] <= 10)]
            for text, lang in (("こっちに来て。", "ja"), ("靠近一点，我只告诉你一个人。", "zh")):
                normal = p.choose(text, lang, {}, None)
                zero = np.zeros((1, 5), dtype="float32")
                predicted = (radial(zero, p.x) @ p.coef)[0]
                np.testing.assert_array_equal(normal[3], predicted * p.scale + p.center)
                row, _, _, curve = p.choose(text, lang, {"ear": "left"}, None)
                self.assertIn(p.keys[row["key"]], p.items)
                self.assertLess(row["dbfs"], normal[0]["dbfs"])
                self.assertGreater(row["chars_per_s"], 2.5)
                self.assertTrue(np.isfinite(curve).all())


if __name__ == "__main__":
    unittest.main()
