"""日麻规则核心：和牌、听牌、分解、役、符、点数。

这里不保存牌局状态，也不依赖界面；engine.py 负责状态机。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Sequence

from .tiles import (
    ALL_TILES,
    DRAGONS,
    EAST,
    HATSU,
    ROUND_WIND,
    TERMINALS,
    WINDS,
    YAOCHUU,
    dora_next,
    is_dragon,
    is_honor,
    is_simple,
    is_terminal,
    is_terminal_or_honor,
    suit_of,
    tile_name,
)

GREEN_TILES = frozenset({19, 20, 21, 23, 25, HATSU})


@dataclass(frozen=True)
class Meld:
    """副露/杠。tiles 为排序后的牌；called_tile 记录吃/碰/明杠/加杠中来自对手的牌。"""

    kind: str  # chi / pon / kan / ankan / kakan
    tiles: tuple[int, ...]
    called_tile: int | None = None  # 吃/碰/明杠/加杠中来自对手的那张牌

    def __post_init__(self) -> None:
        if self.kind not in ("chi", "pon", "kan", "ankan", "kakan"):
            raise ValueError(f"未知副露类型：{self.kind}")
        expected = 3 if self.kind in ("chi", "pon") else 4
        if len(self.tiles) != expected:
            raise ValueError(f"{self.kind} 应有 {expected} 张牌，实际 {len(self.tiles)}")
        if tuple(sorted(self.tiles)) != self.tiles:
            object.__setattr__(self, "tiles", tuple(sorted(self.tiles)))
        if self.called_tile is not None and self.called_tile not in self.tiles:
            raise ValueError("called_tile 必须属于副露牌")

    @property
    def open(self) -> bool:
        return self.kind != "ankan"

    @property
    def is_kan(self) -> bool:
        return self.kind in ("kan", "ankan", "kakan")

    @property
    def concealed_kan(self) -> bool:
        return self.kind == "ankan"

    @property
    def tile(self) -> int:
        if self.kind == "chi":
            return self.tiles[0]
        return self.tiles[0]


@dataclass(frozen=True)
class Group:
    """完成形里的一组面子（雀头单独存）。"""

    kind: str  # shuntsu / koutsu / kantsu
    tile: int
    tiles: tuple[int, ...]
    open: bool = False
    from_meld: bool = False

    @property
    def is_kan(self) -> bool:
        return self.kind == "kantsu"


@dataclass(frozen=True)
class WinContext:
    tsumo: bool = False
    riichi: bool = False
    ippatsu: bool = False
    seat_wind: int = EAST
    round_wind: int = ROUND_WIND
    dora_indicators: tuple[int, ...] = ()
    ura_indicators: tuple[int, ...] = ()

    @property
    def is_dealer(self) -> bool:
        return self.seat_wind == EAST


@dataclass(frozen=True)
class WinResult:
    yaku: tuple[tuple[str, int], ...]
    yakuman: tuple[str, ...]
    han: int  # 普通役 + 宝牌 + 里宝牌的合计
    fu: int
    dora: int
    ura: int
    points: int
    base_points: int
    limit: str
    winning_tile: int
    wait: str
    groups: tuple[Group, ...] = ()
    pair: int | None = None

    @property
    def yakuman_count(self) -> int:
        return len(self.yakuman)


def count_tiles(tiles: Iterable[int]) -> list[int]:
    counts = [0] * 34
    for tile in tiles:
        counts[tile] += 1
    return counts


def tiles_from_counts(counts: Sequence[int]) -> list[int]:
    return [tile for tile, n in enumerate(counts) for _ in range(n)]


def is_closed(melds: Sequence[Meld]) -> bool:
    return all(not meld.open for meld in melds)


def _as_group(meld: Meld) -> Group:
    if meld.kind == "chi":
        return Group("shuntsu", meld.tiles[0], meld.tiles, open=True, from_meld=True)
    if meld.kind in ("pon",):
        return Group("koutsu", meld.tiles[0], meld.tiles, open=True, from_meld=True)
    # kan / ankan / kakan
    return Group(
        "kantsu",
        meld.tiles[0],
        meld.tiles,
        open=meld.open,
        from_meld=True,
    )


# ---------------------------------------------------------------------------
# 和牌与听牌
# ---------------------------------------------------------------------------


def _can_form_melds(counts: list[int], needed: int) -> bool:
    if needed == 0:
        return all(c == 0 for c in counts)
    try:
        first = next(i for i, c in enumerate(counts) if c > 0)
    except StopIteration:
        return False

    if counts[first] >= 3:
        counts[first] -= 3
        if _can_form_melds(counts, needed - 1):
            counts[first] += 3
            return True
        counts[first] += 3

    if first < 27 and first % 9 <= 6 and counts[first + 1] > 0 and counts[first + 2] > 0:
        counts[first] -= 1
        counts[first + 1] -= 1
        counts[first + 2] -= 1
        if _can_form_melds(counts, needed - 1):
            counts[first] += 1
            counts[first + 1] += 1
            counts[first + 2] += 1
            return True
        counts[first] += 1
        counts[first + 1] += 1
        counts[first + 2] += 1

    return False


def is_standard_agari(counts: Sequence[int], meld_count: int = 0) -> bool:
    """普通形：若干面子 + 雀头。"""
    needed = 4 - meld_count
    if needed < 0 or len(counts) != 34:
        return False
    if sum(counts) != needed * 3 + 2:
        return False
    work = list(counts)
    for pair in range(34):
        if work[pair] < 2:
            continue
        work[pair] -= 2
        if _can_form_melds(work, needed):
            work[pair] += 2
            return True
        work[pair] += 2
    return False


def is_chiitoitsu(counts: Sequence[int], meld_count: int = 0) -> bool:
    if meld_count != 0 or len(counts) != 34 or sum(counts) != 14:
        return False
    pairs = 0
    for n in counts:
        if n == 2:
            pairs += 1
        elif n != 0:
            return False
    return pairs == 7


def is_kokushi(counts: Sequence[int], meld_count: int = 0) -> bool:
    if meld_count != 0 or len(counts) != 34 or sum(counts) != 14:
        return False
    pair = False
    for tile, n in enumerate(counts):
        if is_terminal_or_honor(tile):
            if n == 0:
                return False
            if n == 2:
                if pair:
                    return False
                pair = True
            elif n != 1:
                return False
        elif n != 0:
            return False
    return pair


def is_agari(counts: Sequence[int], meld_count: int = 0) -> bool:
    if sum(counts) != (4 - meld_count) * 3 + 2:
        return False
    if is_standard_agari(counts, meld_count):
        return True
    if meld_count == 0 and (is_chiitoitsu(counts) or is_kokushi(counts)):
        return True
    return False


def structural_waits(counts: Sequence[int], meld_count: int = 0) -> list[int]:
    """仅按牌形求听牌张，不检查役，也不剔除已见光的牌。"""
    work = list(counts)
    waits: list[int] = []
    for tile in ALL_TILES:
        work[tile] += 1
        if is_agari(work, meld_count):
            waits.append(tile)
        work[tile] -= 1
    return waits


def _enumerate_concealed_melds(counts: list[int], needed: int) -> list[tuple[Group, ...]]:
    results: list[tuple[Group, ...]] = []
    acc: list[Group] = []

    def rec(rem_melds: int) -> None:
        if rem_melds == 0:
            if all(c == 0 for c in counts):
                results.append(tuple(acc))
            return
        try:
            first = next(i for i, c in enumerate(counts) if c > 0)
        except StopIteration:
            return

        if counts[first] >= 3:
            counts[first] -= 3
            acc.append(Group("koutsu", first, (first, first, first)))
            rec(rem_melds - 1)
            acc.pop()
            counts[first] += 3

        if (
            first < 27
            and first % 9 <= 6
            and counts[first + 1] > 0
            and counts[first + 2] > 0
        ):
            counts[first] -= 1
            counts[first + 1] -= 1
            counts[first + 2] -= 1
            acc.append(Group("shuntsu", first, (first, first + 1, first + 2)))
            rec(rem_melds - 1)
            acc.pop()
            counts[first] += 1
            counts[first + 1] += 1
            counts[first + 2] += 1

    rec(needed)
    return results


def standard_decompositions(
    counts: Sequence[int], melds: Sequence[Meld]
) -> list[tuple[int, tuple[Group, ...], int]]:
    """返回 (雀头, 全部面子, 暗手面子数)。

    全部面子 = 暗手分解出的面子 + 副露转换出的面子。
    """
    needed = 4 - len(melds)
    if needed < 0 or sum(counts) != needed * 3 + 2:
        return []
    work = list(counts)
    open_groups = tuple(_as_group(m) for m in melds)
    results: list[tuple[int, tuple[Group, ...], int]] = []

    for pair in range(34):
        if work[pair] < 2:
            continue
        work[pair] -= 2
        for concealed in _enumerate_concealed_melds(work, needed):
            results.append((pair, concealed + open_groups, len(concealed)))
        work[pair] += 2
    return results


# ---------------------------------------------------------------------------
# 役与符
# ---------------------------------------------------------------------------


def _all_tile_list(counts: Sequence[int], melds: Sequence[Meld]) -> list[int]:
    tiles = tiles_from_counts(counts)
    for meld in melds:
        tiles.extend(meld.tiles)
    return tiles


def _is_chuuren(all_tiles: Sequence[int]) -> bool:
    if len(all_tiles) != 14:
        return False
    if any(tile >= 27 for tile in all_tiles):
        return False
    suits = {suit_of(tile) for tile in all_tiles}
    if len(suits) != 1:
        return False
    base = next(iter(suits)) * 9
    counts = Counter(tile - base for tile in all_tiles)
    if counts[0] < 3 or counts[8] < 3:
        return False
    return all(counts[i] >= 1 for i in range(1, 8))


def _flush_yaku(
    all_tiles: Sequence[int], is_closed: bool
) -> list[tuple[str, int]]:
    suits = {suit_of(tile) for tile in all_tiles}
    has_honor = 3 in suits
    number_suits = suits - {3}
    if len(number_suits) == 1 and (has_honor or len(suits) == 1):
        if has_honor:
            return [("混一色", 3 if is_closed else 2)]
        return [("清一色", 6 if is_closed else 5)]
    return []


def _value_pair_fu(pair: int, ctx: WinContext) -> int:
    fu = 0
    if is_dragon(pair):
        fu += 2
    if pair == ctx.round_wind:
        fu += 2
    if pair == ctx.seat_wind:
        fu += 2
    return fu


def _is_value_pair(pair: int, ctx: WinContext) -> bool:
    return pair in DRAGONS or pair == ctx.round_wind or pair == ctx.seat_wind


def _count_dora(all_tiles: Sequence[int], indicators: Sequence[int]) -> int:
    tiles = Counter(all_tiles)
    return sum(tiles[dora_next(indicator)] for indicator in indicators)


def _wait_type(group: Group, winning_tile: int) -> str:
    if group.kind == "shuntsu":
        rel = winning_tile - group.tile
        if rel == 1:
            return "kanchan"
        if rel == 0:
            return "penchan" if group.tile % 9 == 6 else "ryanmen"
        if rel == 2:
            return "penchan" if group.tile % 9 == 0 else "ryanmen"
        raise ValueError("和牌张不在顺子中")
    return "shanpon"


@dataclass(frozen=True)
class _Role:
    kind: str  # pair / shuntsu / koutsu
    wait: str
    group_index: int | None


def _winning_roles(
    pair: int, groups: tuple[Group, ...], concealed_count: int, winning_tile: int
) -> list[_Role]:
    roles: list[_Role] = []
    if pair == winning_tile:
        roles.append(_Role("pair", "tanki", None))
    for index in range(concealed_count):
        group = groups[index]
        if group.kind == "shuntsu":
            if group.tile <= winning_tile <= group.tile + 2:
                roles.append(_Role("shuntsu", _wait_type(group, winning_tile), index))
        elif group.tile == winning_tile:
            roles.append(_Role("koutsu", "shanpon", index))
    return roles


def _concealed_triplet_count(
    groups: tuple[Group, ...], role: _Role, tsumo: bool
) -> int:
    count = 0
    for index, group in enumerate(groups):
        if group.kind not in ("koutsu", "kantsu"):
            continue
        if group.open:
            continue
        # 荣和时，和牌张补成的那一组刻子按明刻处理。
        if not tsumo and role.kind == "koutsu" and role.group_index == index:
            continue
        count += 1
    return count


def _standard_yaku(
    pair: int,
    groups: tuple[Group, ...],
    role: _Role,
    ctx: WinContext,
    all_tiles: Sequence[int],
    melds: Sequence[Meld],
) -> tuple[list[tuple[str, int]], list[str]]:
    is_closed_hand = all(not g.open for g in groups)
    sequences = [g for g in groups if g.kind == "shuntsu"]
    triplets = [g for g in groups if g.kind in ("koutsu", "kantsu")]
    kans = [g for g in groups if g.kind == "kantsu"]
    seq_counts = Counter(g.tile for g in sequences)
    concealed_triplets = _concealed_triplet_count(groups, role, ctx.tsumo)

    yakuman: list[str] = []
    if all(is_honor(t) for t in all_tiles):
        yakuman.append("字一色")
    if all(is_terminal(t) for t in all_tiles):
        yakuman.append("清老头")
    if all(t in GREEN_TILES for t in all_tiles):
        yakuman.append("绿一色")

    triplet_tiles = {g.tile for g in triplets}
    if all(dragon in triplet_tiles for dragon in DRAGONS):
        yakuman.append("大三元")
    wind_triplets = {wind for wind in WINDS if wind in triplet_tiles}
    if len(wind_triplets) == 4:
        yakuman.append("大四喜")
    elif len(wind_triplets) == 3 and pair in WINDS and pair not in wind_triplets:
        yakuman.append("小四喜")

    if concealed_triplets == 4:
        yakuman.append("四暗刻")
    if len(kans) == 4:
        yakuman.append("四杠子")
    if len(melds) == 0 and _is_chuuren(all_tiles):
        yakuman.append("九莲宝灯")

    if yakuman:
        return [], yakuman

    yaku: list[tuple[str, int]] = []

    if is_closed_hand and ctx.riichi:
        yaku.append(("立直", 1))
        if ctx.ippatsu:
            yaku.append(("一发", 1))
    if ctx.tsumo and is_closed_hand:
        yaku.append(("门前清自摸和", 1))

    # 平和
    if (
        is_closed_hand
        and len(sequences) == 4
        and not _is_value_pair(pair, ctx)
        and role.kind == "shuntsu"
        and role.wait == "ryanmen"
    ):
        yaku.append(("平和", 1))

    # 一杯口 / 二杯口
    if is_closed_hand:
        pair_count = sum(c // 2 for c in seq_counts.values())
        if pair_count >= 2:
            yaku.append(("二杯口", 3))
        elif pair_count == 1:
            yaku.append(("一杯口", 1))

    # 断幺九
    if all(is_simple(t) for t in all_tiles):
        yaku.append(("断幺九", 1))

    # 役牌
    for group in triplets:
        if is_dragon(group.tile):
            yaku.append((f"役牌 {tile_name(group.tile)}", 1))
        else:
            if group.tile == ctx.round_wind:
                yaku.append((f"场风 {tile_name(group.tile)}", 1))
            if group.tile == ctx.seat_wind:
                yaku.append((f"自风 {tile_name(group.tile)}", 1))

    # 混全带幺九 / 纯全带幺九
    def group_has_yaochuu(g: Group) -> bool:
        if g.kind == "shuntsu":
            return g.tile % 9 in (0, 6)
        return is_terminal_or_honor(g.tile)

    def group_has_terminal(g: Group) -> bool:
        if g.kind == "shuntsu":
            return g.tile % 9 in (0, 6)
        return is_terminal(g.tile)

    if sequences:
        if all(group_has_terminal(g) for g in groups) and is_terminal(pair):
            yaku.append(("纯全带幺九", 3 if is_closed_hand else 2))
        elif all(group_has_yaochuu(g) for g in groups) and is_terminal_or_honor(pair):
            yaku.append(("混全带幺九", 2 if is_closed_hand else 1))

    # 三色同顺
    seq_starts = {(suit_of(g.tile), g.tile % 9) for g in sequences}
    if any(
        all((suit, start) in seq_starts for suit in range(3)) for start in range(7)
    ):
        yaku.append(("三色同顺", 2 if is_closed_hand else 1))

    # 一气通贯
    if any(
        all((suit, start) in seq_starts for start in (0, 3, 6))
        for suit in range(3)
    ):
        yaku.append(("一气通贯", 2 if is_closed_hand else 1))

    # 对对和
    if not sequences and len(triplets) == 4:
        yaku.append(("对对和", 2))

    # 三暗刻
    if concealed_triplets >= 3:
        yaku.append(("三暗刻", 2))

    # 三色同刻
    triplet_suit_ranks = {
        (suit_of(g.tile), g.tile % 9) for g in triplets if g.tile < 27
    }
    if any(
        all((suit, rank) in triplet_suit_ranks for suit in range(3))
        for rank in range(9)
    ):
        yaku.append(("三色同刻", 2))

    # 三杠子
    if len(kans) >= 3:
        yaku.append(("三杠子", 2))

    # 混老头
    if all(is_terminal_or_honor(t) for t in all_tiles):
        yaku.append(("混老头", 2))

    # 小三元
    dragon_triplets = {g.tile for g in triplets if is_dragon(g.tile)}
    if len(dragon_triplets) == 2 and is_dragon(pair) and pair not in dragon_triplets:
        yaku.append(("小三元", 2))

    # 混一色 / 清一色
    yaku.extend(_flush_yaku(all_tiles, is_closed_hand))

    return yaku, []


def _standard_fu(
    pair: int,
    groups: tuple[Group, ...],
    role: _Role,
    ctx: WinContext,
    yaku_names: set[str],
) -> int:
    is_closed_hand = all(not g.open for g in groups)
    fu = 20

    if not ctx.tsumo and is_closed_hand:
        fu += 10  # 门前清荣和
    if ctx.tsumo and not ("平和" in yaku_names and is_closed_hand):
        fu += 2

    fu += _value_pair_fu(pair, ctx)

    for index, group in enumerate(groups):
        if group.kind == "shuntsu":
            continue
        terminal = is_terminal_or_honor(group.tile)
        simple = is_simple(group.tile)
        # 荣和时补成刻子的那一组按明刻算。
        is_open = group.open or (
            not ctx.tsumo and role.kind == "koutsu" and role.group_index == index
        )
        if group.kind == "kantsu":
            if is_open:
                fu += 16 if terminal else 8
            else:
                fu += 32 if terminal else 16
        else:
            if is_open:
                fu += 4 if terminal else 2
            else:
                fu += 8 if terminal else 4
        # simple 仅用于说明；terminal 与 simple 之外的牌不存在。
        _ = simple

    if role.wait in ("kanchan", "penchan", "tanki"):
        fu += 2

    if "平和" in yaku_names and is_closed_hand and ctx.tsumo:
        return 20
    if not ctx.tsumo and fu < 30:
        fu = 30
    return ((fu + 9) // 10) * 10


def _score_points(
    han: int, fu: int, is_dealer: bool, tsumo: bool, yakuman_count: int = 0
) -> tuple[int, int, str]:
    """返回 (得点, 基本点, 满贯标签)。得点为四人麻将合计值。"""
    def ceil100(value: int) -> int:
        return ((value + 99) // 100) * 100

    if yakuman_count > 0:
        base = 8000 * yakuman_count
        limit = "役满" if yakuman_count == 1 else f"{yakuman_count}倍役满"
    elif han >= 13:
        base = 8000
        limit = "累计役满"
    elif han >= 11:
        base = 6000
        limit = "三倍满"
    elif han >= 8:
        base = 4000
        limit = "倍满"
    elif han >= 6:
        base = 3000
        limit = "跳满"
    elif han >= 5:
        base = 2000
        limit = "满贯"
    else:
        base = fu * (1 << (han + 2))
        if base >= 2000:
            base = 2000
            limit = "满贯"
        else:
            limit = ""

    if tsumo:
        if is_dealer:
            points = 3 * ceil100(base * 2)
        else:
            points = ceil100(base * 2) + 2 * ceil100(base)
    else:
        points = ceil100(base * 6) if is_dealer else ceil100(base * 4)

    return points, base, limit


def _make_result(
    *,
    yaku: list[tuple[str, int]],
    yakuman: list[str],
    fu: int,
    dora: int,
    ura: int,
    ctx: WinContext,
    winning_tile: int,
    wait: str,
    groups: tuple[Group, ...] = (),
    pair: int | None = None,
) -> WinResult:
    natural_yakuman = bool(yakuman)
    han = sum(h for _, h in yaku) + (0 if natural_yakuman else dora + ura)
    points, base, limit = _score_points(
        han,
        fu,
        ctx.is_dealer,
        ctx.tsumo,
        yakuman_count=len(yakuman),
    )
    return WinResult(
        yaku=tuple(yaku),
        yakuman=tuple(yakuman),
        han=han,
        fu=fu,
        dora=dora,
        ura=ura,
        points=points,
        base_points=base,
        limit=limit,
        winning_tile=winning_tile,
        wait=wait,
        groups=groups,
        pair=pair,
    )


def _evaluate_standard(
    counts: Sequence[int],
    melds: Sequence[Meld],
    winning_tile: int,
    ctx: WinContext,
) -> list[WinResult]:
    all_tiles = _all_tile_list(counts, melds)
    dora = _count_dora(all_tiles, ctx.dora_indicators)
    ura = _count_dora(all_tiles, ctx.ura_indicators) if ctx.riichi else 0
    results: list[WinResult] = []

    for pair, groups, concealed_count in standard_decompositions(counts, melds):
        for role in _winning_roles(pair, groups, concealed_count, winning_tile):
            yaku, yakuman = _standard_yaku(pair, groups, role, ctx, all_tiles, melds)
            if yakuman:
                results.append(
                    _make_result(
                        yaku=[],
                        yakuman=yakuman,
                        fu=0,
                        dora=dora,
                        ura=ura,
                        ctx=ctx,
                        winning_tile=winning_tile,
                        wait=role.wait,
                        groups=groups,
                        pair=pair,
                    )
                )
                continue
            if not yaku:
                continue
            yaku_names = {name for name, _ in yaku}
            fu = _standard_fu(pair, groups, role, ctx, yaku_names)
            results.append(
                _make_result(
                    yaku=yaku,
                    yakuman=[],
                    fu=fu,
                    dora=dora,
                    ura=ura,
                    ctx=ctx,
                    winning_tile=winning_tile,
                    wait=role.wait,
                    groups=groups,
                    pair=pair,
                )
            )
    return results


def _evaluate_chiitoitsu(
    counts: Sequence[int],
    melds: Sequence[Meld],
    winning_tile: int,
    ctx: WinContext,
) -> list[WinResult]:
    if melds or not is_chiitoitsu(counts):
        return []
    all_tiles = tiles_from_counts(counts)
    dora = _count_dora(all_tiles, ctx.dora_indicators)
    ura = _count_dora(all_tiles, ctx.ura_indicators) if ctx.riichi else 0

    yakuman: list[str] = []
    if all(is_honor(t) for t in all_tiles):
        yakuman.append("字一色")
    if all(t in GREEN_TILES for t in all_tiles):
        yakuman.append("绿一色")

    if yakuman:
        return [
            _make_result(
                yaku=[],
                yakuman=yakuman,
                fu=0,
                dora=dora,
                ura=ura,
                ctx=ctx,
                winning_tile=winning_tile,
                wait="tanki",
            )
        ]

    yaku: list[tuple[str, int]] = [("七对子", 2)]
    if ctx.riichi:
        yaku.append(("立直", 1))
        if ctx.ippatsu:
            yaku.append(("一发", 1))
    if ctx.tsumo:
        yaku.append(("门前清自摸和", 1))
    if all(is_simple(t) for t in all_tiles):
        yaku.append(("断幺九", 1))
    if all(is_terminal_or_honor(t) for t in all_tiles):
        yaku.append(("混老头", 2))
    yaku.extend(_flush_yaku(all_tiles, True))

    return [
        _make_result(
            yaku=yaku,
            yakuman=[],
            fu=25,
            dora=dora,
            ura=ura,
            ctx=ctx,
            winning_tile=winning_tile,
            wait="tanki",
        )
    ]


def _evaluate_kokushi(
    counts: Sequence[int],
    melds: Sequence[Meld],
    winning_tile: int,
    ctx: WinContext,
) -> list[WinResult]:
    if melds or not is_kokushi(counts):
        return []
    return [
        _make_result(
            yaku=[],
            yakuman=["国士无双"],
            fu=0,
            dora=0,
            ura=0,
            ctx=ctx,
            winning_tile=winning_tile,
            wait="tanki",
        )
    ]


def evaluate_win(
    counts: Sequence[int],
    melds: Sequence[Meld],
    winning_tile: int,
    ctx: WinContext | None = None,
) -> WinResult | None:
    """判断是否和牌，并返回最佳解释；没有役则返回 None。

    counts 是包含和牌张的暗手牌计数；melds 是副露。
    """
    ctx = ctx or WinContext()
    if len(counts) != 34:
        raise ValueError("counts 长度必须为 34")
    needed_total = 3 * (4 - len(melds)) + 2
    if sum(counts) != needed_total:
        return None
    if any(c < 0 for c in counts):
        return None

    candidates: list[WinResult] = []
    if len(melds) == 0:
        candidates.extend(_evaluate_kokushi(counts, melds, winning_tile, ctx))
        candidates.extend(_evaluate_chiitoitsu(counts, melds, winning_tile, ctx))
    candidates.extend(_evaluate_standard(counts, melds, winning_tile, ctx))
    if not candidates:
        return None
    # 得点优先；同点取番/符更大者，保证结果可复现。
    candidates.sort(
        key=lambda r: (r.points, r.yakuman_count, r.han, r.fu), reverse=True
    )
    return candidates[0]


def normalized_waits(
    counts: Sequence[int],
    melds: Sequence[Meld],
    ctx: WinContext,
) -> list[int]:
    """听牌张：补一张后能形成有役的和牌。"""
    work = list(counts)
    waits: list[int] = []
    for tile in ALL_TILES:
        work[tile] += 1
        if evaluate_win(work, melds, tile, ctx) is not None:
            waits.append(tile)
        work[tile] -= 1
    return waits


def sort_tiles(tiles: Iterable[int]) -> list[int]:
    return sorted(tiles)


def tile_label_list(tiles: Iterable[int]) -> str:
    return " ".join(str(t) for t in tiles)


# 便于调试/测试的简写
__all__ = [
    "Meld",
    "Group",
    "WinContext",
    "WinResult",
    "count_tiles",
    "tiles_from_counts",
    "is_closed",
    "is_standard_agari",
    "is_chiitoitsu",
    "is_kokushi",
    "is_agari",
    "structural_waits",
    "standard_decompositions",
    "evaluate_win",
    "normalized_waits",
    "sort_tiles",
    "tile_label_list",
]
