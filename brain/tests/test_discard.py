"""Private excess-hand selection. All transport is mocked."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from brain import Brain, native
from brain.tests.test_native import dumps, frame


KEYS = ("check", "cool", "bless", "reset")
ASSETS = tuple(f"DA_SkillItemV2_{n:04d}" for n in (1, 3, 4, 10))


def packet(cards=ASSETS, **overrides):
    return frame(**{
        "id": 7, "task": "discard", "capacity": 3, "turn": "player", "phase": "bottle",
        "bottles": [{"strength": n} for n in (5, 1, 1)],
        "ai": {"drunk": 11, "limit": 15, "hand_count": len(cards), "hand": ["PRIVATE_HAND"]},
        "actions": [dict(kind="discard", id=f"discard{i}", card=card, label="PRIVATE_LABEL")
                    for i, card in enumerate(cards, 1)],
        **overrides,
    })


class DiscardTests(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def test_includes_the_newest_card_and_distinguishes_identical_slots(self):
        for cards in (KEYS, ASSETS, KEYS + ("check",), ("check",) * 32):
            with self.subTest(count=len(cards), first=cards[0]):
                source = packet(cards)
                original = deepcopy(source)
                view = native.discard_view(source)
                self.assertEqual(view["phase"], "discard")
                self.assertEqual(view["capacity"], 3)
                self.assertEqual(view["cups"], [])
                self.assertEqual([a["card"] for a in view["actions"]], list(KEYS if cards == ASSETS else cards))
                choices = [f"discard{i}" for i in range(1, len(cards)+1)]
                with patch.object(self.b._agent, "invoke", return_value={"selected": choices[-1]}) as call:
                    self.assertEqual(self.b.native_discard(source), choices[-1])
                call.assert_called_once()
                prompts, offered = call.call_args.args
                self.assertEqual(offered, choices)
                self.assertIn("只选一张", dumps(prompts))
                for private in ("地狱味美思", "PRIVATE", "PLAYER_ONLY", "SECRET", "UNSEEN", "cup1"):
                    self.assertNotIn(private, dumps(prompts))
                self.assertEqual(source, original)
                self.assertFalse(self.b._native)
                self.assertFalse(native.decision_view(source))

    def test_reject_invalid_or_non_excess_hand_before_any_model_call(self):
        bad = [
            packet(task="pick"), packet(enabled=False), packet(winner="ai"),
            packet(capacity=0), packet(capacity=-1), packet(capacity=True),
            packet(capacity=4), packet(capacity=5), packet(cards=()), packet(cards=KEYS * 9),
            packet(ai={"drunk": 1, "limit": 15}), packet(ai={"drunk": 1, "limit": 15, "hand_count": 5}),
            packet(actions=None), packet(actions=[None] * 4),
        ]
        for changes in (
            dict(kind="card"), dict(id="discard0"), dict(id="discard2"), dict(id="discard01"),
            dict(id="discard1\npass"), dict(id=1), dict(legal=False), dict(enabled=False),
            dict(card="PRIVATEcheck"), dict(card="check\nSECRET"), dict(card="resetShotExtra"),
            dict(card="DA_SkillItemV2_0001_EXTRA"), dict(card="DA_SkillItemV2_0002"),
            dict(card="flip"), dict(card=None),
        ):
            malformed = packet()
            malformed["actions"][0].update(changes)
            bad.append(malformed)
        with patch.object(self.b._agent, "invoke") as call:
            for i, payload in enumerate(bad):
                with self.subTest(case=i):
                    self.assertEqual(native.discard_view(payload), {})
                    self.assertEqual(self.b.native_discard(payload), "")
            call.assert_not_called()

    def test_reject_invalid_selection_and_let_engine_resolve_the_overflow(self):
        for selection in ("discard0", "discard5", "discard1\npass", "cup1", "pass", "", None, 1):
            with self.subTest(selection=selection):
                with patch.object(self.b._agent, "invoke", return_value={"selected": selection}):
                    self.assertEqual(self.b.native_discard(packet()), "")
                    self.assertTrue(self.b.last_error)

    def test_preserves_public_reroll_and_only_hears_this_rounds_player(self):
        p = packet()
        self.b.native_public(frame(round=2, revision=40, turn="player"))
        with patch.object(self.b._agent, "invoke", return_value={"speech": "我可没答应哦。"}):
            self.b.chat("上轮的老话。")
            self.b.native_public(p)
            self.b.chat("这轮赌一把呀。")
        history, remarks = list(self.b._battle), list(self.b._bluffs)
        update = packet(revision=42, bottles=[dict(strength=n) for n in (5, 5, 1)])

        def choose(messages, choices, **kwargs):
            prompt = dumps(messages)
            self.assertIn("这轮赌一把呀。", prompt)
            self.assertNotIn("上轮的老话", prompt)
            self.assertNotIn("我可没答应", prompt)
            self.b.native_public(update)
            return {"selected": "discard1"}

        with patch.object(self.b._agent, "invoke", side_effect=choose):
            self.assertEqual(self.b.native_discard(p), "discard1")
        self.assertEqual(self.b._native, native.public_view(update))
        self.assertEqual(list(self.b._battle), history)
        self.assertEqual(list(self.b._bluffs), remarks)
        self.assertIn("1度、5度、5度", self.b.chat("现在酒的度数呢？"))
        with patch.object(self.b._agent, "invoke", return_value={"speech": "你猜呀。"}) as chat:
            self.b.chat("你紧张吗？")
            for private in ("discard1", "弃掉查验", "弃掉冷静", "PRIVATE_HAND", "地狱味美思"):
                self.assertNotIn(private, dumps(chat.call_args.args[0]))

    def test_discard_does_not_cancel_an_inflight_pick_or_leak_the_hand(self):
        pick = frame(turn="ai", phase="pick", revision=43)

        def choose(messages, choices, **kwargs):
            if choices[0] == "discard1":
                self.assertNotIn("地狱味美思", dumps(messages))
                return {"selected": "discard3"}
            self.assertEqual(choices, ["cup1", "cup2"])
            self.assertNotIn("discard", dumps(messages))
            self.assertEqual(self.b.native_discard(packet()), "discard3")
            return {"selected": "cup2"}

        with patch.object(self.b._agent, "invoke", side_effect=choose) as call:
            self.assertEqual(self.b.native_decide(pick), "cup2")
            self.assertEqual(call.call_count, 2)
        self.assertEqual(self.b._native, native.public_view(pick))


if __name__ == "__main__":
    unittest.main()
