"""Two-seat Shot Trick duel. All reads cross the projection in Duel.observe()."""

from dataclasses import dataclass, field
import random
from typing import Literal

from .levels import HAND_LIMIT, Progress, TIERS


Seat = Literal["player", "ai"]
OTHER = {"player": "ai", "ai": "player"}
NAMES = {"player": "玩家", "ai": "梵"}
MAX_ROUNDS = 18


@dataclass(frozen=True)
class Drink:
    name: str
    strength: int
    bonus: str = ""

    def label(self, multiplier=1):
        return f"{self.name} {self.strength * multiplier:+d}"


# Level 1 effects, base alcohol and special-card associations in the original
# DA_Drink_* and DA_SkillItemV2_* tables. Water and Spirytus are transforms.
DRINKS = {
    10: Drink("地狱味美思", 1),
    20: Drink("地狱龙舌兰", 5),
    30: Drink("水", -3),
    40: Drink("地狱生命之水", 9),
    50: Drink("路西法苦艾酒", 1, "flip"),
    60: Drink("贝尔芬格蜂蜜酒", 1, "bell"),
    70: Drink("阿斯莫德杏仁酒", 1, "kiss"),
    80: Drink("撒旦伏特加", 5, "smash"),
    90: Drink("玛门君度", 5, "bless"),
    100: Drink("利维坦阿夸维特", 5, "reset"),
    110: Drink("别西卜波本", 5, "dope"),
}
SPECIALS = tuple(k for k, drink in DRINKS.items() if drink.bonus)


@dataclass(frozen=True)
class Trick:
    name: str
    threshold: int
    hint: str
    targeted: bool = False

    def need(self, limit):
        return self.threshold if self.threshold > 0 else max(0, limit + self.threshold)


CARDS = {
    "check": Trick("查验", 1, "私下查看一杯酒", True),
    "double": Trick("双杯双饮", 2, "立即选两杯，各自结算"),
    "cool": Trick("冷静", 2, TIERS[1].hints()["cool"]),
    "bless": Trick("恶魔的祝福", 10, TIERS[1].hints()["bless"], True),
    "bell": Trick("错乱之钟", 10, "一半机会让对方喝两杯，立即选杯"),
    "smash": Trick("碎杯破局", 2, "砸碎一杯并跳过自己这次饮酒", True),
    "dope": Trick("兴奋剂", 1, "本轮每喝一杯，接下来两轮每杯少醉 1 点"),
    "flip": Trick("天堂地狱", 2, "选一杯随机变成水 −3 或生命之水 +9", True),
    "kiss": Trick("呕吐之吻", -4, "立即选杯，正增量转给对方，下一轮清空手牌"),
    "reset": Trick("重置一饮", 2, "随机替换余下的手牌"),
}


@dataclass
class Drinker:
    drunk: int = 1
    limit: int = 15
    hand: list[str] = field(default_factory=list)
    # Active round intervals for each liver bonus.
    liver: list[tuple[int, int]] = field(default_factory=list)
    seen: set[int] = field(default_factory=set)
    drinks_left: int = 1
    doping: bool = False
    redirect: bool = False
    picks_only: bool = False
    halve: bool = False
    extra: int = 0


@dataclass
class Cup:
    drink: Drink
    multiplier: int = 1
    changed: bool = False
    taken: str = ""


