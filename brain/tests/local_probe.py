"""Optional on-host probe of the launcher-supplied llama.cpp service."""

from pathlib import Path
import json
import sys
import time

import httpx

from app.services import Children, Local
from brain import Brain
from brain.agent import _tls


def run(port=None):
    children = Children() if not port else None
    records = []
    out = Path(__file__).resolve().parents[2] / ".runtime/brain/local-probe.json"
    out.parent.mkdir(exist_ok=True, parents=True)
    try:
        if children:
            server = Local(children)
            config = server.config({"timeout": 20, "builtin": True})
        else:
            config = dict(base_url=f"http://127.0.0.1:{int(port)}/v1",
                          model="Qwen3-4B-Instruct-2507", api_key="", timeout=20, builtin=True)
        health = config["base_url"].removesuffix("/v1") + "/health"
        started = time.monotonic()
        while time.monotonic() - started < 90:
            if children and server.process.poll() is not None:
                raise RuntimeError("Local server exited")
            try:
                with httpx.Client(trust_env=False, timeout=1, verify=_tls(False)) as client:
                    auth = {"Authorization": "Bearer " + config["api_key"]} if config["api_key"] else {}
                    if client.get(health, headers=auth).is_success:
                        break
            except httpx.HTTPError:
                pass
            time.sleep(.3)
        else:
            raise RuntimeError("Local server startup timed out")
        bot = Brain(config)

        def timed(task, callback, *args):
            before = time.monotonic()
            answer = callback(*args)
            result = {"task": task, "seconds": round(time.monotonic()-before, 3),
                      "error": bot.last_error}
            if isinstance(answer, dict):
                result["message"] = answer["log"][-1]
            else:
                result["reply"] = answer
                if isinstance(answer, str):
                    result["delivery"] = bot.last_delivery
            print(json.dumps(result, ensure_ascii=False), flush=True)
            records.append(result)
            out.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf8")
            return answer

        timed("tool check", bot.check)
        timed("zh chat", bot.chat, "怎么只有我一个客人？")
        timed("zh reaction", bot.story, "BATTLE_B-CANCEL_PHASE000_000")
        timed("zh conversation", bot.story, "BAR_TALK_PHASE000_180_000")
        bot.configure(dict(config, language="ja"))
        timed("ja chat", bot.chat, "今日はちょっと疲れたよ。")
        timed("ja reaction", bot.story, "BATTLE_CHEERS_PHASE040_020")
        bot.configure(config)
        bot.start(seed=12)
        bot.act("accept")
        bot.act("check:1")
        bot.act("drink:1")
        timed("distraction", bot.chat, "那杯肯定不是给你准备的。")
        for n in range(6):
            if bot.view()["turn"] != "ai":
                break
            view = timed(f"play {n}", bot.ai_step, False)
            if view["quip"]:
                timed("taunt", bot.taunt)
    finally:
        if children:
            children.close()


if __name__ == "__main__":
    run(*sys.argv[1:])
