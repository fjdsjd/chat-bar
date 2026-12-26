"""Information for the speaker, and checks on the speaker's own words.

The game supplies a private hand and a public board. The model chooses the
topic, the card (if any) and the truthfulness. No card is picked or inserted
by this module, including during recovery from model errors.
"""
import re
import unicodedata

from . import persona
from .card_catalog import CATALOG, NAMES


def _clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)) if isinstance(text, str) else ""


def forbidden(*lines):
    # 查验 and チェック are actual localized titles. 检验 is not.
    return any(re.search(r"[检檢検][验驗]|[鉴鑑鑒]定", re.sub(r"[\W_]", "", _clean(s)))
               for s in lines)


_COOL = re.compile(r"^冷静[?!。]*$|[张張枚牌卡有藏留抽出用打握着「『“]冷静|冷静[牌卡「」』”]"
                   r"|冷静.{0,5}(?:几张|在手|还有吗|酒量|醒酒|上限|代价|效果|作用|用处|怎么用|什么用|能力|条件)")


def _titles(line):
    return {(key, i) for key, names in NAMES.items() for i, name in enumerate(names)
            if name in line and (name != "冷静" or _COOL.search(line))}


def mentions_card(text):
    return bool(_titles(_clean(text)))


# Static rules go before the changing scene for local prefix caching. There
# are no example lines, proposed cards, bluff weights or selected tactics.
RULES = (
    "\n对战参考资料，不能照读。牌表列出游戏全部牌种，不代表谁持有。\n" + CATALOG +
    "\n你自行根据自己的手牌、双方醉意、酒组、先后手和对手发言决定怎么接话。"
    "要不要提牌、提哪种牌、如实说还是隐瞒或谎称自己持有某牌，都由你决定。"
    "只可就自己的持牌情况诈唬，不得编造规则、实际动作、酒度或对方的牌。"
    "不要汇报手牌总数、列出整手牌或解释策略。不必每次谈牌或数量。诈唬时最多提一个牌名。"
    "提牌时用牌表的正式名称，不用功能代称。日语用括号内的日文原名，中文用括号前的中文原名。"
    "两种语言的牌名、数量和持有人须一致。"
)


def private_scene(hand):
    if hand is None:
        return "我的手牌目前未知，不声称持牌。"
    if not hand:
        return "我现在空手，不声称持牌。"
    return "我的私有手牌（仅供判断）：" + "、".join(
        "／".join(NAMES[key]) + (f" Lv.{level}" if level else "（未达门槛）") for key, level in hand) + "。"


def directive(kind, text, lang, rule):
    if lang == "ja":
        if rule:
            return f"ダーリン「{text}」\nカードの効果を資料に沿って自然に一言で答えて。"
        if kind == "taunt":
            return "相手の番。今の状況に合わせ、相手の判断を揺さぶる短い一言を。"
        return f"ダーリン「{text}」\n勝負中の駆け引き。手札を並べず、名前を出すなら一種類だけ。短く自然に。"
    if rule:
        return f"对方说「{text}」\n依据牌表用简短陈述句回答牌效，不复述问题，不猜持牌情况。"
    if kind == "taunt":
        return "轮到对方。看场上局势临场说一句，让他犹豫。"
    return (f"对方说「{text}」\n对方正在试探你。自己判断是否骗他，用一句玩笑回应。"
            "保护底牌，禁止列举。如果提牌，最多谈一种。")


_NUM = r"[0-9零〇一二两兩三四五六七八九十百几何]+"
_COUNT = re.compile(r"(" + _NUM + r")(?:[张張枚]|个卡)")
_CUP = re.compile(r"(?:左|右|中间|正中|真ん中|中央|第?" + _NUM +
                  r"(?:号|番|杯目|つ目)).{0,5}(?:酒|杯|グラス|度|水|強|弱|烈|淡)|看过.{0,4}(?:左|右|中间|真ん中|中央)"
                  r"|第" + _NUM + r"杯|" + _NUM + r"杯目")
