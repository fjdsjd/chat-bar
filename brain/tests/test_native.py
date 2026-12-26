"""Synthetic Unreal frames. No game, model, or network access required."""

from copy import deepcopy
import json
from threading import Event, Thread
import unittest
from unittest.mock import patch

from brain import Brain, native


def frame(**changes):
    data = {
        "round": 3, "revision": 41, "first": "player", "turn": "ai", "phase": "pick",
        "player": dict(drunk=6, limit=15, count=2, cards=["PLAYER_ONLY"]),
        "ai": dict(drunk=11, limit=15, count=2, cards=["PRIVATE_HAND"]),
        "cups": [
            dict(id=1, known=True, label="地狱味美思 +1", taken=False),
            dict(id=2, known=False, label="PLAYER_ONLY +99", strength=99, taken=False),
            dict(id=3, known=False, label="UNSEEN +98", strength=98, taken=True),
        ],
        "log": ["PLAYER_ONLY", "PRIVATE_HAND"], "secret": "PRIVATE_SEED",
        "actions": [
            {"id": "cup1", "kind": "drink", "cup": 1, "hint": "SECRET_HINT"},
            {"id": "cup2", "kind": "drink", "cup": 2, "label": "PLAYER_ONLY"},
            {"id": "cup3", "kind": "drink", "cup": 3},
        ],
    }
    return {**data, **changes}


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False)


