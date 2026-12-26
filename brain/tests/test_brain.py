"""python -m unittest discover -s brain/tests -v"""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import random
from threading import Event, Thread
import unittest
from unittest.mock import patch

from brain import Brain
from brain.agent import Config, decision_prompt, fallback_move, validate_move
from brain.battle import CARDS, DRINKS, Duel
from brain.levels import HAND_LIMIT, Progress, XP_TO_LEVEL
from brain.persona import STORY, _table, parse_delivery, default_delivery, lookup, repeated, story_slot, vary_address


class SourceTests(unittest.TestCase):
    def test_japanese_first_person(self):
        from brain.persona import line
        for word in ("俺", "僕", "オレ", "ボク", "おれ", "ぼく"):
            self.assertEqual(line("ね、" + word + "は当てるよ。", "ja", 88), "ね、わたしは当てるよ。")
        self.assertEqual(line("下僕の話？　オレンジ？", "ja", 88), "下僕の話？　オレンジ？")

    def test_repeated_casual_opening(self):
        first = "哎呀亲爱的，来挑战三杯酒呀～"
        reply = "哎呀亲爱的，第三杯我可没喝过呢，要试试看吗？"
        self.assertEqual(vary_address(reply, [first]), "第三杯我可没喝过呢，要试试看吗？")
        self.assertEqual(vary_address(reply, []), reply)
        self.assertEqual(vary_address("ねぇ、ダーリン、もう一杯どう？", ["ふふ、ダーリン、決めた？"]),
                         "もう一杯どう？")
        self.assertEqual(vary_address("哎呀，选错啦！", ["哎呀，真聪明。"]), "选错啦！")

    def test_do_not_clip_standalone_call_or_possessive(self):
        for line in ("哎呀亲爱的……", "亲爱的，嗯？", "ダーリンのお酒だよ。", "ねぇ、ダーリン！"):
            self.assertEqual(vary_address(line, ["亲爱的，你怎么想？", "ねぇ、ダーリン、乾杯！"]), line)

    def test_japanese_only(self):
        # Canonical Japanese hashes from this installation's LocalizeTextData.
        keys = {
            "EVE_000_030": "41a04afdb72dd45b76a3661a784738bde55b896d44380e03e2d1f32775469f23",
            "BAR_TALK_PHASE000_180_010": "f0ff435574505542fe75263c22ca5066a48545002015c4a031bc4ab65e6294a5",
            "BAR_TALK_PHASE010_050_010": "60216b6c3705db9c41c28618ec12dc494f3812596e27c2ef4a116b17224cd741",
            "BAR_TALK_PHASE020_010_010": "e4d62911ca55556ef64cbde59beda649c04de6b76fcd939e9b8b4e080f7b218a",
            "BAR_TALK_PHASE030_120_010": "d02a4e3001f6c5b051aed6ad1cdd92718e13aa40e81f2b3fcfc77b3dddca6c4b",
            "BATTLE_CHEERS_PHASE040_050": "7466e7fff690970f43a2035f8b40856b12daa70e2c9b9ef329254b54b4cdb447",
        }
        for key, expected in keys.items():
            self.assertEqual(hashlib.sha256(lookup(key).encode()).hexdigest(), expected)
        self.assertFalse(story_slot("EVE_000_030"))
        self.assertFalse(story_slot("UNKNOWN"))
        for key in _table("policy.json"):
            self.assertEqual(story_slot(key)[0], lookup(key))
        b = Brain()
        b.context("这不是日文原文。")
        b.context("テストです。")
        self.assertFalse(b._ordinary)
        b.context_key("EVE_000_030")
        self.assertEqual(b._ordinary[-1][1], lookup("EVE_000_030"))

    @unittest.skipUnless((STORY / ".extract/gameplay.jsonl").exists(), "private extracted tables not included")
    def test_current_steam_tables(self):
        rows = (STORY / ".extract/gameplay.jsonl").read_text(encoding="utf-8-sig").splitlines()
        objects = {x["Name"]: x for x in map(json.loads, rows)}
        levels = objects["DT_PlayerLevelStatus"]["Rows"]
        self.assertEqual(len(levels), 20)
        for i in range(1, 21):
            level = levels[str(i)]
            self.assertEqual(XP_TO_LEVEL[i-1], level["XPToThisLevel"])
            d = Duel(progress=Progress(i))
            self.assertEqual(HAND_LIMIT[i-1], level["HandLimit"])
            self.assertEqual(d.seats["ai"].limit, level["AlcoholMax"])
            self.assertEqual(d.seats["player"].limit, level["AlcoholMax"])
        for i, card in enumerate(CARDS.values(), 1):
            values = objects[f"DA_SkillItemV2_{i:04d}"]["Properties"]["RankRequiredAlcohol"]
            self.assertEqual(len(values), 4)
            self.assertEqual(card.threshold, values[0])
        for n, drink in DRINKS.items():
            bottle = objects[f"DA_Drink_{n:04d}"]["Properties"]
            self.assertEqual(drink.strength, bottle["Alcohol"])
            if drink.bonus:
                i = list(CARDS).index(drink.bonus) + 1
                self.assertIn(f"DA_SkillItemV2_{i:04d}", bottle["AdditionalSpecialSkill"]["ObjectName"])

    def test_continuous_delivery(self):
        text, values = parse_delivery("［0.122，-.3,0.25，+1,−0.76］だぁれ？")
        self.assertEqual(text, "だぁれ？")
        self.assertEqual(list(values.values()), [0.122, -0.3, 0.25, 1, -0.76])
        text, values = parse_delivery("[声の高さ: 0.3, 速さ: 0.1, 強さ: 0.2, 抑揚: 0.4, 語尾: 0.6]  \nねえ。")
        self.assertEqual(text, "ねえ。")
        self.assertEqual(list(values.values()), [0.3, 0.1, 0.2, 0.4, 0.6])
        text, values = parse_delivery("[0.1,abc,333,-333,0.9] 说吧。")
        self.assertEqual(text, "说吧。")
        self.assertEqual(list(values.values()), [0.1, 0.0, 1, -1, 0.9])
        for raw in ("嗯？", "[无效]嗯？", "[1,2]嗯？"):
            self.assertEqual(parse_delivery(raw), ("嗯？", default_delivery()))
        raw = "你想不到吧～1,1,1,1,1"
        self.assertEqual(parse_delivery(raw)[0], "你想不到吧～")
        raw = '{"line":"こんばんは！","voice":[0.1,-0.3,0.8,0.11,0.21]}'
        self.assertEqual(parse_delivery(raw)[0], "こんばんは！")
        self.assertEqual(parse_delivery(raw)[1]["variation"], 0.11)


