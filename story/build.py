"""Index the installed game's scripts. Only the original Japanese text is used for context."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).parent
SRC = ROOT / ".extract"

# Route by exact script, not a line substring or the name of the localized character.
# Story events, flashbacks, menus, room transitions, and unvoiced commands are
# intentionally absent. The same wave may appear in both an ordinary exchange
# and a protected event. Routing is by command path, not the wave alone.
SCENES = {
    "CS_Search_BarDrinkTalk": "在吧台小酌闲谈。接住上一句的话头，不触发新剧情。",
    "CS_Search_FamTalk_Normal": "吧台相谈，回应下一局的邀请。",
    "CS_Battle_Bottle_Cancel": "玩家取消选瓶，回敬一句。",
    "CS_Battle_Bottle_Confirm": "玩家选定酒瓶，回应选择。",
    "CS_Battle_Bottle_Wait_Select": "正在等玩家挑选酒瓶，逗他一句。",
    "CS_Battle_Glass_Wait_Select": "开始选杯，让玩家先选。",
    "CS_Battle_Cheers": "举杯，向对方说一句祝酒词。",
    "CS_Search_BarDrink_CheersVoice": "举杯，向对方说一句祝酒词。",
    "CS_Battle_Draw": "双方平局，邀他再来一局。",
    "CS_Battle_Drink_High": "一口烈酒后的短促感叹。",
    "CS_Search_BarDrink_DrinkVoice": "一口烈酒后的短促感叹。",
    "CS_FamAnim_Drink_Final_C_00": "一口烈酒后的短促感叹。",
    "CS_Battle_Drink_Low": "尝到淡酒时略带疑惑的短促感叹。",
    "CS_Battle_FamRule_Suggest": "酒魔临时提议新规则，沿用当下效果，不能另造规则。",
    "CS_Battle_Pose": "玩家暂停，轻声问他怎么了。",
    "CS_Battle_Trick_Wait_Select": "等待玩家选牌，猜他要出什么花招。",
    "CS_Battle_Win": "玩家赢了，酒魔输了，按当前反应邀请再战。",
    **{
        "CS_Trick_" + name + "_Reaction": "玩家刚刚出牌，依照这次牌效作出简短反应。"
        for name in ("Breakthrough", "Check", "CoolDown", "DemonBlessing",
                     "Doping", "HeavenHell", "MadnessBell", "ResetShot", "TwoHand")
    },
}


def dump(name, data):
    (ROOT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")


def lua(data):
    if isinstance(data, dict):
        return "{\n" + "".join(f"  [{lua(k)}]={lua(v)},\n" for k, v in sorted(data.items())) + "}"
    if isinstance(data, list):
        return "{" + ",".join(map(lua, data)) + "}"
    if isinstance(data, str):
        if any(ord(c) < 32 and c not in "\r\n\t" for c in data):
            raise ValueError("Unexpected control character in source")
        return json.dumps(data, ensure_ascii=False)
    return json.dumps(data)


def build():
    stream = (SRC / "story.jsonl").read_bytes()
    records = [json.loads(x) for x in stream.splitlines()]
    lines, tables, commands, routes = {}, {}, {}, {}
    voices = {Path(p).stem for p in (SRC / "paths.txt").read_text(encoding="utf-8").splitlines()
              if "/Audio/Voice/" in p and p.endswith(".uasset")}
    for r in records:
        path, props = r["path"], r["properties"] or {}
        if r["type"] == "LocalizeTextData":
            idx = props["Languages"].index("ja")
            for row in props["LocalizeTexts"]:
                key = row["Key"]
                assert key not in lines
                lines[key] = row["Texts"][idx]
                tables[key] = path.rsplit(".", 1)[1]
        elif r["type"] == "CBS_Command_RunScript":
            routes[path] = props["Script"]["Path"]["AssetPathName"]
        elif r["type"] in ("BCS_ChobiCommand_Dialogue", "BCS_ChobiCommand_DialogueNoVoice"):
            assert path not in commands and path.startswith("/Game/Bacchus/EventScript/")
            commands[path] = r
        else:
            raise ValueError(r["type"])

    protected, eligible, keyed, auto = set(), defaultdict(set), {}, set()
    ai_paths = set()
    for path, r in commands.items():
        props = r["properties"] or {}
        ref = props.get("Text") or {}
        key = ref.get("Key")
        if not key:
            assert not ref.get("SourceString")
            continue
        assert ref["TableId"] == tables[key] and lines[key]
        keyed[path] = key
        name = path.split(":")[0].rsplit(".", 1)[1]
        if (name not in SCENES or key not in voices or "Voice" in props
                or r["type"] != "BCS_ChobiCommand_Dialogue"
                or key.startswith("BATTLE_WIN_")  # nonverbal retching animation
                or key == "BATTLE_F-TRICK_FIRST_000"):  # rule introduction
            protected.add(key)
        else:
            ai_paths.add(path)
            eligible[key].add(SCENES[name])
            if props.get("Auto"):
                auto.add(key)

    assert len(commands) == 1020 and len(keyed) == 909 and len(routes) == 153
    assert len(voices) == 709 and len(lines) >= 1444
    policy = {}
    for key in eligible:
        scene = " / ".join(sorted(eligible[key]))
        if key == "BATTLE_B-CANCEL_PHASE000_010":
            scene = "轻快地应允玩家。"
        policy[key] = {"ja": lines[key], "scene": scene, "auto": key in auto}
    assert not any(key.startswith(("EVE_", "PAST_", "SYS_NEWGAME_")) for key in policy)
    original = {key: lines[key] for key in set(keyed.values())}
    dump("ja.json", original)
    dump("policy.json", policy)
    index = {
        "keys": {key: [tables[key], ja] for key, ja in original.items()},
        "routes": routes,
        "commands": {path: [key, path in ai_paths] for path, key in keyed.items()},
    }
    (ROOT / "story_index.lua").write_text("-- Generated by story/build.py.\nreturn " + lua(index) + "\n",
                                         encoding="utf-8")
    audit = {
        "input_sha256": hashlib.sha256(stream).hexdigest(),
        "tables": sum(r["type"] == "LocalizeTextData" for r in records),
        "language": "ja",
        "table_rows": len(lines),
        "commands": len(commands),
        "empty_commands": len(commands) - len(keyed),
        "keyed_commands": len(keyed),
        "script_links": len(routes),
        "keys": len(original),
        "ai_keys": len(policy),
        "native_keys": len(original) - len(policy),
        "shared_keys_routed_by_command": sorted(eligible.keys() & protected),
        "ai_commands": len(ai_paths),
        "ai_by_table": Counter(tables[k] for k in policy),
    }
    dump("coverage.json", audit)
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    build()