class NativeTests(unittest.TestCase):
    def test_same_public_pool_after_shuffle(self):
        pool = [dict(strength=s) for s in (5, 1, 5)]
        a = native.public_view(frame(bottles=pool))
        b = native.public_view(frame(bottles=pool[1:] + pool[:1]))
        self.assertEqual(a,b)
        self.assertIn("+1、+5、+5", a["log"][-1])
        self.assertNotIn("cups", a)
        self.assertNotIn("99", dumps(a))

    def test_round_order_and_result_belong_to_unreal(self):
        for first, other in (("player", "ai"), ("ai", "player")):
            self.assertEqual(native.next_first(first, 1, 5), "ai")
            self.assertEqual(native.next_first(first, 9, 5), "player")
            self.assertEqual(native.next_first(first, 5, 5), other)
        b = Brain()
        over = frame(winner="draw")
        self.assertEqual(b.native_public(over)["turn"], "over")
        self.assertEqual(b.native_decide(over), "")
        self.assertEqual(b.native_decide(frame(round=4)), "")
        b.native_end()
        b.native_public(frame(turn="player"))
        self.assertEqual(b.native_decide(frame()), "")  # same revision, wrong acting seat
        self.assertEqual(b.native_decide(frame(revision=40)), "")
        self.assertEqual(b.native_decide(frame(revision=42)), "cup1")
        self.assertEqual(b.progress(), {"level": 1, "xp": 0})

    def test_private_labels_and_public_conversation_are_separate(self):
        b = Brain()
        packet = frame()
        context = b.native_public(packet)
        for forbidden in ("cups", "cards", "actions", "label", "SECRET", "PRIVATE", "PLAYER_ONLY"):
            self.assertNotIn(forbidden, dumps(context))
        context["log"].append("ALTERED")
        requests = []

        def generate(prompts, choices=None, **kw):
            requests.append(dumps(prompts))
            if choices:
                self.assertEqual(choices, ["cup1", "cup2"])
                return {"selected": "cup2"}
            return {"speech": "有本事就来呀。"}

        with patch.object(b._agent, "invoke", side_effect=generate):
            self.assertEqual(b.native_decide(packet), "cup2")
            self.assertIn("1=地狱味美思 +1", requests[0])
            self.assertIn("2=?", requests[0])
            self.assertIn("3=已取", requests[0])
            self.assertEqual(b.chat("你的查验结果呢？"), "有本事就来呀。")
            b.native_public(frame(turn="player", revision=42))
            self.assertTrue(b.taunt() == "")  # repeated phrase is suppressed
            for log in requests[1:]:
                self.assertNotIn("地狱味美思", log)
                self.assertNotIn("cup1", log)
                self.assertNotIn("ALTERED", log)
            self.assertNotIn("你的查验结果呢", requests[-1])
            for forbidden in ["PLAYER_ONLY", "UNSEEN", "PRIVATE", "SECRET", "+99", "+98"]:
                self.assertNotIn(forbidden, dumps(requests))
        altered = deepcopy(packet)
        altered["cups"][1].update(known=True, verified_by="player", strength=75)
        self.assertEqual(native.decision_view(packet), native.decision_view(altered))

    def test_all_action_types_and_fallback_remain_legal(self):
        b = Brain()
        cards = frame(phase="card", actions=[
            dict(id="card1", kind="card", level=3, card="DA_SkillItemV2_0001"),
            dict(id="card2", kind="card", level=2, card="CoolDown"),
            dict(id="card3", kind="card", card="Doping", enabled=False),
            dict(id="pass", kind="pass"),
        ])
        bottles = frame(phase="bottle", revision=42,
                        bottles=["地狱龙舌兰 +5", "地狱味美思 +1"],
                        actions=[dict(id=f"bottle{n}", kind="bottle") for n in (1, 2, 3)])
        with patch.object(b._agent, "invoke", return_value={"selected": "cup3"}) as tool:
            # The verified +1 cup is safe at 11/15. Save the costly ice pick.
            self.assertEqual(b.native_decide(cards), "card1")
            self.assertEqual(tool.call_args.args[1], ["card1", "card2", "pass"])
            self.assertIn("查验 Lv.3", dumps(tool.call_args.args[0]))
            self.assertEqual(b.native_decide(bottles), "bottle2")
            self.assertEqual(tool.call_args.args[1], ["bottle1", "bottle2"])
            self.assertEqual(b.native_decide(frame(revision=43)), "cup1")
            self.assertTrue(b.last_error)
        single = frame(revision=44, actions=[dict(id="cup2", kind="drink", cup=2)])
        with patch.object(b._agent, "invoke") as tool:
            self.assertEqual(b.native_decide(single), "cup2")
            tool.assert_not_called()

    def test_bridge_targeted_card_and_unordered_bottles(self):
        payload = frame(phase="card", bottles=[
            {"drink_id": 20, "strength": 5}, {"drink_id": 10, "strength": 1},
            {"drink_id": 50, "strength": 1},
        ], actions=[
            dict(id="card1:1", kind="card", level=1, card="DA_SkillItemV2_0001", cup=1),
            dict(id="card1:2", kind="card", level=1, card="DA_SkillItemV2_0001", cup=2),
            dict(id="card1:3", kind="card", level=1, card="DA_SkillItemV2_0001", cup=3),
            dict(id="card2:1", kind="card", level=1, card="DA_SkillItemV2_0004", cup=2),
            dict(id="pass", kind="pass"),
        ])
        view = native.decision_view(payload)
        self.assertEqual([x["id"] for x in view["actions"]], ["card1:2", "pass"])
        self.assertEqual(Brain().native_decide(payload), "card1:2")
        payload["bottles"].reverse()
        self.assertEqual(native.decision_view(payload), view)

    def test_native_first_round_callback_compatibility(self):
        public = dict(round=1, revision=4, turn="ai", phase="card", first="player",
                      bottles=[dict(strength=n) for n in (5,1,5)],
                      player=dict(drunk=1, limit=72, count=2), ai=dict(drunk=1, limit=117, count=2))
        packet = dict(public, id=1,
                      cups=[dict(id=n, taken=n == 2) for n in (1, 2, 3)],
                      bottles=[dict(drink_id=k, strength=d) for k, d in ((10, 1), (100, 5), (110, 5))],
                      actions=[dict(kind="card", id=f"card1:{n}", card="DA_SkillItemV2_0001", level=1, cup=n)
                               for n in (1, 3)] + [dict(kind="pass", id="pass")])
        b = Brain()
        self.assertEqual(b.native_public(public), native.public_view(packet))
        self.assertIn("酒组度数（与杯位无关）+1、+5、+5。",native.public_view(public)["log"])
        with patch.object(b._agent, "invoke", return_value={"selected": "card1:3"}) as call:
            self.assertEqual(b.native_decide(packet), "card1:3")
            self.assertEqual(call.call_args.args[1], ["card1:1", "card1:3", "pass"])
            self.assertIn("我 1/117，对方 1/72", call.call_args.args[0][1]["content"])

    def test_illegal_or_duplicated_action_data_never_reaches_agent(self):
        b = Brain()
        with patch.object(b._agent, "invoke") as tool:
            for actions in (
                [], [dict(id="cup1", kind="drink", cup=2)],
                [dict(id="cup1", kind="drink", cup=1)] * 2,
                [dict(id="cup3", kind="drink", cup=3)],
                [dict(id="card1", kind="card", card="Check")],
                [dict(id="cup4", kind="drink", cup=4)],
                [dict(id="cup1\nPRIVATE", kind="drink", cup=1)],
            ):
                self.assertEqual(b.native_decide(frame(actions=actions)), "")
            tool.assert_not_called()

    def test_inflight_text_and_asr_reconsider_once_then_expire(self):
        b = Brain({"timeout": 15})
        b.native_public(frame(turn="player", revision=40))
        entered = Event()
        go = Event()
        decisions, results = [], []

        def generate(messages, choices=None, **kwargs):
            if not choices:
                return {"speech": "[.3,.4,-.2,.2,.1]你可真会骗人呀。"}
            decisions.append((dumps(messages), kwargs["timeout"]))
            if len(decisions) == 1:
                entered.set()
                go.wait(3)
                return {"selected": "cup1"}
            return {"selected": "cup2"}

        with patch.object(b._agent, "invoke", side_effect=generate):
            b.chat("先前的提示")
            worker = Thread(target=lambda: results.append(b.native_decide(frame())))
            worker.start()
            self.assertTrue(entered.wait(2))
            # The desktop controller forwards a finalized transcript through
            # the exact same chat entry point as a keyboard submission.
            b.chat("键入消息：第二杯给你。")
            b.chat("语音识别：你敢喝吗？")
            go.set()
            worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results, ["cup2"])
            self.assertEqual(len(decisions), 2)
            self.assertIn("先前的提示", decisions[0][0])
            self.assertNotIn("先前的提示", decisions[1][0])
            self.assertIn("键入消息", decisions[1][0])
            self.assertIn("语音识别", decisions[1][0])
            self.assertLessEqual(decisions[1][1], decisions[0][1])
            b.native_decide(frame(round=4, revision=50))
            self.assertIn("第 4 轮", decisions[-1][0])
            for term in ("第 3 轮", "键入消息", "语音识别"):
                self.assertNotIn(term, decisions[-1][0])
            b.native_end()
            b.native_decide(frame(round=1, revision=1))
            self.assertNotIn("键入消息", decisions[-1][0])
            self.assertNotIn("语音识别", decisions[-1][0])

    def test_taunt_has_no_private_result_and_uses_latest_public_side(self):
        b = Brain()
        with patch.object(b._agent, "invoke", return_value={"speech": "[.4,-.2,.5,.2,-.3]再猜猜嘛！"}) as call:
            b.native_public(frame())
            self.assertEqual(b.taunt(), "")
            b.native_public(frame(turn="player", revision=42))
            b.commit_story("今天也想碰杯呢。", "BATTLE_BOTTLE_PHASE000_240")
            self.assertEqual(b.taunt(), "再猜猜嘛！")
            self.assertEqual(b.last_delivery["ending"], -0.3)
            prompt = dumps(call.call_args.args[0])
            self.assertIn("轮到对方选杯", prompt)
            self.assertNotIn("地狱味美思", prompt)
            self.assertEqual(b.taunt(), "")
            self.assertEqual(call.call_count, 1)
            b.native_end()
            self.assertEqual(b.taunt(), "")
            self.assertEqual(b.chat("坐下吧。"), "再猜猜嘛！")
            self.assertNotIn("原生对战", dumps(call.call_args.args[0]))

    def test_old_decision_is_not_returned_after_new_frame_or_exit(self):
        for leave in (True, False):
            b = Brain()
            entered, go = Event(), Event()
            answer = []

            def slow(*args, **kw):
                entered.set()
                go.wait(3)
                return {"selected": "cup1"}

            with patch.object(b._agent, "invoke", side_effect=slow):
                worker = Thread(target=lambda: answer.append(b.native_decide(frame())))
                worker.start()
                self.assertTrue(entered.wait(2))
                if leave:
                    b.native_end()
                else:
                    b.native_public(frame(turn="player", revision=42))
                go.set()
                worker.join(4)
                self.assertEqual(answer, [""])

    def test_translation_is_a_stateless_single_line_request(self):
        b = Brain({"text_language": "zh", "language": "ja"})
        b.native_public(frame())
        with patch.object(b._agent, "invoke", return_value={"speech": "[.6,-.3,.4,.5,.2]随你挑呀。"}):
            self.assertEqual(b.chat("这句话不能进入翻译请求"), "随你挑呀。")
        with patch.object(b._agent, "invoke", return_value={"speech": "選んでいいよ。"}) as invoke:
            self.assertEqual(b.translate("随你挑呀。", "zh", "ja"), "選んでいいよ。")
            self.assertEqual(invoke.call_args.kwargs["translation"], "ja")
            prompt = dumps(invoke.call_args.args[0])
            for forbidden in ("这句话不能进入翻译请求", "PRIVATE", "原生对战", "地狱味美思"):
                self.assertNotIn(forbidden, prompt)
            self.assertEqual(b.last_delivery["pitch"], .6)
            self.assertEqual(b.translate("随你挑呀。", "zh-Hans", "zh"), "随你挑呀。")
            self.assertEqual(invoke.call_count, 1)
            invoke.return_value = {"speech": "随你挑呀。"}
            self.assertEqual(b.translate("選んでいいよ。", "ja", "zh"), "随你挑呀。")
            invoke.return_value = {"speech": "どれを飲むか、俺は当ててみせるよ。"}
            self.assertEqual(b.translate("你喝哪杯我可得猜对啦～", "zh", "ja"),
                             "どれを飲むか、わたしは当ててみせるよ。")
            invoke.return_value = {"error": "测试失败"}
            self.assertEqual(b.translate("你说什么？", "zh", "ja"), "")
            self.assertEqual(b.last_error, "测试失败")


if __name__ == "__main__":
    unittest.main()