_REPORT = re.compile(
    r"(?:你|我|对方|咱俩|手牌|手札|あなた|わたし|ダーリン).{0,5}(?:还剩|剩下|张牌|残り|合計)"
    r"|(?:你|我|手札|手牌).{0,4}(?:没牌|没有牌|没手牌|ゼロ|空っぽ)"
    r"|(?:我|わたし|手札).{0,4}(?:没有牌|没牌了|もうない)"
)
_OPPONENT = re.compile(r"你(?:的|手|还|剩|也?有|藏|攥|握|拿|留|抽)|(?:あなた|ダーリン|君)(?:の|は|が|も)")
_HOLDING = re.compile(
    r"我.{0,6}(?:有|藏|握|留).{0,5}(?:牌|卡)|我这张|这张牌|持って|隠して|この一枚|手札がある"
    r"|我.{0,5}(?:藏着|藏了|留着|留了|拿着|握着|有[「『“])|恶魔.{0,2}祝福|悪魔.{0,2}祝福"
)
_BAD = re.compile(
    r"等等|等我|稍等|待ってて|待ってね|おまえ|お前|貴様|が二枚を|牌名|カード名|私有手牌|未达门槛"
    r"|你的牌.{0,6}看|(?:あなた|あんた)の(?:牌|手札).{0,6}見"
    r"|(?:、[ぁ-んァ-ヿ]|気づか|你猜是真是)[。!?~〜]*$"
    r"|(?:それで|それじゃあ|なのに|けれど|は|見|を|が|漏|稍微|可是|然后|要不)(?:\.{2,}|[~〜]+)$"
)


def _quantity(s):
    if s.isdecimal():
        return int(s) if len(s) <= 2 else -1
    digits = "零一二三四五六七八九"
    s = s.replace("两", "二").replace("兩", "二")
    if s in digits:
        return digits.index(s)
    if re.fullmatch("[一二三]?十[一二三四五六七八九]?", s):
        a, b = s.split("十")
        return (digits.index(a) if a else 1)*10 + (digits.index(b) if b else 0)
    return -1


def allowed(lines, hand, lang="zh", rule=False):
    """Reject bad lines as a unit. Never repair one by adding or changing a title."""
    if forbidden(*lines):
        return False
    versions = []
    for i, raw in enumerate(lines):
        if not isinstance(raw, str):
            return False
        line = _clean(raw)
        if _CUP.search(line) or _BAD.search(line) or _REPORT.search(line):
            return False
        language = (lang == "ja") != bool(i)
        titles = _titles(line)
        if any(is_ja != language for _, is_ja in titles):
            return False
        named = frozenset(key for key, _ in titles)
        counts = tuple(map(_quantity, _COUNT.findall(line)))
        if rule:
            if re.search(r"(?:我|你|对方|手里|手上).{0,5}(?:有|握|藏|攥|留着|剩下)|持って|隠して|手札にある", line):
                return False
        else:
            if not named and (counts or (not hand and _HOLDING.search(line))):
                return False
            if named and (not hand or _OPPONENT.search(line) or len(named) > 1):
                return False
            if counts and (len(counts) != 1 or not 1 <= counts[0] <= len(hand)):
                return False
        versions.append((named, counts))
    return len(set(versions)) <= 1


def fallback(previous, lang, rnd, rule=False):
    # Only used when a reply is missing or fails validation. No claims or card names.
    if rule:
        return {"zh": "这条规则我还得再确认一下。", "ja": "そのルールは、ちょっと確かめさせてね。"}
    pool = [("哎呀，打听得这么仔细，怕啦？", "そんなに気になるの？怖くなった？"),
            ("我说了，你就会信吗？", "わたしが言ったら、信じるの？"),
            ("呵呵，猜对了有奖励哦。", "ふふ、当てたらご褒美ね。")]
    fresh = [pair for pair in pool if not persona.repeated(pair[lang == "ja"], previous)]
    zh, ja = rnd.choice(fresh or pool)
    return {"zh": zh, "ja": ja}

