"""Exercise native decisions and the separate rules simulation without Unreal."""

import random
import unittest
from unittest.mock import patch

from brain import Brain, native, persona
from brain.agent import fallback_move
from brain.battle import DRINKS, Duel
from brain.levels import Progress
from brain.tests.test_native import frame


def card_frame(rank, *, strength=-3, drunk=60, limit=70):
    return frame(
        phase="card", ai=dict(drunk=drunk, limit=limit, hand_count=2),
        bottles=[dict(strength=v) for v in (strength, 5, 9)],
        cups=[dict(id=1, known=True, strength=strength, drink_id=30 if strength < 0 else 10),
              dict(id=2, known=True, verified_by="player", strength=-76), dict(id=3)],
        actions=[
            dict(kind="card", id=f"card1:{i}", card="DA_SkillItemV2_0004", level=rank, cup=i)
            for i in (1, 2, 3)
        ] + [dict(kind="card", id="card2", card="DA_SkillItemV2_0003", level=rank),
             dict(kind="pass", id="pass")],
    )


class CardRulesTests(unittest.TestCase):
    def test_full_prompt_preserves_signed_water_and_ice_pick_cost_at_every_rank(self):
        for rank, relief, cost in ((1, 8, 3), (2, 8, 2), (3, 8, 1), (4, 10, 1)):
            with self.subTest(rank=rank):
                b = Brain()
                p = card_frame(rank)
                with patch.object(b._agent, "invoke", return_value={"selected": "card1:1"}) as model:
                    self.assertEqual(b.native_decide(p), "card1:1")
                prompts, choices = model.call_args.args
                prompt = prompts[1]["content"]
                self.assertEqual(choices, ["card1:1", "card1:2", "card1:3", "card2", "pass"])
                self.assertIn("水的负度数", prompt)
                self.assertNotIn("水除外", prompt)
                self.assertIn(f"×{rank+1}", prompt)
                self.assertEqual(prompt.count(f"−3 变 −{3*(rank+1)}"), 1)
                self.assertIn(f"醉酒度 −{relief}", prompt)
                self.assertIn(f"酒量上限 −{cost}", prompt)
                self.assertIn("冰锥", prompt)
                self.assertIn("谨慎", prompt)
                self.assertLess(prompt.index("下一局"), prompt.index("合法动作"))
                self.assertNotIn("-76", prompt)
                scene = persona.public_scene(native.public_view(p))
                self.assertIn("水的负度数", scene)
                self.assertIn("下一局", scene)
                self.assertNotIn("-76", scene)

    def test_offline_policy_uses_verified_water_and_preserves_the_ice_pick(self):
        def choose(**options):
            return native.fallback(native.decision_view(card_frame(1, **options)), random.Random(1))

        self.assertEqual(choose(), "card1:1")
        self.assertEqual(choose(strength=1, drunk=12, limit=15), "pass")  # safe +1
        self.assertEqual(choose(strength=5, drunk=13, limit=15), "card2")  # danger
        self.assertEqual(choose(strength=5, drunk=2, limit=5), "pass")  # capacity loss exceeds relief

    def test_water_from_a_coin_toss_scales_in_both_display_and_resolution(self):
        for rank in range(1, 5):
            with self.subTest(rank=rank):
                duel = Duel(7, Progress(rank))
                duel.act("player", "accept")
                seat = duel.seats["player"]
                seat.hand = ["flip", "bless"]
                before = seat.drunk = seat.limit - 1
                with patch.object(duel, "_chance", return_value=True):
                    duel.act("player", "flip:1")
                self.assertIs(duel.cups[1].drink, DRINKS[30])
                seat.seen.add(1)
                duel.act("player", "bless:1")
                delta = -3 * (rank + 1)
                self.assertEqual(duel.observe("player")["cups"][0]["label"], f"水 {delta}")
                self.assertNotIn(str(delta), duel.observe("ai")["cups"][0]["label"])
                self.assertEqual(DRINKS[30].strength, -3)
                seat.halve = seat.redirect = True
                seat.liver = [(1, 2)]
                duel.act("player", "drink:1")
                self.assertEqual(seat.drunk, max(0, before + delta))
                self.assertEqual(duel.seats["ai"].drunk, 1)

    def test_independent_policy_uses_water_before_ice_pick(self):
        duel = Duel(7)
        duel.act("player", "accept")
        seat = duel.seats["player"]
        seat.drunk = 13
        seat.hand = ["bless", "cool"]
        seat.seen = {1}
        duel.cups[1].drink = DRINKS[30]
        for move in ("bless:1", "drink:1"):
            self.assertEqual(fallback_move(duel.observe("player"), random.Random(1)), move)
            duel.act("player", move)
        self.assertEqual((seat.drunk, seat.limit), (7, 15))

    def test_ice_pick_cost_lasts_across_rounds_and_matches_only_in_this_session(self):
        b = Brain()
        b.start(seed=2)
        b.act("accept")
        d = b._duel
        d.seats["player"].drunk = 9
        b.act("cool")
        self.assertEqual((b.view()["player"]["drunk"], b.view()["player"]["limit"]), (1, 12))
        d.cups[1].drink = d.cups[2].drink = DRINKS[10]
        b.act("drink:1")
        d.act("ai", "drink:2")
        self.assertEqual(b.view()["round"], 2)
        self.assertEqual(b.view()["player"]["limit"], 12)
        d.act("ai", "accept")
        d.seats["ai"].drunk = 14
        d.act("ai", "drink:1")
        b.act("drink:2")
        self.assertEqual(b.view()["winner"], "player")
        b.end()
        next_match = b.start(seed=3)
        self.assertEqual(next_match["round"], 1)
        self.assertEqual(next_match["player"]["limit"], 12)
        self.assertEqual(next_match["ai"]["limit"], 15)
        self.assertEqual(set(b.progress()), {"level", "xp"})
        restored = Brain(progress=b.progress()).start(seed=4)
        self.assertEqual(restored["player"]["limit"], 15)


if __name__ == "__main__":
    unittest.main()
