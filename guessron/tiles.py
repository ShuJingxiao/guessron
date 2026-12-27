"""牌的定义与基础工具。

牌用 0..33 的整数表示：
  0..8   一万..九万
  9..17  一筒..九筒
  18..26 一索..九索
  27..33 东 南 西 北 白 发 中
"""
from __future__ import annotations

SUITS = ("m", "p", "s")
SUIT_NAMES = ("万", "筒", "索")
HONOR_NAMES = ("东", "南", "西", "北", "白", "发", "中")

EAST, SOUTH, WEST, NORTH, HAKU, HATSU, CHUN = range(27, 34)
WINDS = (EAST, SOUTH, WEST, NORTH)
DRAGONS = (HAKU, HATSU, CHUN)
TERMINALS = (0, 8, 9, 17, 18, 26)
HONORS = tuple(range(27, 34))
YAOCHUU = tuple(sorted(TERMINALS + HONORS))

ROUND_WIND = EAST

_CN_DIGITS = "一二三四五六七八九"


def is_suited(tile: int) -> bool:
    return 0 <= tile < 27


def is_honor(tile: int) -> bool:
    return 27 <= tile < 34


def is_terminal(tile: int) -> bool:
    return is_suited(tile) and (tile % 9 == 0 or tile % 9 == 8)


def is_terminal_or_honor(tile: int) -> bool:
    return is_honor(tile) or is_terminal(tile)


def is_simple(tile: int) -> bool:
    return is_suited(tile) and 1 <= tile % 9 <= 7


def is_wind(tile: int) -> bool:
    return tile in WINDS


def is_dragon(tile: int) -> bool:
    return tile in DRAGONS


def suit_of(tile: int) -> int:
    if tile < 27:
        return tile // 9
    return 3


def rank_of(tile: int) -> int:
    """1..9 for suits, 1..7 for honors (east..chun)."""
    if tile < 27:
        return tile % 9 + 1
    return tile - 26


def tile_name(tile: int) -> str:
    """中文全名，例如 五万、东、发。"""
    if tile < 27:
        suit = tile // 9
        return _CN_DIGITS[tile % 9] + SUIT_NAMES[suit]
    return HONOR_NAMES[tile - 27]


def tile_label(tile: int) -> str:
    """短标签，例如 5m、E、P、F、C。"""
    if tile < 27:
        return f"{tile % 9 + 1}{SUITS[tile // 9]}"
    return ("E", "S", "W", "N", "P", "F", "C")[tile - 27]


def dora_next(tile: int) -> int:
    """宝牌指示牌对应的宝牌。"""
    if tile < 27:
        base = tile // 9 * 9
        return base + (tile - base + 1) % 9
    if tile in WINDS:
        return 27 + (tile - 27 + 1) % 4
    return 31 + (tile - 31 + 1) % 3


def dora_next_word(tile: int) -> str:
    """用于解析字符串中的宝牌指示牌。"""
    return tile_label(dora_next(tile))


def parse_tiles(text: str) -> list[int]:
    """解析 '123m456p789s11z' 形式的手牌字符串。

    支持字母 m/p/s/z；z 的 1..7 对应东南西北白发中。
    空格与下划线会被忽略。
    """
    result: list[int] = []
    digits: list[int] = []
    for ch in text.lower():
        if ch.isspace() or ch == "_":
            continue
        if ch.isdigit():
            digits.append(int(ch))
            continue
        if ch not in "mpsz":
            raise ValueError(f"不可解析牌字符串：{text!r}")
        if not digits:
            raise ValueError(f"牌字符串缺少数字：{text!r}")
        base = {"m": 0, "p": 9, "s": 18, "z": 27}[ch]
        for d in digits:
            if ch == "z":
                if not 1 <= d <= 7:
                    raise ValueError(f"字牌编号越界：{d}z")
            elif not 1 <= d <= 9:
                raise ValueError(f"数牌编号越界：{d}{ch}")
            result.append(base + d - 1)
        digits = []
    if digits:
        raise ValueError(f"牌字符串末尾缺少花色：{text!r}")
    return result


def format_tiles(tiles: list[int] | tuple[int, ...]) -> str:
    """把牌列表格式化为可读字符串（按花色分组）。"""
    from collections import Counter

    counts = Counter(tiles)
    parts: list[str] = []
    for base, suffix in ((0, "m"), (9, "p"), (18, "s"), (27, "z")):
        width = 7 if suffix == "z" else 9
        chars = "".join(str(i + 1) * counts[base + i] for i in range(width))
        if chars:
            parts.append(chars + suffix)
    return " ".join(parts)


ALL_TILES = tuple(range(34))
