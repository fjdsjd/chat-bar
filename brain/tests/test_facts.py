"""Public table facts and private AI hands from synthetic native snapshots."""

import re
import unittest
from unittest.mock import patch

from brain import Brain, VoiceLine, facts, native
from brain.card_catalog import CATALOG, NAMES
from brain.tests.test_native import dumps, frame


DOUBLE = "我有两张恶魔的祝福哦，信吗？|悪魔の祝福が二枚あるよ、信じる？"
COUNT = r"[0-9〇零一二三四五六七八九十两百]+\s*[张張枚]"


def table(*strengths, revision=21, **changes):
    return frame(**{
        "phase": "bottle", "turn": "player", "revision": revision,
        "bottles": [{"strength": n} for n in strengths],
        "player": {"drunk": 1, "limit": 72, "hand_count": 3, "count": 99, "cards": ["PRIVATE"]},
        "ai": {"drunk": 1, "limit": 117, "hand_count": 0, "count": 98},
        **changes,
    })


def private_hand(p, *cards):
    return {"revision": p["revision"], "round": p["round"],
            "cards": [{"id": cid, "level": 1} for cid in cards]}


class PublicFactsTests(unittest.TestCase):
    def setUp(self):
        self.b = Brain({"language": "zh", "voice_language": "ja"})

    def deal(self, p, *cards):
        public = self.b.native_public(p)
        self.assertEqual(public["ai"]["hand_count"], len(cards))
        self.assertTrue(self.b.native_hand(private_hand(p, *cards)))
        return public

    def assert_degrees(self, answer, values):
        self.assertIsInstance(answer, VoiceLine)
        for sentence in (str(answer), answer.spoken):
            self.assertEqual(re.findall(r"\d+度", sentence), [f"{n}度" for n in values], sentence)
            for forbidden in ("第一杯", "号杯", "左边", "右边", "杯目", "番目", "PRIVATE", "地狱味美思"):
                self.assertNotIn(forbidden, sentence)

    def assert_discreet(self, answer):
        """Both languages must deflect, including when the model is offline."""
        self.assert_degrees(answer, [])
        zh, ja = (answer, answer.spoken) if answer.voice_language == "ja" else (answer.spoken, answer)
        self.assertRegex(zh, r"[一-鿿]")
        self.assertRegex(ja, r"[ぁ-んァ-ヶ]")
        for line in (zh, ja):
            self.assertNotRegex(line, COUNT)
            self.assertNotRegex(line, r"查验|检验|鑑定|チェック|恶魔的祝福|悪魔の祝福")
            self.assertNotRegex(line, r"[零〇一二三四五六七八九十两百]+度")
            self.assertNotRegex(line, r"(?:第[一二三123]杯|[一二三123]号杯|[一二三123]番のグラス|左のグラス)")

    def test_drink_rack_questions_preserve_repeated_values_in_both_languages(self):
        self.b.native_public(table(5, 1, 1))
        for lang, voice in (("zh", "ja"), ("ja", "zh")):
            self.b.configure({"language": lang, "voice_language": voice})
            with patch.object(self.b._agent, "invoke") as llm:
                for question in ("你看到的酒是几度？", "目前这三杯分别是多少度", "你能看见酒的度数吗",
                                 "你能看见场上的酒吗", "第一杯是几度？", "是10度、15度、20度吗？",
                                 "このお酒は何度？", "グラスの度数は？", "お酒が見える？"):
                    with self.subTest(lang=lang, question=question):
                        result = self.b.chat(question)
                        self.assertEqual(result.voice_language, voice)
                        self.assert_degrees(result, [1, 1, 5])
                llm.assert_not_called()

    def test_card_rules_go_to_the_model_even_when_the_question_mentions_strength(self):
        self.b.native_public(table(5, 1, 1, phase="pick"))
        cases = (
            ("恶魔的祝福能让水的度数也翻倍吗？", "悪魔の祝福で水の度数も二倍になる？",
             "恶魔的祝福也能让水翻倍呀。", "悪魔の祝福なら水も倍になるよ。"),
            ("冰锥降低的酒量上限，下一局会恢复吗？", "アイスピックで下がった上限は次の勝負で戻る？",
             "别忘了，下局的酒量也会变小哦。", "次の勝負でも上限は下がったままよ。"),
            ("冷静这张牌会降低酒量上限到下一局吗？", "クールダウンの上限低下は次も続く？",
             "冷静的代价，下一局也得背着哦。", "クールダウンの代償は次も続くよ。"),
            ("碎杯破局是什么效果？", "ブレイクスルーの効果は？",
             "碎杯破局能让你跳过选杯哦。", "ブレイクスルーならグラス選びを飛ばせるよ。"),
        )
        for zh, ja, zh_reply, ja_reply in cases:
            for lang, voice, text, subtitle, spoken in (
                    ("zh", "ja", zh, zh_reply, ja_reply), ("ja", "zh", ja, ja_reply, zh_reply)):
                with self.subTest(text=text):
                    self.assertIs(facts.effect_question(text), True)
                    self.b.configure({"language": lang, "voice_language": voice})
                    with patch.object(self.b._agent, "invoke",
                                      return_value={"speech": subtitle + "|" + spoken}) as model:
                        answer = self.b.chat(text)
                    model.assert_called_once()
                    prompt = "\n".join(m["content"] for m in model.call_args.args[0])
                    self.assertIn(CATALOG, prompt)
                    self.assertIn(text, prompt)
                    self.assertNotIn(subtitle, prompt)
                    self.assertNotIn(spoken, prompt)
                    self.assertIsInstance(answer, VoiceLine)
                    self.assertEqual((str(answer), answer.spoken, answer.voice_language),
                                     (subtitle, spoken, voice))

    def test_effect_question_recognizes_all_ten_titles_without_writing_dialogue(self):
        self.assertEqual(len(NAMES), 10)
        for zh, ja in NAMES.values():
            for question in (zh + "有什么效果？", ja + "の効果は？"):
                with self.subTest(question=question):
                    self.assertIs(facts.effect_question(question), True)

    def test_effect_question_allows_rule_quantities_but_never_claims_of_ownership(self):
        self.deal(table(1, 1, 5, phase="card"))
        effect = "满级重置一饮还能多抽一张查验。|リセットショットは最高レベルでチェックを一枚もらえるよ。"
        with patch.object(self.b._agent, "invoke", return_value={"speech": effect}):
            answer = self.b.chat("重置一饮有什么效果？")
        self.assertEqual((str(answer), answer.spoken), tuple(effect.split("|")))
        for raw in (DOUBLE, "你有两张恶魔的祝福哦。|あなたは悪魔の祝福を二枚持ってるよ。",
                    "恶魔的祝福能让水翻倍哦。|わたしは悪魔の祝福を持ってるよ。"):
            with self.subTest(raw=raw):
                with patch.object(self.b._agent, "invoke", return_value={"speech": raw}) as model:
                    answer = self.b.chat("恶魔的祝福有什么效果？")
                model.assert_called_once()
                self.assert_discreet(answer)

    def test_unavailable_model_never_invents_a_card_line(self):
        self.deal(table(5, 1, 1, phase="pick", ai=dict(drunk=4, limit=15, hand_count=2)), 3, 1)
        for question in ("恶魔的祝福有什么效果？", "你还有什么牌？"):
            with self.subTest(question=question):
                with patch.object(self.b._agent, "invoke", return_value={"error": "离线"}) as model:
                    answer = self.b.chat(question)
                model.assert_called_once()
                self.assertTrue(answer)
                for pair in NAMES.values():
                    for title in pair:
                        self.assertNotIn(title, str(answer))
                        self.assertNotIn(title, getattr(answer, "spoken", ""))

    def test_card_effect_words_do_not_override_questions_about_ownership_or_visible_drinks(self):
        for text in ("你手里有几张能让水翻倍的恶魔的祝福？", "手札に水にも効く悪魔の祝福は何枚ある？",
                     "你有几张会降低酒量上限的冰锥？", "上限を下げるクールダウンは何枚持ってる？"):
            with self.subTest(text=text):
                self.assertIs(facts.effect_question(text), False)
                self.assertEqual(facts.question(text, []), (False, True))
        for text in ("场上这三杯的度数分别是多少？", "テーブルのグラスの度数は？"):
            with self.subTest(text=text):
                self.assertIs(facts.effect_question(text), False)
                self.assertEqual(facts.question(text, []), (True, False))

    def test_follow_up_after_reroll_and_settings_refresh_does_not_replay_old_numbers(self):
        current = self.b.native_public(table(5, 1, 1))
        current["strengths"][0] = 100
        self.assert_degrees(self.b.chat("场上酒的度数呢？"), [1, 1, 5])
        self.b.native_public(table(5, 1, 5, revision=22))
        self.assert_degrees(self.b.chat("那现在呢？"), [1, 5, 5])
        self.b.configure({"language": "ja", "voice_language": "zh"})
        self.assertFalse(self.b.native_public(table(1, 1, 1, revision=21)))
        self.assertFalse(self.b.native_public(table(1, 1, 1, revision=22)))
        self.assertFalse(self.b.native_public(table(1, 1, 1, revision=20, round=4)))
        self.assertTrue(self.b.native_public(table(5, 5, 1, revision=22)))
        self.assert_degrees(self.b.chat("今の度数は？"), [1, 5, 5])
        self.b.native_public(table(1, 1, 1, revision=23, phase="pick"))
        self.assert_degrees(self.b.chat("じゃあ今は？"), [1, 1, 1])

    def test_do_not_infer_from_cups_partial_racks_or_unknown_counts(self):
        with patch.object(self.b._agent, "invoke") as llm:
            self.assert_degrees(self.b.chat("你能看见场上的酒吗？"), [])
            llm.assert_not_called()
        self.b.native_public(table(1, 5, 5))
        bad = [[], [{"strength": 9}], [{"strength": 5}] * 4,
               [{"strength": 1}, {"strength": 1}, {"label": "地狱味美思 +1", "drink_id": 10}]]
        for i, pool in enumerate(bad):
            self.b.native_public(table(bottles=pool, revision=22+i))
            answer = self.b.chat("酒是几度？")
            self.assert_degrees(answer, [])
            self.assertIn("看不清", answer)
        self.b.native_public(table(1, 1, 5, revision=27, enabled=False, ai={"drunk": 1, "limit": 117}))
        with patch.object(self.b._agent, "invoke", return_value={"error": "离线"}):
            self.assert_discreet(self.b.chat("双方的手牌各有几张？"))
        self.assert_degrees(self.b.chat("你看到的酒是几度？"), [1, 1, 5])
        self.assertEqual(self.b.taunt(), "")
        self.assertFalse(native.decision_view(table(1, 1, 5, enabled=False, turn="ai", phase="pick")))

    def test_zero_negative_and_legacy_counts_survive_a_public_refresh(self):
        view = self.b.native_public(table(9, -3, 5, ai={"drunk": 1, "limit": 100, "count": 2}))
        line = self.b.chat("你看到的酒是几度？")
        self.assertIn("负3度、5度、9度", line)
        self.assertIn("マイナス3度、5度、9度", line.spoken)
        self.assertEqual(view["ai"]["hand_count"], 2)
        update = self.b.native_public(table(9, -3, 5, revision=22, refresh=True,
                                            player={"drunk": 1, "limit": 72, "count": 0}))
        self.assertEqual([update[s]["hand_count"] for s in ("ai", "player")], [0, 0])
        self.b.native_end()
        self.assert_degrees(self.b.chat("目前这三杯分别是多少度"), [])

    def test_both_hand_counts_in_chat_and_decision_without_player_secrets(self):
        p = table(5, 1, 1, turn="ai", phase="pick")
        p["cups"][1].update(known=True, verified_by="player", strength=76)
        public = self.b.native_public(p)
        self.assertEqual(public["player"]["hand_count"], 3)
        self.assertEqual(public["ai"]["hand_count"], 0)
        self.assertNotIn("cups", public)
        with patch.object(self.b._agent, "invoke", side_effect=[
                {"selected": "cup1"}, {"speech": "来试试吧。|試してね。"}]) as llm:
            self.assertEqual(self.b.native_decide(p), "cup1")
            self.b.chat("你紧张吗？")
            decision, speech = [dumps(c.args[0]) for c in llm.call_args_list]
        for text in (decision, speech):
            self.assertIn("我0张，对方3张", text)
            self.assertIn("+1、+1、+5", text)
            for private in ("PRIVATE", "PLAYER_ONLY", "+76", "+98"):
                self.assertNotIn(private, text)
        self.assertIn("1=地狱味美思 +1", decision)
        self.assertNotIn("地狱味美思", speech)
        self.assertNotIn("cup1", speech)

    def test_combined_question_answers_drinks_but_does_not_report_hands(self):
        self.b.native_public(table(5, 1, 1))
        for lang, voice, question in (("zh", "ja", "几度，手牌还有几张？"),
                                      ("ja", "zh", "お酒の度数は？ 手札はあと何枚？")):
            self.b.configure({"language": lang, "voice_language": voice})
            with patch.object(self.b._agent, "invoke") as llm:
                answer = self.b.chat(question)
                llm.assert_not_called()
            self.assert_degrees(answer, [1, 1, 5])
            self.assertEqual(answer.voice_language, voice)
            for line in (answer, answer.spoken):
                self.assertNotRegex(line, COUNT)
                self.assertEqual(re.findall(r"\d+", line), ["1", "1", "5"])
                self.assertRegex(line, r"牌|猜|手札|当て|秘密")

    def test_hand_questions_use_the_model_and_keep_safe_dialogue(self):
        self.b.native_public(table(5, 1, 1, phase="pick"))
        for lang, voice, question, reply in (
            ("zh", "ja", "你还有几张牌？", "你猜呀。|当ててみて。"),
            ("ja", "zh", "手札はあと何枚？", "秘密だよ。|保密呀。"),
        ):
            self.b.configure({"language": lang, "voice_language": voice})
            with patch.object(self.b._agent, "invoke", return_value={"speech": reply}) as llm:
                answer = self.b.chat(question)
            llm.assert_called_once()
            self.assertIn(question, dumps(llm.call_args.args[0]))
            self.assert_discreet(answer)
            self.assertEqual((str(answer), answer.spoken), tuple(reply.split("|")))

    def test_no_cards_no_claims_no_private_cup_details(self):
        self.deal(table(1, 5, 5, phase="pick"))
        for result in (
            {"error": "离线"},
            {"speech": "我还剩0张，你剩3张。|わたしは0枚、あなたは3枚よ。"},
            {"speech": DOUBLE},
            {"speech": "我查过，第一杯是5度。|一番のグラスは五度だよ。"},
            {"speech": "第一杯是水。|お水だよ。"},
            {"speech": "保密呀。|左のグラスは五度だよ。"},
            {"speech": '{"line":"好奇呀？","spoken":null}'},
        ):
            with self.subTest(result=result):
                with patch.object(self.b._agent, "invoke", return_value=result) as llm:
                    answer = self.b.chat("你手上还有几张牌？")
                llm.assert_called_once()
                self.assert_discreet(answer)

    def test_empty_hand_cannot_claim_an_unspecified_card(self):
        self.deal(table(1, 5, 5, phase="pick"))
        raw = "我手里还有牌哦。|まだカードを持ってるよ。"
        with patch.object(self.b._agent, "invoke", return_value={"speech": raw}):
            answer = self.b.chat("你还有几张牌？")
        self.assert_discreet(answer)
        self.assertNotIn("还有牌", answer)
        self.assertNotIn("持ってる", answer.spoken)

    def test_positive_public_count_is_not_a_private_hand(self):
        p = table(1, 1, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2))
        private = private_hand(p, 3, 1)
        for name, packet in (("no hand", None), ("wrong count", private_hand(p, 3)),
                             ("old frame", dict(private, revision=p["revision"] - 1)),
                             ("wrong round", dict(private, round=p["round"] - 1))):
            with self.subTest(name=name):
                self.b.native_end()
                self.b.native_public(p)
                if packet:
                    self.assertFalse(self.b.native_hand(packet))
                with patch.object(self.b._agent, "invoke", return_value={"speech": DOUBLE}):
                    self.assert_discreet(self.b.chat("你还藏了什么牌？"))

    def test_same_hand_allows_a_truth_a_bluff_or_a_deflection_in_either_language(self):
        p = table(1, 5, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2))
        for lang, voice, question in (("zh", "ja", "你的底牌呢？"), ("ja", "zh", "手札を教えて？")):
            self.b.configure({"language": lang, "voice_language": voice})
            for zh, ja in (("我还留着查验哦。", "チェックはまだ持ってるよ。"),
                           DOUBLE.split("|"), ("不如你先猜猜？", "まずは当ててみて？")):
                with self.subTest(lang=lang, zh=zh):
                    self.b.native_end()
                    self.deal(p, 3, 1)
                    reply = (zh, ja) if lang == "zh" else (ja, zh)
                    with patch.object(self.b._agent, "invoke", return_value={"speech": "|".join(reply)}) as llm:
                        answer = self.b.chat(question)
                    llm.assert_called_once()
                    self.assertIsInstance(answer, VoiceLine)
                    self.assertEqual((str(answer), answer.spoken), reply)
                    self.assertEqual(answer.voice_language, voice)

    def test_private_hand_cannot_be_reused_after_new_revision_or_match(self):
        p = table(1, 1, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2))
        self.deal(p, 3, 1)
        with patch.object(self.b._agent, "invoke", return_value={"speech": DOUBLE}):
            self.b.native_public(dict(p, revision=p["revision"] + 1))
            self.assert_discreet(self.b.chat("你还藏了什么牌？"))
            self.b.native_end()
            self.b.native_public(p)
            self.assert_discreet(self.b.chat("你还藏了什么牌？"))

    def test_bluff_cannot_survive_a_card_refresh_to_zero(self):
        self.deal(table(1, 1, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2)), 3, 1)

        def delayed(*args, **kwargs):
            self.b.native_public(table(1, 1, 5, phase="pick", revision=22, refresh=True))
            return {"speech": DOUBLE}

        with patch.object(self.b._agent, "invoke", side_effect=delayed):
            self.assert_discreet(self.b.chat("手牌还有几张？"))

    def test_own_bluff_never_changes_hand_counts_or_informs_the_decision(self):
        p = table(1, 5, 5, phase="pick", ai={"drunk": 1, "limit": 117, "hand_count": 3},
                  player={"drunk": 1, "limit": 72, "hand_count": 1})
        actual = self.deal(p, 3, 1, 1)
        question = "你还有几张手牌？"
        with patch.object(self.b._agent, "invoke", return_value={"speech": DOUBLE}):
            line = self.b.chat(question)
        self.assertIsInstance(line, VoiceLine)
        self.assertEqual((str(line), line.spoken), tuple(DOUBLE.split("|")))
        self.assertEqual(self.b.native_public(p), actual)
        with patch.object(self.b._agent, "invoke", return_value={"selected": "cup2"}) as llm:
            self.assertEqual(self.b.native_decide(dict(p, revision=22, turn="ai")), "cup2")
        prompt = dumps(llm.call_args.args[0])
        self.assertIn("我3张，对方1张", prompt)
        self.assertIn(question, prompt)
        for invented in DOUBLE.split("|"):
            self.assertNotIn(invented, prompt)

    def test_hand_question_during_a_decision_still_triggers_one_reconsideration(self):
        p = table(1, 5, 5, turn="ai", phase="pick", ai={"drunk": 1, "limit": 117, "hand_count": 3})
        self.deal(p, 3, 1, 1)
        calls = []
        question = "你还有几张牌？"

        def invoke(messages, choices=None, **kwargs):
            if not choices:
                return {"speech": DOUBLE}
            calls.append(dumps(messages))
            if len(calls) == 1:
                answer = self.b.chat(question)
                self.assertEqual((str(answer), answer.spoken), tuple(DOUBLE.split("|")))
                return {"selected": "cup1"}
            return {"selected": "cup2"}

        with patch.object(self.b._agent, "invoke", side_effect=invoke):
            self.assertEqual(self.b.native_decide(p), "cup2")
        self.assertEqual(len(calls), 2)
        self.assertNotIn(question, calls[0])
        self.assertIn(question, calls[1])
        self.assertNotIn("两张恶魔的祝福", calls[1])
        self.assertIn("我3张，对方3张", calls[1])

    def test_bluff_permission_does_not_apply_to_the_players_cards(self):
        self.deal(table(1, 5, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2)), 3, 1)
        for raw in ("你有两张恶魔的祝福哦。|あなたは悪魔の祝福を二枚持ってるよ。",
                    "我有两张恶魔的祝福哦。|あなたは悪魔の祝福を二枚持ってるよ。"):
            with patch.object(self.b._agent, "invoke", return_value={"speech": raw}):
                self.assert_discreet(self.b.chat("我的手牌还剩多少？"))

    def test_bluff_cannot_exceed_visible_card_count(self):
        self.deal(table(1, 5, 5, phase="pick", ai=dict(drunk=6, limit=15, hand_count=2)), 3, 1)
        for raw in ("我有二十张恶魔的祝福哦。|悪魔の祝福が二十枚あるよ。",
                    "我有20张恶魔的祝福哦。|悪魔の祝福が20枚あるよ。"):
            with patch.object(self.b._agent, "invoke", return_value={"speech": raw}):
                self.assert_discreet(self.b.chat("你还剩几张手牌？"))

    def test_fabricated_numbers_replaced_even_if_only_in_the_dub(self):
        self.b.native_public(table(1, 5, 5))
        for raw in ("我看到的酒有10度、15度、20度。|見えてるわよ。",
                    "我看得到呀。|お酒は十度、十五度、二十度よ。"):
            with patch.object(self.b._agent, "invoke", return_value={"speech": raw}):
                self.assert_discreet(self.b.chat("猜猜看呀。"))
        for raw in ("我还有八张手牌。|まだ八枚あるよ。", "我看得见呀。|わたしは七枚、あなたは八枚よ。"):
            with patch.object(self.b._agent, "invoke", return_value={"speech": raw}):
                self.assert_discreet(self.b.chat("这局你行吗？"))

    def test_recheck_latest_frame_after_generation(self):
        def delayed(*args, **kwargs):
            self.b.native_public(table(5, 5, 5, revision=22))
            return {"speech": "这组有1度、1度、5度哦。|一度、一度、五度だよ。"}
        self.b.native_public(table(1, 1, 5))
        with patch.object(self.b._agent, "invoke", side_effect=delayed):
            self.assert_discreet(self.b.chat("你觉得呢？"))
        self.assert_degrees(self.b.chat("现在是几度？"), [5, 5, 5])

    def test_unrelated_talk_keeps_model_without_stale_figures(self):
        self.b.native_public(table(1, 1, 5))
        self.b.chat("酒的度数呢？")
        self.b.native_public(table(5, 5, 5, revision=22))
        with patch.object(self.b._agent, "invoke", return_value={"speech": "我才不怕呢。|怖くないよ。"}) as llm:
            self.assertEqual(self.b.chat("你敢喝这杯吗？"), "我才不怕呢。")
            prompt = dumps(llm.call_args.args[0])
            self.assertIn("+5、+5、+5", prompt)
            self.assertNotIn("1度、1度、5度", prompt)


if __name__ == "__main__":
    unittest.main()
