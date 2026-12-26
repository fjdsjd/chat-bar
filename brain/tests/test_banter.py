"""Direct speech, private hand synchronization and bilingual validation."""

import threading
import unittest
from unittest.mock import patch

from brain import Brain, banter, native
from brain.card_catalog import NAMES, CATALOG
from brain.tests.test_native import dumps, frame


def hand(revision=41, turn=3):
    return dict(round=turn, revision=revision, cards=[
        dict(id=3,level=2), dict(id=4,level=0), dict(id=3,level=2)])


class PrivateSpeech(unittest.TestCase):
    def setUp(self):
        self.b = Brain({"language":"zh","voice_language":"ja"})
        self.frame = frame(turn="player", ai=dict(drunk=7, limit=15, hand_count=3),
                           bottles=[dict(strength=x) for x in (5,1,1)])

    def test_both_arrival_orders_match_public_revision_without_exposing_cards(self):
        for first in ("hand", "public"):
            self.b.native_end()
            packet = hand()
            if first=="hand":
                self.assertTrue(self.b.native_hand(packet))
            public = self.b.native_public(self.frame)
            self.assertEqual(public, native.public_view(self.frame))
            self.assertNotIn("cards", dumps(public))
            if first=="public":
                self.assertTrue(self.b.native_hand(packet))
            packet["cards"].clear()
            with patch.object(self.b._agent, "invoke", return_value={"speech":"你猜呀。|当ててみて。"}) as llm:
                self.assertEqual(self.b.chat("你在想什么？"), "你猜呀。")
                prompts = llm.call_args.args[0]
            self.assertIn(CATALOG, prompts[0]["content"])
            self.assertNotRegex(prompts[0]["content"], "例如|比如|示例台词|假装留着|替换牌名")
            user = prompts[1]["content"]
            self.assertIn("我3张，对方2张", user)
            self.assertIn("+1、+1、+5", user)
            self.assertEqual(user.count("冷静／クールダウン Lv.2"), 2)
            self.assertIn("恶魔的祝福／悪魔の祝福（未达门槛）",user)
            for private in ("地狱味美思", "PLAYER_ONLY","SECRET","UNSEEN","PRIVATE_HAND","cup1"):
                self.assertNotIn(private, dumps(prompts))

    def test_pipe_delivery_while_taunt_is_waiting(self):
        self.b.native_public(self.frame)
        sent = threading.Event()
        def deliver():
            with self.b._hand_ready:
                sent.set()
                self.assertTrue(self.b.native_hand(hand()))
        with patch.object(self.b._agent, "invoke", return_value={
            "speech":"我还留着冷静哦。|クールダウンならあるよ。"}) as llm:
            worker = threading.Thread(target=deliver)
            with self.b._hand_ready:
                worker.start()
                answer = self.b.taunt()
            worker.join(2)
        self.assertTrue(sent.is_set())
        self.assertEqual(answer,"我还留着冷静哦。")
        self.assertIn("冷静／クールダウン Lv.2",dumps(llm.call_args.args[0]))
        self.assertEqual(self.b.taunt(),"")

    def test_invalid_private_frames_are_not_prompt_fields(self):
        self.b.native_public(self.frame)
        for packet in (None, self.frame, dict(hand(),owner="player"), hand(40), hand(41,2),
                       dict(hand(), cards="private"),dict(hand(), cards=[]),
                       dict(hand(), cards=[dict(id=4,level=1,title="forged")]*3)):
            self.assertFalse(self.b.native_hand(packet))
        for bad in (dict(id=0,level=1),dict(id=11,level=1),dict(id=1,level=5),
                    dict(id=True,level=2),dict(id=9,level=-1),dict(id=9,level=False)):
            self.assertFalse(self.b.native_hand(dict(hand(),cards=[bad]*3)))
        self.assertFalse(self.b._hands)
        self.assertTrue(self.b.native_hand(hand()))
        self.assertFalse(self.b.native_hand(dict(hand(),cards=[dict(id=9,level=1)]*3)))
        self.b.native_public(dict(self.frame,revision=42,enabled=False))
        self.assertFalse(self.b._hands)
        self.assertFalse(self.b.native_hand(hand(42)))

    def test_future_packet_cannot_replace_current_before_public_observation(self):
        self.b.native_public(self.frame)
        self.b.native_hand(hand())
        self.b.native_hand(dict(hand(42), cards=[dict(id=10,level=1)]*3))
        with patch.object(self.b._agent, "invoke", return_value={"speech":"来吧。|おいで。"}) as llm:
            self.b.chat("这局呢？")
            before = llm.call_args.args[0][1]["content"]
            self.b.native_public(dict(self.frame,revision=42))
            self.b.chat("你呢？")
            after = llm.call_args.args[0][1]["content"]
        self.assertNotIn("重置一饮",before)
        self.assertIn("重置一饮",after)
        self.assertNotIn("恶魔的祝福",after)
        self.b.native_end()
        self.assertFalse(self.b._hands)

    def test_all_titles_are_model_choices_not_program_substitutions(self):
        for key,(zh,ja) in NAMES.items():
            with self.subTest(key=key):
                self.b.native_end()
                self.b.native_hand(hand())
                self.b.native_public(self.frame)
                line = f"我留着{zh}呢。|{ja}は取ってあるよ。"
                with patch.object(self.b._agent,"invoke",return_value={"speech":line}):
                    answer=self.b.chat("你还有什么牌？")
                self.assertEqual((str(answer),answer.spoken),tuple(line.split("|")))
                self.assertEqual(self.b._native,native.public_view(self.frame))

    def test_same_model_line_is_never_filled_in_by_the_controller(self):
        self.b.native_public(self.frame)
        self.b.native_hand(hand())
        zh, ja = "我的底牌还没亮呢。", "切り札はまだ見せてないよ。"
        with patch.object(self.b._agent,"invoke",return_value={"speech":zh+"|"+ja}):
            answer=self.b.chat("你手里有什么牌？")
        self.assertEqual((str(answer), answer.spoken),(zh,ja))

    def test_malformed_pairs_never_create_an_alternative_named_bluff(self):
        self.b.native_public(self.frame)
        self.b.native_hand(hand())
        for raw in ("我藏了冷静。|悪魔の祝福があるよ。", "我有两张查验。|チェックが一枚ね。",
                    "我藏着检验。|チェックがあるよ。","我有双杯双饮哦。|トゥーハンドは…",
                    "我有查验。|チェックで左のグラスは水よ。","你有查验。|あなたはチェックを持っているよ。"):
            with patch.object(self.b._agent,"invoke",return_value={"speech":raw}):
                answer=self.b.chat("你还有什么牌？")
            self.assertFalse(banter.mentions_card(answer))
            self.assertFalse(banter.mentions_card(answer.spoken))
            self.assertFalse(banter.forbidden(answer,answer.spoken))

    def test_card_mentions_are_not_queued_as_demonstrations(self):
        self.b.native_public(self.frame)
        self.b.native_hand(hand())
        with patch.object(self.b._agent,"invoke",return_value={"speech":"我有错乱之钟哦。|錯乱の鐘があるよ。"}) as llm:
            self.b.chat("你还有双杯双饮吗？")
            self.b.chat("你紧张吗？")
            self.assertNotIn("我有错乱之钟",dumps(llm.call_args.args[0]))
            self.assertNotIn("你还有双杯双饮吗",dumps(llm.call_args.args[0]))

    def test_original_card_names_and_ordinary_words(self):
        self.assertFalse(banter.mentions_card("你先冷静下来。"))
        for names in NAMES.values():
            self.assertTrue(banter.mentions_card("你有"+names[0]+"吗？"))
            self.assertTrue(banter.mentions_card(names[1]+"ならあるよ。"))
        self.assertTrue(banter.forbidden("检 验", "試して。"))
        self.assertFalse(banter.forbidden("查验","チェック"))

    def test_bad_local_answer_regenerates_without_an_example_or_a_substitution(self):
        b = Brain(dict(language="zh", voice_language="ja", builtin=True,
                       base_url="http://127.0.0.1:1234/v1", model="Qwen3-4B-Instruct-2507"))
        b.native_public(self.frame)
        b.native_hand(hand())
        for q, wrong, valid in (
            ("你藏了什么牌？","我有冷静和查验。|クールダウンとチェックがあるよ。",
             "我留着天堂地狱呢。|天国地獄ならあるよ。"),
            ("用冰锥后上限下局会恢复吗？","下局会恢复呀。|次の勝負で元に戻るよ。",
             "下局也不会恢复哦。|次の勝負でも戻らないよ。"),
            ("恶魔的祝福能让水翻倍吗？","水不会翻倍。|水は対象外だよ。",
             "水也能翻倍呀。|水も倍になるよ。")):
            with self.subTest(q=q), patch.object(b._agent, "invoke",
                    side_effect=[{"speech":wrong},{"speech":valid}]) as llm:
                answer = b.chat(q)
                self.assertEqual(llm.call_count, 2)
                self.assertEqual((str(answer),answer.spoken),tuple(valid.split("|")))
                self.assertNotIn(wrong.split("|")[0],dumps(llm.call_args.args[0]))
                self.assertNotIn(valid.split("|")[0],dumps(llm.call_args.args[0]))


if __name__ == "__main__":
    unittest.main()
