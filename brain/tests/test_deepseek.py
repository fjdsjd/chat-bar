"""Exercise the actual LangGraph transport without opening a network connection."""
import json
import unittest
from unittest.mock import patch

import httpx

from brain import Brain, VoiceLine, persona
from brain.agent import Agent, Config
from brain.tests.test_native import frame


SETTINGS = dict(base_url="https://api.deepseek.com/v1", model="deepseek-flash",
                api_key="test-credential", language="zh", voice_language="ja")


def response(text="", finish="stop", calls=None):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": finish, "message": {
            "reasoning_content": "private chain", "content": text, "tool_calls": calls}}],
        "usage": {"completion_tokens": 100, "completion_tokens_details": {"reasoning_tokens": 100}},
    })


def line(**fields):
    record = dict(line="慢一点嘛。", spoken="ゆっくりね。", ear="left", voice=[.1, -.2, -.7, .4, -.3])
    record.update(fields)
    return response(json.dumps(record, ensure_ascii=False))


class DeepSeek(unittest.TestCase):
    def setUp(self):
        post = patch.object(httpx.Client, "post")
        self.post = post.start()
        self.addCleanup(post.stop)
        self.brain = Brain(SETTINGS)

    def test_json_response_paired_and_bookkeeping_is_private(self):
        self.post.return_value = line()
        value = self.brain.chat("只有测试用的秘密。")
        self.assertEqual((str(value), value.spoken), ("慢一点嘛。", "ゆっくりね。"))
        self.assertEqual(self.brain.last_delivery, dict(
            pitch=.1, rate=-.2, energy=-.7, variation=.4, ending=-.3, ear="left"))
        self.post.assert_called_once()
        body = self.post.call_args.kwargs["json"]
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["max_tokens"], 256)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertNotIn("tools", body)
        self.assertNotIn("grammar", body)
        self.assertEqual(self.brain.last_stats, {"source": "model", "api": [
            {"finish": "stop", "completion": 100, "reasoning": 100,
             "thinking": "disabled", "budget": 256}]})

    def test_retry_is_bounded_and_never_airs_truncated_text(self):
        self.post.side_effect = [response("只有半句话", "length"), line()]
        value = self.brain.chat("说句话呀。")
        self.assertEqual(value, "慢一点嘛。")
        self.assertEqual([s["finish"] for s in self.brain.last_stats["api"]], ["length", "stop"])
        self.assertNotIn("只有半句话", str(self.post.call_args.kwargs["json"]["messages"]))
        self.post.side_effect = [response("", "length"), response("", "length")]
        self.assertIsInstance(self.brain.chat("你想说什么？"), VoiceLine)
        self.assertEqual(self.brain.last_source, "backup_chat")
        self.assertEqual(len(self.brain.last_stats["api"]), 2)
        self.assertNotIn("ear", self.brain.last_delivery)

    def test_credential_failure_skips_retry_and_empty_taunt_skips_stock_line(self):
        self.post.return_value = httpx.Response(401, text="test-credential")
        reply = self.brain.chat("说句话。")
        self.assertIsInstance(reply, VoiceLine)
        self.assertTrue(reply.spoken)
        self.assertNotIn("test-credential", self.brain.last_error)
        self.post.assert_called_once()
        self.brain.native_public(frame(turn="player"))
        self.assertFalse(self.brain.taunt())
        self.assertEqual(self.brain.last_source, "rejected")
        self.assertEqual(self.post.call_count, 2)

    @patch.object(persona, "story_slot", return_value=("さあ。", "开始"))
    def test_story_retries_incomplete_or_unreadable_pairs_once(self, _):
        for bad in [line(spoken=""), line(line="呵呵。那就换一组酒吧。"), line(line="行呀。\n慢点。"),
                    line(line="行呀|等会。"), line(spoken="（小声）近くに来て。"),
                    line(spoken="右耳：聞こえる？"), line(line="日：你好。"), response("not a JSON object")]:
            self.post.side_effect = [bad, line(line="中：慢一点嘛。", spoken="日：ゆっくりね。")]
            reply = self.brain.story("BATTLE_TEST")
            self.assertEqual((str(reply), reply.spoken), ("慢一点嘛。", "ゆっくりね。"))
            self.assertEqual(len(self.brain.last_stats["api"]), 2)
        self.post.side_effect = [line(spoken="ふふ。"), line(spoken="")]
        self.assertFalse(self.brain.story("BATTLE_TEST"))
        self.assertEqual(self.brain.last_source, "original")
        self.assertTrue(self.brain.last_error)

    @patch.object(persona, "story_slot", return_value=("さあ。", "开始"))
    def test_same_language_does_not_silently_cut_at_first_pause(self, _):
        self.brain.voice_language = "zh"
        self.post.side_effect = [line(line="呵呵。那就换一组酒吧。"), line(line="好呀。")]
        self.assertEqual(self.brain.story("BATTLE_TEST"), "好呀。")
        self.assertEqual(self.post.call_count, 2)

    def test_invalid_voice_keeps_complete_pair_without_fabricating_an_ear(self):
        self.post.return_value = line(voice=[1, True, -1, 0, 2])
        value = self.brain.chat("今天怎么样？")
        self.assertIsInstance(value, VoiceLine)
        self.assertEqual(self.brain.last_delivery, persona.default_delivery())
        self.post.assert_called_once()

    def test_greeting_is_kept_or_removed_in_both_languages(self):
        self.brain.commit_story(VoiceLine("亲爱的，来吧。", "ダーリン、おいで。", "ja"))
        self.post.return_value = line(line="亲爱的，慢一点嘛。", spoken="ダーリン、ゆっくりね。")
        reply = self.brain.chat("等等。")
        self.assertEqual((str(reply), reply.spoken), ("慢一点嘛。", "ゆっくりね。"))

    def test_tool_call_and_translation_are_not_json_speech(self):
        calls = [{"function": {"name": "play", "arguments": '{"action":"ping"}'}}]
        self.post.return_value = response(None, "tool_calls", calls)
        self.assertTrue(self.brain.check())
        body = self.post.call_args.kwargs["json"]
        self.assertEqual((body["max_tokens"], body["tool_choice"]), (160, "required"))
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertNotIn("response_format", body)
        self.post.return_value = response(None, "length", calls)
        self.assertFalse(self.brain.check())
        self.post.return_value = response("またね。")
        self.assertEqual(self.brain.translate("回见。", "zh", "ja"), "またね。")
        body = self.post.call_args.kwargs["json"]
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertNotIn("tools", body)
        self.assertNotIn("response_format", body)
        self.assertEqual(self.brain.last_source, "model")

    def test_only_supported_official_endpoint_gets_extensions(self):
        self.post.return_value = response("回见。", "arbitrary provider text")
        for overrides in (dict(base_url="https://api.deepseek.com.example/v1"),
                          dict(base_url="https://example.org/path"), dict(model="other-model")):
            agent = Agent(Config.parse({**SETTINGS, **overrides}))
            out = agent.invoke([dict(role="user", content="hi")], max_tokens=87, json_voice=True)
            body = self.post.call_args.kwargs["json"]
            self.assertEqual(out["api"]["finish"], "other")
            self.assertNotIn("response_format", body)
            self.assertNotIn("thinking", body)
            self.assertEqual(body["max_tokens"], 87)

    def test_stale_reply_never_retries_after_service_switch(self):
        def switch(*args, **kwargs):
            self.brain.configure({})
            return response("", "length")
        self.post.side_effect = switch
        self.assertFalse(self.brain.chat("你好。"))
        self.post.assert_called_once()
