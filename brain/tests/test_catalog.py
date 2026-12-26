import json
from pathlib import Path
import unittest

from brain.battle import CARDS
from brain.card_catalog import CATALOG, NAMES
from brain.levels import TIERS


STORY = Path(__file__).resolve().parents[2] / "story" / ".extract" / "story.jsonl"


class CardCatalogTests(unittest.TestCase):
    def test_public_rules_in_card_order(self):
        self.assertEqual(list(NAMES), list(CARDS))
        self.assertEqual(NAMES["check"], ("查验", "チェック"))
        lines = CATALOG.splitlines()[1:]
        self.assertEqual(len(lines), 10)
        for line, (key, (zh, ja)) in zip(lines, NAMES.items()):
            self.assertEqual(zh, CARDS[key].name)
            self.assertTrue(line.startswith(f"{zh}（{ja}）"), line)
        self.assertNotRegex(CATALOG, r"例如|比如|示例|台词|建议|优先|[“”「」]|号杯|hand_count")

    @unittest.skipUnless(STORY.is_file(), "原版文本仅在开发目录内提供")
    def test_localized_names_match_native_table(self):
        keys = [f"SYS_00TRK_{index:02}_00" for index in range(1, 11)]
        names = {}
        with STORY.open(encoding="utf-8-sig") as source:
            for line in source:
                if "SYS_00TRK_" not in line:
                    continue
                data = json.loads(line)["properties"]
                for row in data.get("LocalizeTexts", ()):
                    if row["Key"] in keys:
                        names[row["Key"]] = tuple(
                            row["Texts"][data["Languages"].index(lang)] for lang in ("zh-hans", "ja")
                        )
        self.assertEqual(list(NAMES.values()), [names[key] for key in keys])

    def test_rank_effects_and_native_exceptions(self):
        rules = dict(zip(NAMES, CATALOG.splitlines()[1:]))
        for key, field, unit in (
            ("check", "check_extra", "%"), ("double", "double_half", "%"),
            ("cool", "cool_down", ""), ("cool", "cool_cost", ""),
            ("bless", "bless", ""), ("bell", "bell", "%"),
            ("dope", "rank", ""), ("reset", "reset_extra", "%"),
        ):
            values = "/".join(f"{getattr(tier, field)}{unit}" for tier in TIERS.values())
            self.assertIn(values, rules[key])
        self.assertIn("仅使用者", rules["check"])
        self.assertRegex(rules["cool"], "冰锥.*酒量上限.*下一局")
        self.assertIn("水的负度数", rules["bless"])
        self.assertIn("无/50%得1张/必得1张/必得2张", rules["smash"])
        self.assertIn("持续两回合", rules["dope"])
        self.assertRegex(rules["flip"], "转速.*100%/50%/25%/10%")
        self.assertNotIn("概率", rules["flip"])
        self.assertIn("下次抽牌后手牌仅剩0/1/2/3张查验", rules["kiss"])