class Duel:
    def __init__(self, seed=None, progress=None):
        self._rng = random.Random(seed)
        self.progress = progress if progress is not None else Progress()
        self.start_level = self.progress.level
        self.xp_gain = self._xp = 0
        self.hand_limit = HAND_LIMIT[self.start_level - 1]
        self.effects = TIERS[self.progress.card_level]
        self.hints = self.effects.hints()
        self.hints.update({k: c.hint for k, c in CARDS.items() if self.effects.rank == 1})
        self.seats = {
            who: Drinker(limit=max(1, 14 + self.start_level - self.progress.limit_loss.get(who, 0)), hand=[
                "check", "cool", self._rng.choice(("flip", "dope", "double", "bless"))
            ][:self.hand_limit])
            for who in OTHER
        }
        self.round = 1
        self.revision = 1
        self.winner = None
        self.log = ["三杯盲选。先手定酒组，双方喝完结算，醉酒度达到上限即败。"]
        self._prepare()

    def _offer(self):
        # The offered multiset is public. The shuffle is separate, and neither
        # projections nor the offline policy receive the seed or permutation.
        offer = [10, 20, self._rng.choice(SPECIALS)]
        self.bottles = [DRINKS[key].label() for key in offer]
        self._rng.shuffle(offer)
        self.cups = {i: Cup(DRINKS[key]) for i, key in enumerate(offer, 1)}

    def _prepare(self):
        self.turn = self.first = "player" if self.round % 2 else "ai"
        self.phase = "bottle"
        self.can_reroll = True
        for seat in self.seats.values():
            seat.seen.clear()
            seat.drinks_left = 1
            seat.picks_only = seat.doping = seat.redirect = seat.halve = False
            seat.extra = 0
            seat.liver = [(a, b) for a, b in seat.liver if b >= self.round]
        self._offer()

    def _shield(self, seat):
        return self.effects.rank * sum(a <= self.round <= b for a, b in seat.liver)

    def _chance(self, percent):
        return percent > 0 and self._rng.randrange(100) < percent

    def _targets(self, key, seat, available):
        if seat.drunk < CARDS[key].need(seat.limit):
            return []
        if key == "check":
            return [n for n in available if n not in seat.seen]
        if key == "flip":
            return [n for n in available if not self.cups[n].changed]
        if key == "bless":
            return [n for n in available if self.cups[n].multiplier == 1]
        if key == "smash":
            return available
        if key == "double" and (len(available) < 2 or seat.drinks_left != 1):
            return []
        if key == "bell" and (self.turn != self.first or seat.drinks_left != 1):
            return []
        if key == "cool" and seat.limit <= self.effects.cool_cost:
            return []
        if key == "reset" and len(seat.hand) <= 1:
            return []
        if key == "dope" and seat.doping:
            return []
        return [None]

    def _actions(self, who):
        if who != self.turn or self.winner is not None:
            return []
        if self.phase == "bottle":
            choices = [{"id": "accept", "kind": "bottle", "label": "就是它了"}]
            if self.can_reroll:
                choices.append({"id": "reroll", "kind": "bottle", "label": "更改酒组"})
            return choices
        seat = self.seats[who]
        available = [n for n, cup in self.cups.items() if not cup.taken]
        choices = [
            {"id": f"drink:{n}", "kind": "drink", "cup": n, "label": f"喝 {n}"}
            for n in available
        ]
        if not seat.picks_only:
            for key in dict.fromkeys(seat.hand):
                card = CARDS[key]
                for n in self._targets(key, seat, available):
                    action = {"id": key, "kind": "card", "label": card.name,
                              "hint": self.hints[key], "card": card.name, "level": self.effects.rank}
                    if n is not None:
                        action.update(id=f"{key}:{n}", cup=n, label=f"{card.name} {n}")
                    choices.append(action)
        return choices

    def observe(self, viewer: Seat | None):
        """Return a fresh JSON-safe public view plus this viewer's secrets only."""
        actions = self._actions(viewer)
        seats = {}
        for who, seat in self.seats.items():
            public = {"drunk": seat.drunk, "limit": seat.limit,
                      "count": len(seat.hand), "shield": self._shield(seat)}
            if who == viewer:
                public["cards"] = [CARDS[key].name for key in seat.hand]
                public["hand"] = [
                    {"name": c.name, "need": c.need(seat.limit), "hint": self.hints[key],
                     "level": self.effects.rank,
                     "playable": any(a.get("card") == c.name for a in actions)}
                    for key in seat.hand for c in [CARDS[key]]
                ]
            seats[who] = public
        cups = []
        for n, cup in self.cups.items():
            known = viewer is not None and n in self.seats[viewer].seen and not cup.taken
            label = "?" + (" · 变" if cup.changed else "") + (f" ×{cup.multiplier}" if cup.multiplier > 1 else "")
            if cup.taken:
                label = cup.taken
            elif known:
                label = cup.drink.label(cup.multiplier)
            cups.append({"id": n, "taken": bool(cup.taken), "known": bool(known), "label": label})
        return dict(round=self.round, turn=self.turn, phase=self.phase, winner=self.winner,
                    level=self.progress.level, xp=self.progress.xp, xp_gain=self.xp_gain,
                    next_xp=self.progress.next_xp, level_gain=self.progress.level-self.start_level,
                    hand_limit=self.hand_limit, card_level=self.effects.rank,
                    next_card_level=self.progress.card_level,
                    revision=self.revision, cups=cups, bottles=self.bottles.copy(),
                    actions=actions, log=self.log[-8:], speech="", quip=False, **seats)

    def act(self, who: Seat, action_id: str):
        """Validate and commit exactly one action. No caller-supplied effect or value."""
        action = next((a for a in self._actions(who) if a["id"] == action_id), None)
        if not action:
            raise ValueError("当前不能执行这个动作")
        seat = self.seats[who]
        actor = NAMES[who]
        n = action.get("cup")
        if action_id == "accept":
            self.phase = "pick"
            self.log.append(f"第 {self.round} 轮，{actor}选定酒组。")
        elif action_id == "reroll":
            self.can_reroll = False
            self._offer()
            self.log.append(f"{actor}要求另换一组酒。")
        elif action["kind"] == "drink":
            self._drink(who, n)
        else:
            key = action_id.split(":")[0]
            seat.hand.remove(key)
            self._play(who, key, n)
        self.revision += 1

    def _play(self, who, key, n):
        actor, seat = NAMES[who], self.seats[who]
        text = f"{actor}使用了{CARDS[key].name}"
        if key == "check":
            seat.seen.add(n)
            others = [i for i, cup in self.cups.items() if not cup.taken and i not in seat.seen]
            if others and self._chance(self.effects.check_extra):
                seat.seen.add(self._rng.choice(others))
            # Even the target is private, including in the public log.
        elif key == "cool":
            seat.drunk = max(0, seat.drunk - self.effects.cool_down)
            seat.limit -= self.effects.cool_cost
            loss = self.progress.limit_loss
            loss[who] = loss.get(who, 0) + self.effects.cool_cost
            text += f"，酒量上限 −{self.effects.cool_cost}，下局仍生效"
        elif key == "bless":
            self.cups[n].multiplier = self.effects.bless
            text += f"，{n} 号杯度数 ×{self.effects.bless}"
        elif key == "flip":
            self.cups[n] = Cup(DRINKS[30 if self._chance(self.effects.flip_water) else 40], changed=True)
            for s in self.seats.values():
                s.seen.discard(n)
            text += f"，{n} 号杯已变换"
        elif key == "bell":
            if self._chance(self.effects.bell):
                other = self.seats[OTHER[who]]
                other.drinks_left = 2
                other.picks_only = True
                text += "，对方须喝两杯"
            else:
                text += "，没能奏效"
            seat.picks_only = True
        elif key == "double":
            seat.drinks_left = 2
            seat.picks_only = True
            seat.halve = self._chance(self.effects.double_half)
            if seat.halve:
                text += "，本轮醉酒增量减半"
        elif key == "dope":
            seat.doping = True
        elif key == "kiss":
            seat.redirect = seat.picks_only = True
        elif key == "reset":
            seat.hand = self._rng.choices(tuple(CARDS), k=len(seat.hand))
            if self._chance(self.effects.reset_extra):
                seat.hand.append("check")
        elif key == "smash":
            if self._chance(self.effects.smash_chance):
                seat.extra = self.effects.smash_extra
            self.cups[n].taken = "已碎"
            self.log.append(f"{actor}砸碎了 {n} 号杯，本轮免饮。")
            self._finish_turn(who)
            return
        self.log.append(text + "。")

    def _drink(self, who, n):
        seat, cup = self.seats[who], self.cups[n]
        strength = cup.drink.strength * cup.multiplier
        delta = strength if strength < 0 else max(0, strength - self._shield(seat))
        if seat.halve and delta > 0:
            delta //= 2
        if who == "player":
            self._xp += max(0, delta)
        target = OTHER[who] if seat.redirect and delta > 0 else who
        recipient = self.seats[target]
        before = recipient.drunk
        recipient.drunk = max(0, before + delta)
        cup.taken = NAMES[who] + "已喝"
        # Only the actual drink and public outcome become common knowledge.
        self.log.append(f"{NAMES[who]}喝下 {n} 号{cup.drink.name}，"
                        f"{NAMES[target]}醉酒度 {recipient.drunk - before:+d}。")
        if seat.doping:
            seat.liver.append((self.round + 1, self.round + 2))
        if cup.drink.bonus and len(seat.hand) < self.hand_limit:
            seat.hand.append(cup.drink.bonus)
        seat.drinks_left -= 1
        if seat.drinks_left:
            self.log.append(f"{NAMES[who]}还要喝一杯。")
        else:
            self._finish_turn(who)

    def _finish_turn(self, who):
        if who == self.first:
            self.turn = OTHER[who]
            return
        p, a = self.seats["player"], self.seats["ai"]
        # Resolve together so the last player still takes a turn, even if
        # the first player goes over. Compare excess points on a double bust.
        x, y = p.drunk - p.limit, a.drunk - a.limit
        if max(x, y) >= 0 or self.round >= MAX_ROUNDS:
            self.winner = "draw" if x == y else "player" if x < y else "ai"
            self.turn = self.phase = "over"
            self.log.append("平局。" if self.winner == "draw" else f"{NAMES[self.winner]}胜出！")
            if self.progress.next_xp:
                self.xp_gain = self._xp
                self.progress.add(self.xp_gain)
                self.log.append(f"本局经验 +{self.xp_gain}。")
                if self.progress.level != self.start_level:
                    self.log.append(f"升至 Lv.{self.progress.level}，下局双方卡牌 Lv.{self.progress.card_level}。")
            return
        for seat in self.seats.values():
            if seat.redirect:
                seat.hand = ["check"] * min(self.hand_limit, self.effects.rank - 1)
            else:
                seat.hand += ["check"] * min(seat.extra, self.hand_limit-len(seat.hand))
                if len(seat.hand) < self.hand_limit:
                    seat.hand.append(self._rng.choices(["check", "double", "cool"], weights=[70, 20, 10])[0])
        self.round += 1
        self._prepare()
