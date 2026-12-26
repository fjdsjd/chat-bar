"""The persistent part of a duel profile. No game save is read or written."""

from dataclasses import dataclass, field


# DT_PlayerLevelStatus (normal). Index 0 corresponds to Lv. 1.
XP_TO_LEVEL = (0, 30, 33, 37, 41, 45, 50, 54, 59, 64, 69, 75, 80, 86, 92, 98, 105, 111, 118, 125)
HAND_LIMIT = (2, 3, 3, 3, 3, 4, 4, 4, 4, 4, 5, 5, 5, 5, 5, 6, 6, 6, 6, 7)
MAX_LEVEL = len(XP_TO_LEVEL)


@dataclass
class Progress:
    level: int = 1
    xp: int = 0
    # Retain each seat's loss across matches in this simulation session
    # only. serialize() deliberately persists just level and XP.
    limit_loss: dict[str, int] = field(default_factory=dict, init=False, repr=False, compare=False)

    @classmethod
    def read(cls, data):
        if not isinstance(data, dict):
            return cls()
        level, xp = data.get("level", 1), data.get("xp", 0)
        if type(level) is not int or type(xp) is not int or not 1 <= level <= MAX_LEVEL or xp < 0:
            return cls()
        result = cls(level)
        result.add(xp)
        return result

    def add(self, amount):
        self.xp += amount
        while self.next_xp and self.xp >= self.next_xp:
            self.xp -= self.next_xp
            self.level += 1
        if self.level == MAX_LEVEL:
            self.xp = 0

    @property
    def next_xp(self):
        return XP_TO_LEVEL[self.level] if self.level < MAX_LEVEL else 0

    @property
    def card_level(self):
        # Duel-specific shared upgrade path. The base game uses Soul unlocks.
        return min(4, self.level)

    def serialize(self):
        return dict(level=self.level, xp=self.xp)


@dataclass(frozen=True)
class Effects:
    rank: int
    check_extra: int
    double_half: int
    cool_down: int
    cool_cost: int
    bless: int
    bell: int
    smash_extra: int
    smash_chance: int
    flip_water: int
    reset_extra: int

    def worth_cooling(self, drunk, limit, known, pool):
        """Use the ice pick only to avert a plausible bust, never to waste capacity."""
        margin = limit - drunk
        if limit <= self.cool_cost or min(drunk, self.cool_down) <= self.cool_cost:
            return False
        known = tuple(known)
        if any(value < margin for value in known):
            return False
        return margin <= max((*known, *pool), default=5)

    def hints(self):
        return {
            "check": f"私下查看一杯，{self.check_extra}% 再查一杯",
            "double": f"立即喝两杯，{self.double_half}% 醉酒增量减半",
            "cool": (f"冰锥使自己醉酒度 −{self.cool_down}，酒量上限 −{self.cool_cost}，"
                     "上限损失延续到下一局，谨慎使用"),
            "bless": f"目标杯度数 ×{self.bless}，水的负度数也按此倍率计算（−3 变 −{3*self.bless}）",
            "bell": f"{self.bell}% 令对方喝两杯，立即选杯",
            "smash": f"碎杯免饮，{self.smash_chance}% 再抽 {self.smash_extra} 张查验",
            "dope": f"本轮每喝一杯，接下来两轮每杯少醉 {self.rank} 点",
            "flip": f"变成水 −3（{self.flip_water}%）或生命之水 +9",
            "kiss": f"正增量转给对方，下轮只留 {self.rank - 1} 张查验",
            "reset": f"随机替换余牌，{self.reset_extra}% 再得一张查验",
        }


# Based on SYS_00TRK_01_01 .. SYS_00TRK_10_04 (Japanese). In the independent
# duel there is no native coin animation. Slower tosses improve odds of water.
TIERS = {
    1: Effects(1, 0, 0, 8, 3, 2, 50, 0, 0, 50, 0),
    2: Effects(2, 30, 10, 8, 2, 3, 70, 1, 50, 60, 25),
    3: Effects(3, 60, 25, 8, 1, 4, 90, 1, 100, 70, 50),
    4: Effects(4, 90, 50, 10, 1, 5, 100, 2, 100, 80, 100),
}
