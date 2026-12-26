"""One completion per paired line. Mock transport only, no model startup."""
from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
from threading import Event, Thread
import unittest
from unittest.mock import patch

from brain import Brain, VoiceLine, persona
from brain.card_catalog import CATALOG, NAMES
from brain.tests.test_brain import Handler
from brain.tests.test_facts import private_hand
from brain.tests.test_native import frame


class PairTests(unittest.TestCase):
    def test_dub_language_check(self):
        self.assertEqual(persona.paired_line('親愛なるデーリー、いい？','ja',24),'ダーリン、いい？')
        self.assertFalse(persona.paired_line('敢よ、一緒に飲もう！','ja',24))
        self.assertFalse(persona.paired_line('別急だよ、一緒に話すわ。','ja',24))
        self.assertEqual(persona.paired_line('勇敢だよ。','ja',24),'勇敢だよ。')

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)

    def setUp(self):
        self.server.calls = []
        self.cfg = dict(base_url=f"http://127.0.0.1:{self.server.server_port}/v1",
                        model="Qwen3-4B-Instruct-2507", language="zh", timeout=3, builtin=True)
        self.b = Brain(self.cfg)
        self.b.voice_language = "ja"

    def reply(self, content):
        self.server.next = lambda _: (200, {"content": content})

    def test_local_grammar_leaves_card_and_bluff_to_the_model(self):
        p = frame(phase="pick", turn="player", ai=dict(drunk=4, limit=77, hand_count=2))
        question = "你手里还有什么牌？"
        replies = (("我还留着查验哦。", "チェックはまだ持ってるよ。"),
                   ("我藏着恶魔的祝福呢。", "悪魔の祝福を隠してるよ。"),
                   ("我的底牌可还没亮呢～", "切り札はまだ見せてないよ。"))
        for zh, ja in replies:
            with self.subTest(zh=zh):
                self.b.native_end()
                self.b.native_public(p)
                self.assertTrue(self.b.native_hand(private_hand(p, 3, 1)))
                self.reply(f"(12,10,15,18,20)\n日：{ja}\n中：{zh}")
                line = self.b.chat(question)
                self.assertIsInstance(line, VoiceLine)
                self.assertEqual((str(line), line.spoken), (zh, ja))
                body = self.server.calls[-1][-1]
                self.assertNotIn("tools", body)
                grammar = body["grammar"]
                self.assertIn(r'"\n日：" japanese "\n中：" chinese', grammar)
                self.assertNotIn("切り札", grammar)
                self.assertNotIn("底牌", grammar)
                prompt = "\n".join(m["content"] for m in body["messages"])
                self.assertIn(CATALOG, prompt)
                self.assertIn(question, prompt)
                # The public catalogue and her real hand are facts. Neither is
                # an example line or an instruction to mention a specific card.
                outside_rules = prompt.replace(CATALOG, "")
                for known in ("冷静／クールダウン Lv.1", "查验／チェック Lv.1"):
                    self.assertIn(known, outside_rules)
                    outside_rules = outside_rules.replace(known, "")
                for titles in NAMES.values():
                    for title in titles:
                        self.assertNotIn(title, grammar)
                        self.assertNotIn(title, outside_rules)
                for forbidden in (zh, ja, "PLAYER_ONLY", "PRIVATE_HAND", "SECRET_HINT", "cup1"):
                    self.assertNotIn(forbidden, prompt)
        self.assertEqual(len(self.server.calls), len(replies))
        self.b.native_end()
        self.reply("(12,10,12,18,10)\n日：やってみて。\n中：试试看呀。")
        self.b.chat("你紧张吗？")
        outside = "\n".join(m["content"] for m in self.server.calls[-1][-1]["messages"])
        for private in (CATALOG, "冷静 Lv.1", "查验 Lv.1", question):
            self.assertNotIn(private, outside)

    def test_isolated_laugh_does_not_replace_a_full_dub(self):
        self.reply("(12,10,10,18,12)\n日：ふふ。\n中：哎呀，醉了还想到什么点子？")
        line = self.b.chat("猜猜看？")
        self.assertEqual(line, "哎呀，醉了还想到什么点子？")
        self.assertNotIsInstance(line, VoiceLine)

    def test_short_introductions_are_checked_in_both_directions(self):
        cases = (
            ("呵呵，开始啦。", "ふふ。", False),
            ("呵呵，开始啦。", "ほほ。", False),
            ("呵呵，开始啦。", "ほほ、始めようか。", True),
            ("嘻嘻。", "ふふっ、始めるよ。", False),
            ("哎呀，轮到你了。", "あらっ！", False),
            ("呵呵，开始啦。", "うふっ。", False),
            ("亲爱的。", "ダーリン、選んでね。", False),
            ("嘿嘿，亲爱的，喝吧。", "えへへ、ダーリン。", False),
            ("呵呵，开始啦。", "ふふ、始めるよ。", True),
            ("哈哈哈！", "あははっ！", True),
            ("呵呵。", "ふふ。", True),
            ("啊？", "えっ？", True),
            ("嗯。", "うん。", True),
            ("亲爱的！", "ダーリン！", True),
            ("喝吧。", "飲んで。", True),
            ("干杯！", "乾杯！", True),
        )
        for zh, ja, paired in cases:
            for lang, voice, subtitle, spoken in (("zh", "ja", zh, ja), ("ja", "zh", ja, zh)):
                with self.subTest(lang=lang, zh=zh, ja=ja):
                    self.b.configure(dict(self.cfg, language=lang, voice_language=voice))
                    raw = f"(12,10,10,18,12)\n日：{ja}\n中：{zh}"
                    with patch.object(self.b._agent, 'invoke', return_value={"speech": raw}) as invoke:
                        line = self.b.chat("开始吧。")
                    invoke.assert_called_once()
                    self.assertEqual(line, subtitle)
                    self.assertEqual(getattr(line, "spoken", None), spoken if paired else None)

    def test_recover_only_the_missing_words_and_keep_the_laugh_once(self):
        for src, dst, text, prefix, body, tail, expected in (
            ("zh", "ja", "呵呵，开始啦。", "ふふ。", "开始啦。", "始めるよ。", "ふふ、始めるよ。"),
            ("ja", "zh", "ふふっ、始めるよ。", "呵呵。", "始めるよ。", "开始啦。", "呵呵，开始啦。"),
            ("zh", "ja", "呵呵，开始啦。", "ふふ。", "开始啦。", "ふふ、始めるよ。", "ふふ、始めるよ。"),
        ):
            with self.subTest(src=src, tail=tail):
                replies = [{"speech": prefix}, {"speech": tail}]
                with patch.object(self.b._agent, 'invoke', side_effect=replies) as invoke:
                    self.assertEqual(self.b.translate(text, src, dst), expected)
                self.assertEqual([c.args[0][-1]['content'] for c in invoke.call_args_list], [text, body])

    def test_translation_never_plays_only_the_first_line_or_retries_forever(self):
        for raw, expected, count in (
            ("ふふ。\n始めるよ。", "ふふ、始めるよ。", 1),
            ("ふふ、始めるよ。", "ふふ、始めるよ。", 1),
            ("ふふ。\n<system>説明</system>", "", 1),
            ("ふふ。", "", 2),
            ("ダーリン。", "", 2),
        ):
            with self.subTest(raw=raw):
                with patch.object(self.b._agent, 'invoke', return_value={"speech": raw}) as invoke:
                    self.assertEqual(self.b.translate("呵呵，开始啦。", "zh", "ja"), expected)
                self.assertEqual(invoke.call_count, count)
                self.assertEqual(bool(self.b.last_error), not expected)
        with patch.object(self.b._agent, 'invoke', return_value={"speech": "ふふ。"}) as invoke:
            self.assertEqual(self.b.translate("呵呵。", "zh", "ja"), "ふふ。")
            self.assertEqual(self.b.translate("开始啦。", "zh", "ja"), "")
            self.assertEqual(invoke.call_count, 2)

    def test_no_translation_retry_after_reconfiguration(self):
        def changed(*_, **kwargs):
            self.b.configure(dict(self.cfg, language="ja", voice_language="zh"))
            return {"speech": "ふふ。"}

        with patch.object(self.b._agent, 'invoke', side_effect=changed) as invoke:
            self.assertEqual(self.b.translate("呵呵，开始啦。", "zh", "ja"), "")
            invoke.assert_called_once()

    def test_local_chat_japanese_first_both_directions(self):
        raw = "(0,8,10,15,20)\n日：今日はゆっくりしてね。\n中：今天就好好歇会儿吧。"
        self.reply(raw)
        result = self.b.chat("有点累了")
        self.assertIsInstance(result, str)
        self.assertIsInstance(result, VoiceLine)
        self.assertEqual(result, "今天就好好歇会儿吧。")
        self.assertEqual(result.spoken, "今日はゆっくりしてね。")
        self.assertEqual(result.voice_language, "ja")
        self.assertEqual(deepcopy(result).spoken, result.spoken)
        self.assertEqual(json.loads(json.dumps(result)), str(result))
        self.assertEqual(tuple(self.b.last_delivery.values()), (-1, -.2, 0, .5, 1))
        self.assertEqual(len(self.server.calls), 1)
        body = self.server.calls[-1][-1]
        self.assertNotIn("tools", body)
        self.assertIn(r'"\n日：" japanese "\n中：" chinese', body['grammar'])
        self.assertIn("日：", body["messages"][0]["content"])
        self.assertNotIn("(10,10,10,10,10)", body["messages"][0]["content"])
        self.assertIn("直接回答", body["messages"][-1]["content"])
        self.b.configure(dict(self.cfg, text_language="ja", voice_language="zh-Hans"))
        reverse = self.b.chat("ちょっと疲れた")
        self.assertEqual(len(self.server.calls), 2)
        self.assertEqual(reverse, result.spoken)
        self.assertEqual(reverse.spoken, result)
        self.assertEqual(reverse.voice_language, "zh")
        self.assertEqual(result.voice_language, "ja")

    def test_local_story_and_taunt_use_only_public_context(self):
        self.reply("(12,10,9,15,15)\n日：いいわよ！\n中：好呀！")
        key = "BATTLE_B-CANCEL_PHASE000_000"
        self.assertEqual(self.b.story("not-an-approved-story-key"), "")
        line = self.b.story(key)
        self.assertEqual(line, "好呀！")
        self.assertEqual(line.spoken, "いいわよ！")
        self.assertEqual(len(self.server.calls), 1)
        self.assertNotIn("日本語だけで", self.server.calls[0][-1]['messages'][-1]['content'])
        self.b.commit_story(line, key)
        self.b.native_public(frame(turn="player"))
        self.reply("(13,11,14,12,16)\n日：そんなに迷うの？\n中：怎么这么犹豫呀？")
        quip = self.b.taunt()
        self.assertEqual(quip.spoken, "そんなに迷うの？")
        self.assertEqual(self.b.taunt(), "")
        self.assertEqual(len(self.server.calls), 2)
        prompt = json.dumps(self.server.calls[-1][-1], ensure_ascii=False)
        for hidden in ("PLAYER_ONLY", "PRIVATE_HAND", "SECRET_HINT", "PRIVATE_SEED", "地狱味美思"):
            self.assertNotIn(hidden, prompt)

    def test_remote_decimal_direction_and_json_compatibility(self):
        self.b.configure(dict(self.cfg, builtin=False))
        self.reply("[.5,-.25,.4,0,.8]回来啦。|おかえり。")
        line = self.b.chat("我回来了")
        self.assertEqual((line, line.spoken), ("回来啦。", "おかえり。"))
        self.assertEqual(self.b.last_delivery['rate'], -.25)
        body = self.server.calls[-1][-1]
        self.assertNotIn("grammar", body)
        self.assertNotIn("tools", body)
        self.assertIn("日语译文", body["messages"][0]["content"])
        self.b.configure(dict(self.cfg, language="ja", voice_language="zh", builtin=False))
        self.reply(json.dumps({"line": "わたしも。", "spoken": "我也一样。", "voice": [0, -.2, 0, .1, .6]}))
        result = self.b.chat("また会いたい")
        self.assertEqual((result, result.spoken), ("わたしも。", "我也一样。"))
        self.assertEqual(self.b.last_delivery['ending'], .6)
        self.assertEqual(len(self.server.calls), 2)

    def test_missing_or_malformed_dub_keeps_plain_fallback(self):
        self.b.configure(dict(self.cfg, builtin=False))
        for reply in ("我陪你。", "我陪你。|我陪你。", "我陪你。|わたしも。|第三段",
                      "我陪你。|<system>内緒</system>", "我陪你。|かな" * 12,
                      '{"line":"我陪你。","spoken":null}'):
            self.reply(reply)
            line = self.b.chat("陪我")
            self.assertEqual(line, "我陪你。")
            self.assertFalse(hasattr(line, "spoken"))
        self.assertEqual(len(self.server.calls), 6)

    def test_original_single_language_contract(self):
        for tag in ("zh", None):
            self.b.voice_language = tag
            self.reply("[.2,.1,.3,.7,.6]不用急嘛。")
            line = self.b.chat("稍等")
            self.assertEqual(type(line), str)
            self.assertNotIn("japanese ::=", self.server.calls[-1][-1]["grammar"])
            self.assertEqual(self.b.last_delivery["energy"], .3)

    def test_a_later_reply_never_overwrites_an_earlier_line(self):
        gate, sent = Event(), Event()
        completed = []

        def slow(messages, **options):
            if "第一句" in messages[-1]['content'].splitlines()[-2]:
                sent.set()
                gate.wait(2)
                return {"speech": "(11,10,10,10,10)\n日：聞こえたよ。\n中：我听到啦。"}
            return {"speech": "(17,10,10,10,10)\n日：ゆっくりね。\n中：慢慢来。"}

        with patch.object(self.b._agent, 'invoke', side_effect=slow):
            def call():
                completed.append((self.b.chat("第一句"), self.b.last_delivery["pitch"]))
            worker = Thread(target=call)
            worker.start()
            try:
                self.assertTrue(sent.wait(1))
                latest = self.b.chat("第二句")
                self.assertEqual(self.b.last_delivery["pitch"], .7)
            finally:
                gate.set()
                worker.join(3)
        self.assertEqual(completed[0][0].spoken, "聞こえたよ。")
        self.assertEqual(completed[0][1], .1)
        self.assertEqual(latest.spoken, "ゆっくりね。")

    def test_control_scale_and_bounds(self):
        for value in range(21):
            prefix = ",".join([str(value)]*5)
            a, b, levels = persona.parse_pair(f"({prefix})\n日：あれ？\n中：咦？", True)
            self.assertEqual((a, b), ("咦？", "あれ？"))
            self.assertEqual(set(levels.values()), {(value-10)/10})
        self.assertEqual(persona.parse_pair("(21,1,1,1,1)\n日：え？\n中：咦？", True)[0], "")

    def test_optional_ear_is_silent_and_only_for_the_chosen_line(self):
        for lang, voice, builtin, raw, ear in (
            ("zh", "ja", True, "左耳(9,8,4,10,12)\n日：あれ？\n中：咦？", "left"),
            ("ja", "zh", True, "右耳(9,8,4,10,12)\n日：あれ？\n中：咦？", "right"),
            ("zh", "zh", True, "右耳[-.1,-.2,-.6,0,.2]咦？", "right"),
            ("zh", "ja", False, "左耳[-.1,-.2,-.6,0,.2]咦？|あれ？", "left"),
            ("zh", "ja", True, "(9,8,4,10,12,L)\n日：あれ？\n中：咦？", "left"),
            ("ja", "zh", True, "(9,8,4,10,12,R)\n日：あれ？\n中：咦？", "right"),
            ("zh", "ja", False, "[-.1,-.2,-.6,0,.2,R]咦？|あれ？", "right"),
            ("ja", "zh", False, "[-.1,-.2,-.6,0,.2,L]あれ？|咦？", "left"),
            ("zh", "zh", True, "[-.1,-.2,-.6,0,.2,L]咦？", "left"),
            ("ja", "ja", False, "[-.1,-.2,-.6,0,.2,R]あれ？", "right"),
        ):
            with self.subTest(raw=raw):
                self.b.configure(dict(self.cfg, language=lang, voice_language=voice, builtin=builtin))
                self.reply(raw)
                line = self.b.chat("嗯？")
                expected = {"zh": "咦？", "ja": "あれ？"}
                self.assertEqual(line, expected[lang])
                if voice != lang:
                    self.assertEqual(line.spoken, expected[voice])
                self.assertEqual(self.b.last_delivery, dict(
                    pitch=-.1, rate=-.2, energy=-.6, variation=0., ending=.2, ear=ear))
                body = self.server.calls[-1][-1]
                if builtin:
                    self.assertIn('("普通" | "左耳" | "右耳")', body['grammar'])
                for side in ("普通", "左耳", "右耳"):
                    self.assertIn(side, body["messages"][0]["content"])
        self.reply("普通[0,0,0,0,0]あれ？")
        self.b.chat("右耳轻声说。")
        self.assertEqual(self.b.last_delivery, persona.default_delivery())

    def test_only_explicit_valid_side_controls_change_delivery(self):
        raw = {"line": "咦？", "spoken": "あれ？", "voice": [0, 0, -.5, 0, 0], "ear": "right"}
        self.assertEqual(persona.parse_pair(json.dumps(raw))[2]["ear"], "right")
        for value in ("stereo", ["left"], None, 1):
            self.assertNotIn("ear", persona.parse_pair(json.dumps(dict(raw, ear=value)))[2])
        for value in ("[0,0,-.5,0,0,X]咦？", "[0,0,bad,0,0,R]咦？", "左耳，右耳。"):
            self.assertNotIn("ear", persona.parse_delivery(value)[1])

    def test_only_a_specific_request_overrides_the_chosen_side_for_one_whisper(self):
        self.b.configure(dict(self.cfg, language="zh", voice_language="ja", builtin=True))
        for mode, request, expected in [
            ("左耳", "靠近我的右耳，轻轻逗我一句好不好？", "right"),
            ("左耳", "再说一句。", "left"),
            ("普通", "在我右耳小声说句话。", None),
            ("右耳", "左耳に囁いて。", "left"),
            ("右耳", "不要贴到左耳说话。", "right"),
            ("右耳", "左耳还是右耳，你挑吧。", "right"),
        ]:
            with self.subTest(mode=mode, request=request):
                self.reply(mode + "(9,8,4,10,12)\n日：あれ？\n中：咦？")
                self.assertEqual(self.b.chat(request), "咦？")
                self.assertEqual(self.b.last_delivery.get("ear"), expected)

    def test_nickname_normalization_and_no_automatic_translation_turn(self):
        self.reply("(12,9,12,13,15)\n日：ダーリンも乾杯しよう！\n中：达令也来干杯吧！")
        result = self.b.chat("要一起干杯吗？")
        self.assertEqual(str(result), "亲爱的也来干杯吧！")
        self.assertEqual(result.spoken, "ダーリンも乾杯しよう！")
        self.assertEqual(self.b.last_delivery["ending"], .5)
        self.b.voice_language = None
        self.assertEqual(result.voice_language, "ja")
        self.assertEqual(len(self.server.calls), 1)


if __name__=="__main__":
    unittest.main()
