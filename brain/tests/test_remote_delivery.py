"""Remote text formatting variants. Parser only, no server or model."""

import unittest

from brain import persona


class RemoteDeliveryTests(unittest.TestCase):
    def test_placement_colon_and_fullwidth_controls(self):
        for prefix, side in (
            ("左耳：", "left"), ("  右耳  :\r\n", "right"),
            ("【左耳】", "left"), ("［ 右耳 ］ ： ", "right"),
            ("【普通】", None), ("普通 \n ", None),
        ):
            with self.subTest(prefix=prefix):
                text, delivery = persona.parse_delivery(
                    prefix + "［－０．１，０，−０．５，＋０．２，１］　：\t だぁれ？　")
                self.assertEqual(text, "だぁれ？")
                expected = dict(pitch=-.1, rate=0., energy=-.5, variation=.2, ending=1.)
                if side:
                    expected["ear"] = side
                self.assertEqual(delivery, expected)

    def test_labeled_pairs_in_either_order(self):
        for pair in (
            " 中文：咦？ | 日语：あれ？ ",
            "日文: あれ？ ｜ 中文 : 咦？",
            "日本語：あれ？  \r\n  中国語：咦？",
            "简体中文：咦？\n日語：あれ？",
            " 日：あれ？\n中：咦？ ",
            "咦？|日语：あれ？",
            "あれ？ | 中文：咦？",
        ):
            for lang, expected in (("zh", ("咦？", "あれ？")), ("ja", ("あれ？", "咦？"))):
                with self.subTest(pair=pair, lang=lang):
                    first, second, delivery = persona.parse_pair(
                        "【左耳】\n[0,-.1,-.5,.2,0]\n" + pair, lang=lang)
                    self.assertEqual((first, second), expected)
                    self.assertEqual(delivery["ear"], "left")
                    self.assertEqual(delivery["energy"], -.5)

    def test_no_placement_from_body_or_invalid_controls(self):
        for raw in ("右耳：今天听清了吗？", "左耳听得清。", "[0,0,0,0,0]左耳还是右耳？",
                    "【左耳】[0,0,bad,0,0]咦？", "右耳：[0,0]咦？", "【左耳】咦？",
                    "【左耳］[0,0,0,0,0]咦？"):
            with self.subTest(raw=raw):
                self.assertNotIn("ear", persona.parse_delivery(raw)[1])
        self.assertEqual(persona.parse_delivery("【普通】[0,0,0,0,0]左耳。")[0], "左耳。")

    def test_no_merge_or_removal_of_validation(self):
        for raw in ("中文：咦？|中文：咦？", "日语：あれ？|中文：咦？|其他",
                    "中文：日语：あれ？|日语：あれ？"):
            self.assertEqual(persona.parse_pair(raw)[:2], ("", ""))
        self.assertEqual(persona.parse_pair("中文：咦？")[:2], ("咦？", ""))
        for raw in ("中文：咦？|日语：咦？", "中文：咦？|日语：あれ？\n続き。",
                    "中文：咦？|日语：<tag>あれ？", "中文：咦？|日语：右耳[0,0,0,0,0]あれ？"):
            self.assertFalse(persona.paired_line(persona.parse_pair(raw)[1], "ja", 24))

    def test_legacy_unlabeled_and_compact_pairs(self):
        plain = persona.parse_pair("普通[0,0,0,0,0]咦？|あれ？")
        compact = persona.parse_pair("普通(10,10,10,10,10)\n日：あれ？\n中：咦？", True)
        self.assertEqual(plain, compact)
        self.assertEqual(plain, ("咦？", "あれ？", persona.default_delivery()))
