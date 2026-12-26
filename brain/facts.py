"""Numbers spoken at the native table come from its public projection."""

import re
import unicodedata

from .banter import mentions_card


_STRENGTH = re.compile(
    r"度[数數]|酒精(?:度|含量|浓度)|(?:多少|几|幾)度|酒.{0,6}(?:多烈|多强|多少点)"
    r"|(?:看见|看到|看看|看清|看得见|看得清|能看|看得到|能见|看不看得见).{0,12}(?:酒|三杯|三瓶)"
    r"|(?:场上|桌上|这组|这三[杯瓶]).{0,8}(?:什么酒|哪些酒|酒.{0,4}(?:是什么|看得到|看得见))"
    r"|何度(?!も|目)|何パーセント|アルコール(?:量|度)|(?:お?酒|グラス).{0,8}(?:強さ|見え)"
    r"|(?:見える|見えてる).{0,6}(?:お?酒|グラス)"
)
_HANDS = re.compile(
    r"(?:你|我|梵|她|手上|手中|手里).{0,9}(?:什么牌|底牌|哪张牌|什么卡|啥牌|有.{0,4}(?:查验|检验|冷静|牌吗))"
    r"|(?:手牌|手札|底牌|カード).{0,8}(?:什么|哪|哪张|说说|見せ|教え|何|ある)"
    r"|"
    r"手[里中上].{0,6}(?:几|多少)|(?:还|剩|有|你|我).{0,4}(?:几|多少)[张張]"
    r"|(?:几|多少)[张張]牌|牌.{0,6}(?:几张|多少|剩几|数量|张数)|手牌数|何枚|カード.{0,6}(?:残|枚数)"
    r"|(?:手[上里中]?的?牌|手札)(?:呢|吗|有|剩|还|是|は|の枚数|が残|って|[?!。]|$)"
    r"|(?:看到|看见|看得到|知道).{0,6}(?:的牌|手牌)"
)
_FOLLOW_UP = re.compile(
    r"(?:那|那么|所以|换了|换一组|再看|じゃあ|で)?[,、]?(?:现在|这回|这轮|这组|这次|刚才|新的|换完|还有|我|你|"
    r"分别|都是|有|还剩|还|能看见|看见|再说一遍|说说看|说说|多少|今|今回|次|今度|わたし|あなた|もう一度)?"
    r"(?:的|は)?(?:呢|啊|呀|吗|多少|几张|どう|どうなの|いくつ|いくら)?[,。!?~…]*"
)
_NUM = r"[0-9零〇一二两三四五六七八九十百]+"
_DRINK_CLAIM = re.compile(
    rf"(?<!もう)(?<!再){_NUM}(?:度(?!目|も)|%|パーセント)"
    rf"|{_NUM}[、,]{_NUM}[、,]{_NUM}|(?:度数|酒精度).{{0,5}}{_NUM}"
)
_HAND_CLAIM = re.compile(
    rf"(?:手牌|手札|手上|手里|手中|残り|あと|剩|有).{{0,8}}{_NUM}[张張枚]"
    rf"|(?:我|你|咱俩|わたし|私|あなた|ダーリン)[はが各就才只]*{_NUM}[张張枚]"
    rf"|{_NUM}[张張枚](?:牌|手牌|手札|在手|残|持)|(?:没[有剩]?|没有了)手牌|手札(?:が|は)?(?:ない|ゼロ)"
)


def mentions_table(text):
    """Avoid inventing a table while waiting for the first native snapshot."""
    return re.search(r"场上|桌上|这三[杯瓶]|这组酒|手牌|手札|この[三3]杯|テーブルの", text)


def _clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)) if isinstance(text, str) else ""


def claims(*lines):
    """Catch unsolicited numeric statements on either side of a generated pair."""
    text = "\n".join(map(_clean, lines))
    return bool(_DRINK_CLAIM.search(text)), bool(_HAND_CLAIM.search(text))


_ICE = re.compile(r"冰锥|冰錐|冷静|アイスピック|クールダウン")


def effect_question(text):
    """A rules question is different from asking what she holds or sees."""
    line = _clean(text)
    if re.search(r"手牌|手里|几张|多少张|藏着|有.{0,3}张|手札|持って|何枚", line):
        return False
    if (re.search(r"祝福", line) and re.search(r"水|负度|マイナス", line)
            and re.search(r"翻倍|加倍|倍|生效|有效|度数|作用|管用|効く|効き|どうなる|効果", line)):
        return True
    if (_ICE.search(line)
            and re.search(r"上限|酒量|永久|下一局|下局|恢复|代价|什么效果|次の|次も|戻る|効果", line)):
        return True
    return bool(mentions_card(text) and re.search(
        r"效果|作用|用处|干嘛|怎么用|有什么用|条件|升级|倍率|倍数|会怎样|怎么生效|牌效|能力|効果|使い方|どうなる|何ができ", line))


def rule_focus(text):
    """Only mechanics, never a sample line or a proposed card to claim."""
    if _ICE.search(text):
        return "规则核对：醉酒度下降，酒量上限也下降。下局上限仍降低，不能自动恢复。次の対戦でも上限の低下は継続。"
    if "祝福" in text and "水" in text:
        return "规则核对：倍率适用于水，负数乘倍率，效果增强。水にも倍率が適用される。"
    return ""


def contradicts_rule(text, lines):
    for raw in lines:
        line = _clean(raw)
        if line.endswith("?"):
            return True
        if _ICE.search(text):
            positive = re.sub(r"(?:不|没|無|无|未)(?:会|能|可|再|法|有)?(?:恢复|还原|重置|回到)", "", line)
            if re.search(r"恢复|还原|重置|回到|戻る|戻りま|回復する|回復しま|リセットされる|只.{0,2}本局", positive):
                return True
        if "祝福" in text and "水" in text and re.search(
                r"水.{0,8}(?:不(?:能|会|受|翻|加|变|起)|没效果|无效|除外|効かない|変わらない|対象外)",line):
            return True
    return False


def question(text, recent):
    text = _clean(text)
    drinks, hands = bool(_STRENGTH.search(text)), bool(_HANDS.search(text))
    if not drinks and (len(_DRINK_CLAIM.findall(text)) >= 2 or
                       re.search(rf"是{_NUM}度(?:吗|吧|对吗|\?)", text)):
        drinks = True
    if not (drinks or hands) and _FOLLOW_UP.fullmatch(text):
        # History selects a topic only. Never read numbers from it, even if
        # the player supplied them or the table has since been rerolled.
        for who, line in reversed(recent):
            if who == "ファム":
                topics = claims(line)
                if any(topics):
                    return topics
            elif who == "ダーリン" and not _FOLLOW_UP.fullmatch(_clean(line)):
                return question(line, ())
    return drinks, hands


def reply(view, topics):
    """Build both languages from the same public values, never from cup order."""
    drinks, hands = topics
    zh, ja = "", ""
    if drinks:
        strengths = view.get("strengths", [])
        if len(strengths) == 3:
            def degrees(minus):
                return "、".join(f"{minus if n < 0 else ''}{abs(n)}度" for n in strengths)
            z, j = degrees("负"), degrees("マイナス")
            if view.get("revision", 0) % 2:
                zh, ja = f"这组有{z}哦。", f"この組は{j}よ。"
            else:
                zh, ja = f"我看到的是{z}呀。", f"見えてるのは{j}ね。"
        else:
            zh, ja = "这组的度数我还看不清呢。", "まだ度数が見えないの。"
    if hands:
        zh += "牌嘛，自己猜。"
        ja += "手札は、当ててみて。"
    return {"zh": zh, "ja": ja}