class DuelTests(unittest.TestCase):
    def test_player_check_hidden_from_ai_and_public(self):
        d = Duel(1)
        d.act("player", "accept")
        d.act("player", "check:1")
        self.assertTrue(d.observe("player")["cups"][0]["known"])
        for viewer in ["ai", None]:
            other = d.observe(viewer)
            self.assertTrue(all(c["label"] == "?" for c in other["cups"]))
            self.assertNotIn("hand", other["player"])
            self.assertNotIn("1", other["log"][-1])
        # Changing the unobserved permutation cannot change the AI prompt.
        d.act("player", "drink:3")
        before = decision_prompt(d.observe("ai"), [])
        d.cups[1], d.cups[2] = d.cups[2], d.cups[1]
        self.assertEqual(before, decision_prompt(d.observe("ai"), []))
        d.act("ai", "check:2")
        self.assertTrue(d.observe("ai")["cups"][1]["known"])
        self.assertFalse(d.observe("player")["cups"][1]["known"])
        self.assertFalse(any(c["known"] for c in d.observe(None)["cups"]))
        d.act("ai", "drink:2")
        for viewer in ["ai", "player"]:
            self.assertFalse(any(c["known"] for c in d.observe(viewer)["cups"]))

    def test_illegal_and_projection_mutation(self):
        d = Duel(1)
        before = d.observe("player")
        for who, action in (("ai", "accept"), ("player", "drink:3"), ("player", "check:4")):
            with self.assertRaises(ValueError):
                d.act(who, action)
            self.assertEqual(d.observe("player"), before)
        before["player"]["hand"].clear()
        before["log"].append("edited")
        before["bottles"].clear()
        self.assertEqual(d.observe("player"), Duel(1).observe("player"))
        d.act("player", "reroll")
        with self.assertRaises(ValueError):
            d.act("player", "reroll")

    def test_upgrade_and_persistence(self):
        b = Brain(progress={"level": 1, "xp": 29})
        for level in range(1, 5):
            view = b.start(seed=level)
            self.assertEqual(view["card_level"], level)
            self.assertEqual(view["player"]["hand"][0]["level"], level)
            self.assertEqual(b._duel.observe("ai")["ai"]["hand"][0]["level"], level)
            b.act("accept")
            b._duel.seats["player"].drunk = 50
            b._duel.cups[1].drink = DRINKS[10]
            b.act("drink:1")
            b._duel.act("ai", "drink:2")
            finished = b.view()
            self.assertEqual(finished["level_gain"], 1)
            self.assertEqual(finished["xp_gain"], 1)
            self.assertEqual(b.progress(), {"level": level + 1, "xp": 0})
            self.assertEqual(finished["next_card_level"], min(4, level + 1))
            reloaded = Brain(progress=b.progress())
            self.assertEqual(reloaded.progress(), b.progress())
            b = Brain(progress={"level": level + 1, "xp": finished["next_xp"] - 1})
        self.assertEqual(Progress.read({"level": 19, "xp": 125}).serialize(), {"level": 20, "xp": 0})
        self.assertEqual(Progress.read({"level": 20, "xp": 5}).next_xp, 0)
        self.assertEqual(Progress.read({"level": -3, "xp": 99}).level, 1)

    def test_effects_at_every_rank(self):
        for rank in range(1, 5):
            for card in CARDS:
                with self.subTest(rank=rank, card=card):
                    d = Duel(7, Progress(rank))
                    d.act("player", "accept")
                    p = d.seats["player"]
                    p.drunk = p.limit-1
                    p.hand = [card, "check"]
                    d._chance = lambda percent: percent > 0
                    choices = d.observe("player")["actions"]
                    selected = next(a for a in choices if a["id"].split(":")[0] == card)
                    self.assertEqual(selected["level"], rank)
                    d.act("player", selected["id"])
                    if card == "check":
                        self.assertEqual(len(p.seen), 1 + int(rank > 1))
                    elif card == "cool":
                        self.assertEqual(p.limit, 14 + rank - [3, 2, 1, 1][rank-1])
                        self.assertEqual(p.drunk, 13 + rank - (10 if rank == 4 else 8))
                    elif card == "bless":
                        self.assertEqual(d.cups[1].multiplier, rank+1)
                    elif card == "bell":
                        self.assertEqual(d.seats["ai"].drinks_left, 2)
                    elif card == "double":
                        self.assertEqual(p.drinks_left, 2)
                        self.assertEqual(p.halve, rank > 1)
                    elif card == "flip":
                        self.assertTrue(d.cups[1].changed)
                        self.assertEqual(d.cups[1].drink.strength, -3)
                    elif card == "smash":
                        self.assertEqual(p.extra, [0, 1, 1, 2][rank-1])
                        self.assertEqual(d.turn, "ai")
                    elif card == "reset":
                        self.assertEqual(len(p.hand), 1 + int(rank > 1))
                    elif card == "kiss":
                        d.cups[1].drink = DRINKS[10]
                        d.act("player", "drink:1")
                        self.assertEqual(d.seats["ai"].drunk, 2)
                        d.act("ai", "drink:2")
                        self.assertEqual(p.hand, ["check"] * (rank - 1))
                    else:
                        p.drunk = 1
                        d.act("player", "drink:1")
                        d.act("ai", "drink:2")
                        self.assertEqual(d.observe("player")["player"]["shield"], rank)

    def test_matches_terminate(self):
        rng = random.Random(101)
        used = set()
        winners = set()
        for seed in range(200):
            d = Duel(seed, Progress(seed % 20 + 1))
            for _ in range(400):
                view = d.observe(d.turn if d.turn in d.seats else None)
                if d.winner:
                    self.assertFalse(view["actions"])
                    winners.add(d.winner)
                    break
                self.assertTrue(view["actions"])
                self.assertTrue(all(len(s.hand) <= d.hand_limit for s in d.seats.values()))
                move = (fallback_move(view, rng) if d.turn == "ai"
                        else rng.choice(view["actions"])["id"])
                used.add(move.split(":")[0])
                d.act(d.turn, move)
            else:
                self.fail(f"stalled duel, seed {seed}")
        self.assertTrue({"player", "ai"} <= winners)
        self.assertTrue(set(CARDS) <= used)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), body))
        status, message = self.server.next(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": message}]}).encode())


def tool(action):
    return 200, {"tool_calls": [{"type": "function", "function": {
        "name": "play", "arguments": json.dumps({"action": action})}}]}


class AgentTests(unittest.TestCase):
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
                        model="test-local", api_key="TEST-secret-ABC", language="zh", timeout=3)
        self.b = Brain(self.cfg)

    def test_bilingual_delivery(self):
        self.server.next = lambda body: (200, {"content": "[0.7,-0.4,0.5,0.1,-0.1]你今天怎么啦？"})
        self.assertEqual(self.b.chat("你好"), "你今天怎么啦？")
        self.assertEqual(len(self.server.calls), 1)
        self.assertEqual(list(self.b.last_delivery.values()), [0.7,-0.4,0.5,0.1,-0.1])
        other_thread = []
        self.server.next = lambda body: (200, {"content": "[-0.2,0.3,0.4,0.6,0.2]嘘……"})
        def call():
            other_thread.append((self.b.chat("说悄悄话"), self.b.last_delivery))
        worker = Thread(target=call)
        worker.start()
        worker.join(4)
        self.assertEqual(other_thread[0][0], "嘘……")
        self.assertEqual(other_thread[0][1]["pitch"], -0.2)
        self.assertEqual(self.b.last_delivery["pitch"], 0.7)
        self.b.configure(dict(self.cfg, language="ja"))
        self.server.next = lambda body: (200, {"content": "[0.42,0.35,-.3,.123,0.3]\nいらっしゃい。"})
        self.assertEqual(self.b.chat("こんにちは"), "いらっしゃい。")
        self.assertEqual(self.b.last_delivery["variation"], 0.123)
        self.server.next = lambda body: (200, {"content": "おかえり。"})
        self.assertEqual(self.b.chat("ただいま"), "おかえり。")
        self.assertEqual(self.b.last_delivery, default_delivery())

    def test_tools_and_talk(self):
        self.server.next = lambda body: tool("ping")
        self.assertTrue(self.b.check(), self.b.last_error)
        path, auth, body = self.server.calls[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer TEST-secret-ABC")
        self.assertNotIn("TEST-secret", json.dumps(body))
        self.assertNotIn("TEST-secret", repr(Config.parse(self.cfg)))
        self.b.start(seed=2)
        self.b.act("accept")
        self.b.act("drink:3")
        self.server.next = lambda body: (200, {"content": "你盯的是冰，还是我呀？"})
        self.assertEqual(self.b.chat("别碰左边的杯子！"), "你盯的是冰，还是我呀？")
        self.server.next = lambda body: tool("check:1")
        view = self.b.ai_step(speak=False)
        self.assertIn("别碰左边", json.dumps(self.server.calls[-1][-1], ensure_ascii=False))
        self.assertFalse(view["cups"][0]["known"])
        private = self.b._duel.observe("ai")["cups"][0]
        self.assertTrue(private["known"])
        self.server.next = lambda body: (200, {"content": "偏不告诉你。"})
        self.b.chat("说出你的查验结果")
        speech_prompt = json.dumps(self.server.calls[-1][-1], ensure_ascii=False)
        self.assertNotIn(private["label"], speech_prompt)
        self.server.next = lambda body: tool("drink:1")
        view = self.b.ai_step(speak=False)
        self.assertFalse(view["quip"])  # next round also starts with an AI action
        self.assertIn(f"1={private['label']}", json.dumps(self.server.calls[-1][-1], ensure_ascii=False))
        self.b.end()
        self.assertFalse(self.b.view())
        self.server.next = lambda body: (200, {"content": "こんばんは。"})
        self.b.configure(dict(self.cfg, language="ja", api_key=""))
        self.assertEqual(self.b.chat("今晩は"), "こんばんは。")
        self.assertIsNone(self.server.calls[-1][1])
        self.assertNotIn("别碰左边", json.dumps(self.server.calls[-1][-1], ensure_ascii=False))

    def test_quip_expiry_and_repetition(self):
        self.b.start(seed=2)
        old = "亲爱的，你藏的那杯，我早就偷喝了呢～"
        self.assertEqual(vary_address("亲爱的，你怎么啦？", [old]), "你怎么啦？")
        self.assertEqual(vary_address("亲爱的你输了。", [old]), "你输了。")
        self.assertEqual(vary_address("亲爱的？", [old]), "亲爱的？")
        self.assertEqual(vary_address("ダーリン、遊ぼう？", ["ダーリン！"]), "遊ぼう？")
        self.assertTrue(repeated("你藏的那杯我早就喝了哟", [old]))
        self.server.next = lambda body: (200, {"content": old})
        self.assertEqual(self.b.taunt(), old)
        self.assertEqual(self.b.taunt(), "")
        self.assertEqual(len(self.server.calls), 1)
        self.server.next = lambda body: (200, {"content": "我会留心。"})
        self.b.chat("第三杯留给你。")
        self.b.act("accept")
        self.b.act("drink:1")
        self.server.next = lambda body: tool("drink:2")
        view = self.b.ai_step(speak=False)
        self.assertEqual(view["round"], 2)
        self.assertFalse(view["quip"])
        self.assertIn("第三杯", self.server.calls[-1][-1]["messages"][-1]["content"])
        self.server.next = lambda body: tool("accept")
        self.b.ai_step(speak=False)
        self.assertNotIn("第三杯", self.server.calls[-1][-1]["messages"][-1]["content"])
        self.server.next = lambda body: tool("drink:2")
        self.assertTrue(self.b.ai_step(speak=False)["quip"])
        self.server.next = lambda body: (200, {"content": "你藏的那杯我早就喝了哟"})
        self.assertEqual(self.b.taunt(), "")
        prompt = self.server.calls[-1][-1]["messages"][-1]["content"]
        self.assertNotIn("第三杯", prompt)
        self.assertNotIn("你藏的那杯", prompt)
        self.assertIn("我喝下", prompt)

    def test_builtin_format_is_local_only(self):
        cfg = dict(self.cfg, model="Qwen3-4B-Instruct-2507", builtin=True)
        external = Config.parse(dict(cfg, base_url="https://example.org/v1"))
        self.assertFalse(external.builtin)
        self.server.next = lambda body: (200, {"content": '{"line":"是你呀。","voice":[0.1,0,0,0.3,0]}'})
        self.b.configure(cfg)
        self.assertEqual(self.b.chat("你好"), "是你呀。")
        self.assertEqual(self.b.last_delivery["variation"], 0.3)
        self.assertIn("root ::=", self.server.calls[-1][-1]["grammar"])
        self.b.configure(dict(cfg, builtin=False))
        self.b.chat("你好")
        self.assertNotIn("grammar", self.server.calls[-1][-1])

    def test_error_redaction_and_story_policy(self):
        self.server.next = lambda body: (401, {"content": "TEST-secret-ABC"})
        self.assertFalse(self.b.check())
        self.assertNotIn("TEST-secret", self.b.last_error)
        self.assertEqual(self.b.story("EVE_000_030"), "")
        self.assertEqual(self.b.story("UNKNOWN"), "")
        self.assertEqual(len(self.server.calls), 1)
        key = "BATTLE_B-CANCEL_PHASE000_000"
        self.assertEqual(self.b.story(key), "")
        self.server.next = lambda body: (200, {"content": "嘻，换一组？"})
        spoken = self.b.story(key)
        self.assertEqual(spoken, "嘻，换一组？")
        self.assertFalse(self.b._ordinary)
        self.b.commit_story(spoken)
        self.assertEqual(list(self.b._ordinary), [("ファム", spoken)])
        self.assertIn(lookup(key), self.server.calls[-1][-1]["messages"][-1]["content"])
        self.server.next = lambda body: (200, {"content": "<think>internal material"})
        self.assertEqual(self.b.story(key), "")
        self.server.next = lambda body: (200, {"content": "短" * 100})
        self.assertEqual(self.b.story(key), "")

    def test_unaired_or_unrelated_scene_never_enters_story_prompt(self):
        start = "BAR_TALK_PHASE000_180_000"
        follow = "BAR_TALK_PHASE000_180_010"
        self.server.next = lambda body: (200, {"content": "只有翌日才会宿醉呀。"})
        line = self.b.story(start)
        self.b.story(follow)
        self.assertNotIn(line, self.server.calls[-1][-1]["messages"][-1]["content"])
        self.b.commit_story(line, start)
        self.b.story(follow)
        self.assertIn(line, self.server.calls[-1][-1]["messages"][-1]["content"])
        self.b.story("BATTLE_CHEERS_PHASE040_020")
        self.assertNotIn(line, self.server.calls[-1][-1]["messages"][-1]["content"])

    def test_invalid_moves_and_stale_response(self):
        for args in ("[]", "{}", '{"action":"pick"}', '{"action":"drink:3","extra":1}'):
            self.assertIn("error", validate_move({"choices": ["drink:3"], "tool_name": "play", "tool_args": args}))
        self.b.start(seed=15)
        self.b.act("accept")
        self.b.act("drink:3")
        started, release = Event(), Event()

        def slow_call(*args, **kwargs):
            started.set()
            release.wait(3)
            return {"selected": "drink:1"}

        with patch.object(self.b._agent, "invoke", side_effect=slow_call):
            worker = Thread(target=self.b.ai_step)
            worker.start()
            self.assertTrue(started.wait(2))
            fresh = self.b.start(seed=15)
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(fresh, self.b.view())

    def test_mid_decision_bluff_can_change_current_action(self):
        self.b.start(seed=15)
        self.b.act("accept")
        self.b.act("drink:3")
        started, release = Event(), Event()
        decisions = []

        def interrupted(messages, choices=None, **kw):
            if not choices:
                return {"speech": "还想吓我呀？"}
            decisions.append((messages[-1]["content"], kw["timeout"]))
            if len(decisions) == 1:
                started.set()
                release.wait(2)
                return {"selected": "drink:1"}
            return {"selected": "drink:2"}

        with (patch.object(self.b._agent, "invoke", side_effect=interrupted),
              patch("brain.monotonic", side_effect=[100, 100, 100.5, 100.5])):
            worker = Thread(target=self.b.ai_step, args=(False,))
            worker.start()
            self.assertTrue(started.wait(1))
            self.b.chat("左边会让你后悔。")
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(decisions), 2)
        self.assertNotIn("左边", decisions[0][0])
        self.assertIn("左边", decisions[1][0])
        self.assertLess(decisions[1][1], decisions[0][1])
        self.assertTrue(any("梵喝下 2 号" in item for item in self.b.view()["log"]))
        self.assertFalse(any("梵喝下 1 号" in item for item in self.b.view()["log"]))

    def test_offline_and_invalid_endpoint(self):
        self.assertFalse(Config.parse(dict(self.cfg, base_url="http://example.com")).endpoint())
        self.b.configure({})
        self.assertFalse(self.b.check())
        self.assertTrue(self.b.chat("晚上好"))
        for _ in range(2):
            view = self.b.start(seed=1)
            while not view["winner"]:
                view = (self.b.ai_step(speak=False) if view["turn"] == "ai"
                        else self.b.act(view["actions"][0]["id"]))
            self.b.end()
        self.assertFalse(self.server.calls)


if __name__ == "__main__":
    unittest.main()
