"""双人麻将 A/B 阶段牌局引擎。

引擎不依赖 Tkinter，负责：
  * 136 张牌山、王牌区、配牌与摸牌
  * A 阶段的摸打、鸣牌、立直/听牌宣言
  * B 阶段的 2 牌猜测、5 次摸牌、暗杠、放弃和牌
  * 8 局制、亲家轮换、积棒、供托、累计得分
  * 按当前视角生成裁剪后的显示数据

本模块只暴露操作方法和 ``get_view()``，界面不直接修改状态。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any, Iterable, Sequence

from .mahjong import (
    Meld,
    WinContext,
    WinResult,
    count_tiles,
    evaluate_win,
    is_closed,
    normalized_waits,
    structural_waits,
)
from .tiles import (
    EAST,
    ROUND_WIND,
    WEST,
    tile_name,
)

TOTAL_HANDS = 8
INITIAL_RIICHI_STICKS = 10
HONBA_POINTS = 300
KYOTAKU_POINTS = 1000
STAGE_A_TURNS = 18
MAX_KANS = 4


class EngineError(Exception):
    """玩家操作不合法时抛出，消息可直接显示给玩家。"""


@dataclass
class Discard:
    tile: int
    hidden: bool = False
    tsumogiri: bool = False
    riichi: bool = False
    declaration: str | None = None  # riichi / tenpai：该弃牌是听牌宣言牌


@dataclass
class PlayerState:
    name: str
    hand: list[int] = field(default_factory=list)
    melds: list[Meld] = field(default_factory=list)
    discards: list[Discard] = field(default_factory=list)
    # 完整弃牌历史：被吃/碰/杠鸣走的牌从牌河移除，但仍计入振听。
    discard_history: list[int] = field(default_factory=list)
    temp_furiten: bool = False
    riichi: bool = False
    declared: str | None = None
    last_drawn: int | None = None


@dataclass(frozen=True)
class _Deal:
    wall: list[int]
    dora_indicators: tuple[int, ...]
    ura_indicators: tuple[int, ...]
    rinshan: list[int]


class Game:
    def __init__(
        self,
        names: Sequence[str] = ("玩家一", "玩家二"),
        *,
        seed: int | None = None,
        initial_dealer: int | None = None,
        total_hands: int = TOTAL_HANDS,
    ) -> None:
        if len(names) != 2:
            raise ValueError("需要两个玩家名字")
        self.names = [names[0] or "玩家一", names[1] or "玩家二"]
        self.total_hands = total_hands
        self.rng = random.Random(seed)

        self.scores = [0, 0]
        self.riichi_sticks = [INITIAL_RIICHI_STICKS, INITIAL_RIICHI_STICKS]
        self.kyotaku = 0
        self.honba = 0
        self.hand_no = 1
        if initial_dealer is None:
            initial_dealer = self.rng.randrange(2)
        self.dealer = initial_dealer
        self.match_over = False
        self.match_result: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None

        # 牌局进行中状态
        self.players: list[PlayerState] = []
        self.wall: list[int] = []
        self.dora_indicators: tuple[int, ...] = ()
        self.ura_indicators: tuple[int, ...] = ()
        self.rinshan: list[int] = []
        self.dead_reserve: list[int] = []
        self.kan_count = 0
        self.stage = "A"  # A / B
        self.stage_a_discards = [0, 0]
        self.turn = self.dealer
        self.declaration: dict[str, Any] | None = None
        self.b: dict[str, Any] | None = None
        self.last_discard: dict[str, Any] | None = None
        self.pending: dict[str, Any] = {}
        self.viewer = -1
        self.handoff = True

        self.stats: dict[str, list[int]] = {
            "wins": [0, 0],
            "tsumo": [0, 0],
            "ron": [0, 0],
            "riichi": [0, 0],
            "declarations": [0, 0],
            "b_guards": [0, 0],
            "b_wins": [0, 0],
            "b_guesses": [0, 0],
        }

        self._start_hand()

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------

    def _seat_wind(self, player: int) -> int:
        return EAST if player == self.dealer else WEST

    def _active_dora(self) -> tuple[int, ...]:
        return tuple(self.dora_indicators[: 1 + self.kan_count])

    def _active_ura(self) -> tuple[int, ...]:
        return tuple(self.ura_indicators[: 1 + self.kan_count])

    def _ctx(
        self,
        player: int,
        *,
        tsumo: bool,
        riichi: bool = False,
        ippatsu: bool = False,
    ) -> WinContext:
        return WinContext(
            tsumo=tsumo,
            riichi=riichi,
            ippatsu=ippatsu,
            seat_wind=self._seat_wind(player),
            round_wind=ROUND_WIND,
            dora_indicators=self._active_dora(),
            ura_indicators=self._active_ura() if riichi else (),
        )

    def _closed(self, player: int) -> bool:
        return is_closed(self.players[player].melds)

    def _remove_from_hand(self, player: int, tile: int, amount: int = 1) -> None:
        hand = self.players[player].hand
        for _ in range(amount):
            try:
                hand.remove(tile)
            except ValueError as exc:
                raise EngineError(f"手牌里没有足够的{tile_name(tile)}") from exc
        hand.sort()

    def _add_to_hand(self, player: int, tile: int) -> None:
        self.players[player].hand.append(tile)
        self.players[player].hand.sort()

    def _take_last_discard(self, player: int, tile: int) -> None:
        discards = self.players[player].discards
        if not discards or discards[-1].tile != tile:
            raise EngineError("找不到刚刚打出的牌")
        discards.pop()

    def _discard_tile_set(self, player: int) -> set[int]:
        p = self.players[player]
        return {d.tile for d in p.discards} | set(p.discard_history)

    # ------------------------------------------------------------------
    # 一局开始
    # ------------------------------------------------------------------

    def _deal(self) -> _Deal:
        deck = [tile for tile in range(34) for _ in range(4)]
        self.rng.shuffle(deck)
        dead = deck[:14]
        wall = deck[14:]
        return _Deal(
            wall=wall,
            dora_indicators=tuple(dead[:5]),
            ura_indicators=tuple(dead[5:10]),
            rinshan=list(dead[10:14]),
        )

    def _start_hand(self) -> None:
        self.stage = "A"
        self.result = None
        self.declaration = None
        self.b = None
        self.last_discard = None
        self.kan_count = 0
        self.stage_a_discards = [0, 0]
        self.turn = self.dealer
        self.players = [PlayerState(self.names[i]) for i in range(2)]

        deal = self._deal()
        self.wall = deal.wall
        self.dora_indicators = deal.dora_indicators
        self.ura_indicators = deal.ura_indicators
        self.rinshan = deal.rinshan
        self.dead_reserve = []

        # 两人各 13 张，亲家先摸第一张。
        for _ in range(13):
            for player in self.players:
                player.hand.append(self.wall.pop())
        for player in self.players:
            player.hand.sort()

        self._start_turn(self.dealer, draw=True, force_handoff=True)

    # ------------------------------------------------------------------
    # 视角与进入状态
    # ------------------------------------------------------------------

    def _enter(
        self,
        pending: dict[str, Any],
        viewer: int,
        *,
        handoff: bool | None = None,
    ) -> None:
        if handoff is None:
            handoff = viewer != self.viewer
        self.viewer = viewer
        self.pending = pending
        self.handoff = handoff

    def confirm_handoff(self) -> None:
        self.handoff = False

    # ------------------------------------------------------------------
    # 摸牌与回合
    # ------------------------------------------------------------------

    def _draw_normal(self, player: int) -> int | None:
        if not self.wall:
            return None
        tile = self.wall.pop()
        self._add_to_hand(player, tile)
        self.players[player].last_drawn = tile
        return tile

    def _kan_draw(self, player: int) -> int:
        """处理一次杠后的岭上牌；调用者已完成面子替换/添加。"""
        if self.kan_count >= MAX_KANS:
            raise EngineError("本局杠次数已达上限")
        if not self.rinshan:
            raise EngineError("没有岭上牌了")
        self.kan_count += 1
        if self.wall:
            # 每次杠从牌山末尾移一张补充进王牌区，模拟正常牌山消耗。
            self.dead_reserve.append(self.wall.pop())
        tile = self.rinshan.pop()
        self._add_to_hand(player, tile)
        self.players[player].last_drawn = tile
        return tile

    def _start_turn(
        self,
        player: int,
        *,
        draw: bool = True,
        force_handoff: bool | None = None,
    ) -> None:
        self.turn = player
        if draw:
            tile = self._draw_normal(player)
            if tile is None:
                self._finish_draw("荒牌")
                return
            self.players[player].temp_furiten = False
        self._enter(
            {"type": "turn", "player": player},
            player,
            handoff=force_handoff,
        )

    # ------------------------------------------------------------------
    # A 阶段：立直/听牌宣言
    # ------------------------------------------------------------------

    def _declaration_status(self, player: int, tile: int) -> dict[str, Any]:
        p = self.players[player]
        if tile not in p.hand:
            raise EngineError("手牌里没有这张牌")
        after = list(p.hand)
        after.remove(tile)
        counts = count_tiles(after)
        waits = normalized_waits(counts, p.melds, self._ctx(player, tsumo=True))
        # 振听按“牌形上的全部听牌张”判断，不只按有役的张。
        furiten_waits = structural_waits(counts, len(p.melds))
        furiten_tiles = self._discard_tile_set(player) | {tile}
        permanent_furiten = bool(set(furiten_waits) & furiten_tiles)

        tenpai_reason = ""
        if not waits:
            if structural_waits(counts, len(p.melds)):
                tenpai_reason = "牌形虽听牌，但没有有役的和牌张"
            else:
                tenpai_reason = "打出后不是听牌"
        elif p.temp_furiten:
            tenpai_reason = "振听中，不可宣言"
        elif permanent_furiten:
            tenpai_reason = "听牌张中已有自己的弃牌，振听中"

        can_tenpai = not tenpai_reason

        riichi_reason = ""
        if not can_tenpai:
            riichi_reason = tenpai_reason
        elif not self._closed(player):
            riichi_reason = "副露后不可立直"
        elif self.riichi_sticks[player] <= 0:
            riichi_reason = "立直棒已用完"
        can_riichi = not riichi_reason

        return {
            "tile": tile,
            "waits": waits,
            "structural_waits": furiten_waits,
            "can_tenpai": can_tenpai,
            "can_riichi": can_riichi,
            "tenpai_reason": tenpai_reason,
            "riichi_reason": riichi_reason,
        }

    def preview_discard(self, tile: int) -> dict[str, Any]:
        """给界面用：检查选中的弃牌可否宣言；保持状态不变。"""
        if self.pending.get("type") != "turn":
            raise EngineError("当前不可弃牌")
        return self._declaration_status(self.pending["player"], tile)

    # ------------------------------------------------------------------
    # A 阶段：弃牌与响应
    # ------------------------------------------------------------------

    def _chi_pairs(self, player: int, tile: int) -> list[tuple[int, int]]:
        if tile >= 27:
            return []
        counts = count_tiles(self.players[player].hand)
        base = tile // 9 * 9
        rel = tile % 9
        result: list[tuple[int, int]] = []
        for start in range(max(0, rel - 2), min(6, rel) + 1):
            seq = (base + start, base + start + 1, base + start + 2)
            if tile not in seq:
                continue
            others = tuple(x for x in seq if x != tile)
            need: dict[int, int] = {}
            for x in others:
                need[x] = need.get(x, 0) + 1
            if all(counts[x] >= n for x, n in need.items()):
                pair = (others[0], others[1])
                if pair not in result:
                    result.append(pair)
        return result

    def _can_ron(self, player: int, tile: int) -> bool:
        p = self.players[player]
        if p.temp_furiten:
            return False
        counts = count_tiles(p.hand)
        waits = normalized_waits(counts, p.melds, self._ctx(player, tsumo=False))
        if tile not in waits:
            return False
        # 自己的牌河里有任意一张牌形听牌张，即振听（不局限于有役的张）。
        structural = structural_waits(counts, len(p.melds))
        if set(structural) & self._discard_tile_set(player):
            return False
        return True

    def _response_options(self, player: int, tile: int) -> dict[str, Any]:
        counts = count_tiles(self.players[player].hand)
        options: dict[str, Any] = {
            "ron": self._can_ron(player, tile),
            "pon": counts[tile] >= 2,
            "chi": self._chi_pairs(player, tile),
            "kan": counts[tile] >= 3
            and self.kan_count < MAX_KANS
            and bool(self.rinshan),
        }
        return options

    @staticmethod
    def _has_options(options: dict[str, Any]) -> bool:
        return bool(
            options.get("ron")
            or options.get("pon")
            or options.get("chi")
            or options.get("kan")
        )

    def discard(
        self,
        tile: int,
        declare: str | None = None,
        *,
        tsumogiri: bool | None = None,
    ) -> None:
        pending = self.pending
        if pending.get("type") != "turn":
            raise EngineError("现在不可弃牌")
        player = pending["player"]
        p = self.players[player]
        if tile not in p.hand:
            raise EngineError("手牌里没有这张牌")

        # 摸切/手切：与刚摸到的牌同种时允许选择；否则自动判定。
        matches_drawn = p.last_drawn is not None and tile == p.last_drawn
        if tsumogiri is None:
            tsumogiri_flag = matches_drawn
        else:
            tsumogiri_flag = bool(tsumogiri)
            if tsumogiri_flag and not matches_drawn:
                raise EngineError("这张牌不是刚摸到的牌，不可标记为摸切")
            if not tsumogiri_flag and matches_drawn and p.hand.count(tile) < 2:
                raise EngineError("手里没有另一张相同的牌，不可选择手切")

        declaration: dict[str, Any] | None = None
        if declare is not None:
            if declare not in ("riichi", "tenpai"):
                raise EngineError("未知的宣言类型")
            status = self._declaration_status(player, tile)
            if declare == "riichi":
                if not status["can_riichi"]:
                    raise EngineError(status["riichi_reason"] or "现在不可立直")
            elif not status["can_tenpai"]:
                raise EngineError(status["tenpai_reason"] or "现在不可宣言听牌")
            declaration = {
                "attacker": player,
                "type": declare,
                "waits": status["waits"],
                "structural_waits": list(status["structural_waits"]),
            }

        self._remove_from_hand(player, tile, 1)
        p.last_drawn = None
        riichi_declaration = declare == "riichi"
        p.discards.append(
            Discard(
                tile,
                False,
                tsumogiri_flag,
                riichi=riichi_declaration,
                declaration=declare,
            )
        )
        p.discard_history.append(tile)
        self.stage_a_discards[player] += 1
        self.last_discard = {
            "player": player,
            "tile": tile,
            "hidden": False,
            "tsumogiri": tsumogiri_flag,
            "riichi": riichi_declaration,
            "declaration": declare,
        }

        responder = 1 - player
        options = self._response_options(responder, tile)
        if declaration is not None:
            # 宣言牌只允许荣和响应；吃、碰、杠全部取消。
            # 不能荣和时下方会直接进入 B 阶段。
            options = {
                "ron": bool(options.get("ron")),
                "pon": False,
                "chi": [],
                "kan": False,
            }

        if self._has_options(options):
            self._enter(
                {
                    "type": "response",
                    "player": responder,
                    "from": player,
                    "tile": tile,
                    "options": options,
                    "declaration": declaration,
                    "declaration_type": declaration["type"] if declaration else None,
                },
                responder,
            )
            return

        if declaration is not None:
            self._start_b(declaration)
            return

        if all(n >= STAGE_A_TURNS for n in self.stage_a_discards):
            self._finish_draw("十八巡")
            return

        self._start_turn(responder, draw=True)

    def _cancel_declaration(self) -> None:
        self.declaration = None

    def _remove_response_discard(self, pending: dict[str, Any]) -> None:
        self._take_last_discard(pending["from"], pending["tile"])
        self.last_discard = None

    def respond(self, action: str, chi: tuple[int, int] | None = None) -> None:
        pending = self.pending
        if pending.get("type") != "response":
            raise EngineError("现在没有可响应的牌")
        options = pending["options"]
        responder = pending["player"]
        discarder = pending["from"]
        tile = pending["tile"]
        declaration = pending.get("declaration")

        if action not in ("skip", "ron", "pon", "chi", "kan"):
            raise EngineError("未知的响应")

        if action == "skip":
            if options.get("ron"):
                self.players[responder].temp_furiten = True
            if declaration is not None:
                self._start_b(declaration)
            elif all(n >= STAGE_A_TURNS for n in self.stage_a_discards):
                self._finish_draw("十八巡")
            else:
                self._start_turn(responder, draw=True)
            return

        if action == "ron":
            if not options.get("ron"):
                raise EngineError("现在不可荣和")
            p = self.players[responder]
            counts = count_tiles(p.hand)
            counts[tile] += 1
            win = evaluate_win(
                counts,
                p.melds,
                tile,
                self._ctx(responder, tsumo=False),
            )
            if win is None:
                raise EngineError("这手牌不可荣和")
            self._remove_response_discard(pending)
            self._add_to_hand(responder, tile)
            p.last_drawn = None
            self._cancel_declaration()
            self._finish_win(
                winner=responder,
                tsumo=False,
                winning_tile=tile,
                from_player=discarder,
                win=win,
            )
            return

        if action == "pon":
            if not options.get("pon"):
                raise EngineError("不可碰这张牌")
            self._remove_response_discard(pending)
            self._remove_from_hand(responder, tile, 2)
            self.players[responder].melds.append(
                Meld("pon", (tile, tile, tile), called_tile=tile)
            )
            if options.get("ron"):
                self.players[responder].temp_furiten = True
            self._cancel_declaration()
            self._start_call_turn(responder)
            return

        if action == "chi":
            if not options.get("chi"):
                raise EngineError("不可吃这张牌")
            if chi is None or tuple(chi) not in [tuple(x) for x in options["chi"]]:
                raise EngineError("请选择要吃的组合")
            self._remove_response_discard(pending)
            first, second = chi
            self._remove_from_hand(responder, first, 1)
            self._remove_from_hand(responder, second, 1)
            tiles = tuple(sorted((tile, first, second)))
            self.players[responder].melds.append(
                Meld("chi", tiles, called_tile=tile)
            )
            if options.get("ron"):
                self.players[responder].temp_furiten = True
            self._cancel_declaration()
            self._start_call_turn(responder)
            return

        # action == "kan"
        if not options.get("kan"):
            raise EngineError("不可杠这张牌")
        if self.kan_count >= MAX_KANS or not self.rinshan:
            raise EngineError("本局不可再杠")
        self._remove_response_discard(pending)
        self._remove_from_hand(responder, tile, 3)
        self.players[responder].melds.append(
            Meld("kan", (tile, tile, tile, tile), called_tile=tile)
        )
        had_ron = bool(options.get("ron"))
        self._cancel_declaration()
        self._kan_draw(responder)
        if had_ron:
            self.players[responder].temp_furiten = False
        self._start_call_turn(responder, drew=True)

    def _start_call_turn(self, player: int, *, drew: bool = False) -> None:
        self.turn = player
        self._enter(
            {"type": "turn", "player": player},
            player,
            handoff=False,
        )

    # ------------------------------------------------------------------
    # A 阶段：自摸、杠
    # ------------------------------------------------------------------

    def _turn_win(self, player: int) -> WinResult | None:
        p = self.players[player]
        if p.last_drawn is None:
            return None
        counts = count_tiles(p.hand)
        return evaluate_win(
            counts,
            p.melds,
            p.last_drawn,
            self._ctx(player, tsumo=True),
        )

    def _a_ankan_tiles(self, player: int) -> list[int]:
        p = self.players[player]
        if p.last_drawn is None or self.kan_count >= MAX_KANS or not self.rinshan:
            return []
        counts = count_tiles(p.hand)
        return [tile for tile, n in enumerate(counts) if n >= 4]

    def _a_kakan_tiles(self, player: int) -> list[int]:
        p = self.players[player]
        if p.last_drawn is None or self.kan_count >= MAX_KANS or not self.rinshan:
            return []
        counts = count_tiles(p.hand)
        result: list[int] = []
        for meld in p.melds:
            if meld.kind == "pon" and counts[meld.tiles[0]] >= 1:
                if meld.tiles[0] not in result:
                    result.append(meld.tiles[0])
        return result

    def tsumo(self) -> None:
        pending = self.pending
        if pending.get("type") != "turn":
            raise EngineError("现在不可自摸")
        player = pending["player"]
        win = self._turn_win(player)
        if win is None:
            raise EngineError("这手牌不可自摸和牌")
        tile = self.players[player].last_drawn
        assert tile is not None
        self._finish_win(
            winner=player,
            tsumo=True,
            winning_tile=tile,
            from_player=None,
            win=win,
        )

    def ankan(self, tile: int) -> None:
        pending = self.pending
        if pending.get("type") != "turn":
            raise EngineError("现在不可暗杠")
        player = pending["player"]
        if tile not in self._a_ankan_tiles(player):
            raise EngineError("现在不可暗杠这张牌")
        self._remove_from_hand(player, tile, 4)
        self.players[player].melds.append(Meld("ankan", (tile, tile, tile, tile)))
        self._kan_draw(player)
        self._enter({"type": "turn", "player": player}, player, handoff=False)

    def kakan(self, tile: int) -> None:
        pending = self.pending
        if pending.get("type") != "turn":
            raise EngineError("现在不可加杠")
        player = pending["player"]
        if tile not in self._a_kakan_tiles(player):
            raise EngineError("现在不可加杠这张牌")
        p = self.players[player]
        meld_index = next(
            i
            for i, m in enumerate(p.melds)
            if m.kind == "pon" and m.tiles[0] == tile
        )
        self._remove_from_hand(player, tile, 1)
        p.melds[meld_index] = Meld(
            "kakan", (tile, tile, tile, tile), called_tile=tile
        )
        self._kan_draw(player)
        self._enter({"type": "turn", "player": player}, player, handoff=False)

    # ------------------------------------------------------------------
    # B 阶段
    # ------------------------------------------------------------------

    def _start_b(self, declaration: dict[str, Any]) -> None:
        attacker = declaration["attacker"]
        defender = 1 - attacker
        self.stage = "B"
        self.declaration = declaration
        p = self.players[attacker]
        p.declared = declaration["type"]
        p.riichi = declaration["type"] == "riichi"
        if p.riichi:
            if self.riichi_sticks[attacker] <= 0:
                raise EngineError("立直棒不足")
            self.riichi_sticks[attacker] -= 1
            self.kyotaku += 1
        self.turn = attacker
        self.b = {
            "attacker": attacker,
            "defender": defender,
            "waits": list(declaration.get("structural_waits", declaration["waits"])),
            "batch_index": 0,
            "batch_draws": 0,
            "round_guesses": [],
            "wrong_guesses": 0,
            "guess_count": 0,
            "ippatsu": p.riichi,
            "ankan_occurred": False,
            "last_guess": None,
            "guesses": [],
        }
        self.stats["declarations"][attacker] += 1
        if p.riichi:
            self.stats["riichi"][attacker] += 1
        self._enter(
            {"type": "b_guess", "player": defender},
            defender,
        )

    def _b_ippatsu(self) -> bool:
        b = self.b
        return bool(b and b["ippatsu"])

    def _b_win(self, player: int) -> WinResult | None:
        b = self.b
        if b is None:
            return None
        p = self.players[player]
        if p.last_drawn is None:
            return None
        counts = count_tiles(p.hand)
        return evaluate_win(
            counts,
            p.melds,
            p.last_drawn,
            self._ctx(
                player,
                tsumo=True,
                riichi=p.riichi,
                ippatsu=self._b_ippatsu(),
            ),
        )

    def _b_ankan_legal(self, player: int, tile: int) -> bool:
        b = self.b
        if b is None:
            return False
        p = self.players[player]
        if p.last_drawn != tile:
            return False
        if self.kan_count >= MAX_KANS or not self.rinshan:
            return False
        counts = count_tiles(p.hand)
        if counts[tile] < 4:
            return False
        before_counts = list(counts)
        before_counts[tile] -= 1
        before_waits = set(structural_waits(before_counts, len(p.melds)))
        after_counts = list(counts)
        after_counts[tile] -= 4
        after_waits = set(structural_waits(after_counts, len(p.melds) + 1))
        return bool(before_waits) and before_waits == after_waits

    def _b_draw_actions(self, player: int) -> dict[str, Any]:
        p = self.players[player]
        win = self._b_win(player)
        ankan = []
        if p.last_drawn is not None and self._b_ankan_legal(player, p.last_drawn):
            ankan.append(p.last_drawn)
        b = self.b or {}
        return {
            "tsumo": win,
            "ankan": ankan,
            "batch_draws": b.get("batch_draws", 0),
            "batch_draws_left": max(0, 5 - b.get("batch_draws", 0)),
        }

    def _b_next_draw(self, *, handoff: bool | None = None) -> None:
        b = self.b
        if b is None:
            return
        if not self.wall:
            self._finish_draw("荒牌")
            return
        if b["batch_draws"] >= 5:
            b["batch_draws"] = 0
            b["batch_index"] += 1
            b["round_guesses"] = []
            b["ippatsu"] = False
            self._enter(
                {"type": "b_guess", "player": b["defender"]},
                b["defender"],
                handoff=handoff if handoff is not None else True,
            )
            return
        attacker = b["attacker"]
        tile = self._draw_normal(attacker)
        if tile is None:
            self._finish_draw("荒牌")
            return
        b["batch_draws"] += 1
        self.turn = attacker
        self._enter(
            {"type": "b_draw", "player": attacker},
            attacker,
            handoff=handoff if handoff is not None else False,
        )

    def _b_continue(self) -> None:
        b = self.b
        if b is None:
            return
        if not self.wall:
            self._finish_draw("荒牌")
            return
        if b["batch_draws"] >= 5:
            b["batch_draws"] = 0
            b["batch_index"] += 1
            b["round_guesses"] = []
            b["ippatsu"] = False
            self._enter(
                {"type": "b_guess", "player": b["defender"]},
                b["defender"],
            )
            return
        self._b_next_draw(handoff=False)

    def submit_guess(self, tile: int) -> None:
        pending = self.pending
        if pending.get("type") != "b_guess" or self.b is None:
            raise EngineError("现在不是猜牌阶段")
        if not isinstance(tile, int) or isinstance(tile, bool) or not 0 <= tile < 34:
            raise EngineError("每次请提交一张牌")
        b = self.b
        round_guesses: list[int] = b["round_guesses"]
        if len(round_guesses) >= 2:
            raise EngineError("本轮猜牌已提交两次")
        if tile in b["guesses"]:
            raise EngineError("这张牌本阶段已经猜过，不可重复猜")

        defender = b["defender"]
        round_guesses.append(tile)
        b["guess_count"] += 1
        b["last_guess"] = tile
        b["guesses"].append(tile)
        self.stats["b_guesses"][defender] += 1

        if tile in b["waits"]:
            self.stats["b_guards"][defender] += 1
            self._finish_b_guard([tile])
            return

        b["wrong_guesses"] += 1
        if len(round_guesses) == 1:
            # 第一次未中：保持猜牌状态，由守方继续提交第二张。
            return
        self._b_next_draw(handoff=True)

    def b_discard_drawn(self) -> None:
        pending = self.pending
        if pending.get("type") != "b_draw" or self.b is None:
            raise EngineError("现在不可摸切")
        b = self.b
        player = b["attacker"]
        p = self.players[player]
        tile = p.last_drawn
        if tile is None:
            raise EngineError("没有刚摸到的牌")
        win = self._b_win(player)
        hidden = win is not None
        self._remove_from_hand(player, tile, 1)
        p.last_drawn = None
        p.discards.append(Discard(tile, hidden, True))
        p.discard_history.append(tile)
        self.last_discard = {
            "player": player,
            "tile": tile,
            "hidden": hidden,
            "tsumogiri": True,
            "riichi": False,
            "declaration": None,
        }
        self._b_continue()

    def b_tsumo(self) -> None:
        pending = self.pending
        if pending.get("type") != "b_draw" or self.b is None:
            raise EngineError("现在不可自摸")
        attacker = self.b["attacker"]
        win = self._b_win(attacker)
        if win is None:
            raise EngineError("这手牌不可和牌")
        tile = self.players[attacker].last_drawn
        if tile is None:
            raise EngineError("没有刚摸到的牌")
        self.stats["b_wins"][attacker] += 1
        self._finish_win(
            winner=attacker,
            tsumo=True,
            winning_tile=tile,
            from_player=None,
            win=win,
        )

    def b_ankan(self, tile: int) -> None:
        pending = self.pending
        if pending.get("type") != "b_draw" or self.b is None:
            raise EngineError("现在不可暗杠")
        attacker = self.b["attacker"]
        if not self._b_ankan_legal(attacker, tile):
            raise EngineError("这手牌现在不可暗杠（必须保持听牌形不变）")
        p = self.players[attacker]
        self._remove_from_hand(attacker, tile, 4)
        p.melds.append(Meld("ankan", (tile, tile, tile, tile)))
        self._kan_draw(attacker)
        self.b["ippatsu"] = False
        self.b["ankan_occurred"] = True
        self._enter({"type": "b_draw", "player": attacker}, attacker, handoff=False)

    # ------------------------------------------------------------------
    # 结算
    # ------------------------------------------------------------------

    def _revealed_snapshot(self, players: Sequence[int]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for i in players:
            p = self.players[i]
            result.append(
                {
                    "player": i,
                    "name": p.name,
                    "hand": list(p.hand),
                    "melds": list(p.melds),
                    "discards": [d.tile for d in p.discards],
                }
            )
        return result

    def _b_public_info(self) -> dict[str, Any]:
        if self.b is None:
            return {}
        return {
            "attacker": self.b["attacker"],
            "defender": self.b["defender"],
            "waits": list(self.b["waits"]),
            "batch_index": self.b["batch_index"],
            "batch_draws": self.b["batch_draws"],
            "wrong_guesses": self.b["wrong_guesses"],
            "guess_count": self.b["guess_count"],
            "last_guess": self.b["last_guess"],
        }

    def _finish_win(
        self,
        *,
        winner: int,
        tsumo: bool,
        winning_tile: int,
        from_player: int | None,
        win: WinResult,
    ) -> None:
        hand_points = win.points
        honba_before = self.honba
        kyotaku_before = self.kyotaku
        total_awarded = (
            hand_points
            + honba_before * HONBA_POINTS
            + kyotaku_before * KYOTAKU_POINTS
        )
        self.scores[winner] += total_awarded
        self.honba = 0
        self.kyotaku = 0

        if tsumo:
            self.stats["tsumo"][winner] += 1
        else:
            self.stats["ron"][winner] += 1
        self.stats["wins"][winner] += 1

        next_dealer = self.dealer if winner == self.dealer else winner
        revealed = [winner]
        b_info = self._b_public_info()
        winner_riichi = self.players[winner].riichi
        self.result = {
            "kind": "win",
            "winner": winner,
            "tsumo": tsumo,
            "from_player": from_player,
            "winning_tile": winning_tile,
            "win": win,
            "ura_indicators": list(self._active_ura()) if winner_riichi else [],
            "hand_points": hand_points,
            "honba_before": honba_before,
            "kyotaku_before": kyotaku_before,
            "total_awarded": total_awarded,
            "b_phase": self.stage == "B",
            "b": b_info,
            "hand_no": self.hand_no,
            "dealer": self.dealer,
            "next_dealer": next_dealer,
            "last_hand": self.hand_no >= self.total_hands,
            "revealed": revealed,
            "revealed_hands": self._revealed_snapshot(revealed),
        }
        self._enter({"type": "hand_over"}, self.viewer, handoff=False)

    def _finish_b_guard(self, guesses: Sequence[int]) -> None:
        assert self.b is not None
        b = self.b
        honba_before = self.honba
        self.honba += 1
        attacker = b["attacker"]
        defender = b["defender"]
        self.result = {
            "kind": "b_guard",
            "winner": None,
            "tsumo": False,
            "from_player": None,
            "winning_tile": None,
            "win": None,
            "hand_points": 0,
            "honba_before": honba_before,
            "kyotaku_before": self.kyotaku,
            "total_awarded": 0,
            "b_phase": True,
            "b": self._b_public_info(),
            "guessed": tuple(guesses),
            "hand_no": self.hand_no,
            "dealer": self.dealer,
            "next_dealer": self.dealer,
            "last_hand": False,
            "revealed": [attacker],
            "revealed_hands": self._revealed_snapshot([attacker]),
        }
        self._enter({"type": "hand_over"}, self.viewer, handoff=False)

    def _finish_draw(self, reason: str) -> None:
        honba_before = self.honba
        self.honba += 1
        b_phase = self.stage == "B"
        if b_phase and self.b is not None:
            revealed = [self.b["attacker"]]
        else:
            revealed = [0, 1]
        self.result = {
            "kind": "draw",
            "winner": None,
            "tsumo": False,
            "from_player": None,
            "winning_tile": None,
            "win": None,
            "hand_points": 0,
            "honba_before": honba_before,
            "kyotaku_before": self.kyotaku,
            "total_awarded": 0,
            "b_phase": b_phase,
            "b": self._b_public_info(),
            "reason": reason,
            "hand_no": self.hand_no,
            "dealer": self.dealer,
            "next_dealer": self.dealer,
            "last_hand": False,
            "revealed": revealed,
            "revealed_hands": self._revealed_snapshot(revealed),
        }
        self._enter({"type": "hand_over"}, self.viewer, handoff=False)

    def _total_points(self) -> list[int]:
        """累计得点加上剩余千点棒的价值，作为玩家总点数。"""
        return [
            self.scores[i] + self.riichi_sticks[i] * KYOTAKU_POINTS
            for i in range(2)
        ]

    def _award_final_kyotaku(self) -> dict[str, Any]:
        award: dict[str, Any] = {"points": 0, "to": None, "split": False}
        if self.kyotaku <= 0:
            return award
        total = self.kyotaku * KYOTAKU_POINTS
        points = self._total_points()
        if points[0] > points[1]:
            self.scores[0] += total
            award = {"points": total, "to": 0, "split": False}
        elif points[1] > points[0]:
            self.scores[1] += total
            award = {"points": total, "to": 1, "split": False}
        else:
            half = (self.kyotaku // 2) * KYOTAKU_POINTS
            self.scores[0] += half
            self.scores[1] += half
            rest = total - half * 2
            if rest:
                self.scores[self.dealer] += rest
            award = {
                "points": total,
                "to": None if rest == 0 else self.dealer,
                "split": True,
                "each": half,
                "remainder_to": self.dealer if rest else None,
            }
        self.kyotaku = 0
        return award

    def advance(self) -> None:
        """单局结果弹窗里点击“下一局 / 重开本局 / 终局结算”后调用。"""
        if self.result is None or self.pending.get("type") != "hand_over":
            raise EngineError("现在没有已经结束的一局")
        result = self.result

        if result["last_hand"]:
            kyotaku_award = {"points": 0, "to": None, "split": False}
            if result["winner"] is None:
                kyotaku_award = self._award_final_kyotaku()
            scores = self._total_points()
            if scores[0] > scores[1]:
                winner = 0
            elif scores[1] > scores[0]:
                winner = 1
            else:
                winner = None
            self.match_over = True
            self.match_result = {
                "winner": winner,
                "scores": scores,
                "names": list(self.names),
                "hands_played": self.hand_no,
                "dealer": self.dealer,
                "kyotaku_award": kyotaku_award,
                "stats": {key: list(value) for key, value in self.stats.items()},
                "last_result": result,
            }
            self._enter({"type": "match_over"}, self.viewer, handoff=False)
            return

        if result["kind"] in ("draw", "b_guard"):
            # 流局不消耗局数：保留场上积棒，家数不变，同一局重新配牌。
            self.dealer = result["next_dealer"]
            self._start_hand()
            return

        self.hand_no += 1
        self.dealer = result["next_dealer"]
        self._start_hand()

    # ------------------------------------------------------------------
    # 当前视角
    # ------------------------------------------------------------------

    def _turn_actions(self, player: int) -> dict[str, Any]:
        return {
            "tsumo": self._turn_win(player),
            "ankan": self._a_ankan_tiles(player),
            "kakan": self._a_kakan_tiles(player),
        }

    def _pending_view(
        self,
        viewer: int | None = None,
        *,
        online: bool = False,
    ) -> dict[str, Any]:
        if viewer is None:
            viewer = self.viewer
        pending = self.pending
        ptype = pending.get("type")
        if ptype == "turn":
            player = pending["player"]
            actions = self._turn_actions(player)
            view: dict[str, Any] = {
                "type": "turn",
                "player": player,
                "actions": actions,
            }
            if online:
                if viewer != player:
                    # 对手回合只告诉他轮到谁，不泄露可自摸/暗杠等私有信息。
                    view["actions"] = {}
                else:
                    # 本地对象 WinResult 需要转成可 JSON 的安全值；界面只关心是否可和。
                    view["actions"] = {
                        "tsumo": actions.get("tsumo") is not None,
                        "ankan": list(actions.get("ankan", [])),
                        "kakan": list(actions.get("kakan", [])),
                    }
                    view["discard_previews"] = [
                        self._declaration_status(player, tile)
                        for tile in sorted(set(self.players[player].hand))
                    ]
            return view
        if ptype == "response":
            options = pending["options"]
            if online and viewer != pending["player"]:
                options = {"ron": False, "pon": False, "chi": [], "kan": False}
            return {
                "type": "response",
                "player": pending["player"],
                "from": pending["from"],
                "tile": pending["tile"],
                "options": options,
                "declaration_type": pending.get("declaration_type"),
            }
        if ptype == "b_guess":
            b = self.b or {}
            return {
                "type": "b_guess",
                "player": pending["player"],
                "batch_index": b.get("batch_index", 0),
                "wrong_guesses": b.get("wrong_guesses", 0),
                "round_guesses": list(b.get("round_guesses", [])),
                "round_guess_count": len(b.get("round_guesses", [])),
                "guessed_tiles": list(b.get("guesses", [])),
            }
        if ptype == "b_draw":
            player = pending["player"]
            p = self.players[player]
            actions = self._b_draw_actions(player)
            tile = p.last_drawn
            if online:
                if viewer != player:
                    actions = {}
                    tile = None
                else:
                    actions = {
                        "tsumo": actions.get("tsumo") is not None,
                        "ankan": list(actions.get("ankan", [])),
                        "batch_draws": actions.get("batch_draws", 0),
                        "batch_draws_left": actions.get("batch_draws_left", 0),
                    }
            return {
                "type": "b_draw",
                "player": player,
                "tile": tile,
                "actions": actions,
            }
        if ptype == "hand_over":
            return {"type": "hand_over"}
        if ptype == "match_over":
            return {"type": "match_over"}
        return {"type": ptype or "none"}

    def _view_meld(self, meld: Meld) -> dict[str, Any]:
        return {
            "kind": meld.kind,
            "tiles": list(meld.tiles),
            "called_tile": meld.called_tile,
            "open": meld.open,
            "is_kan": meld.is_kan,
            "concealed_kan": meld.concealed_kan,
        }

    def _view_discards(self, player: int, viewer: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for discard in self.players[player].discards:
            if discard.hidden and player != viewer:
                out.append({
                    "tile": None,
                    "hidden": True,
                    "tsumogiri": discard.tsumogiri,
                    "riichi": discard.riichi,
                    "declaration": discard.declaration,
                })
            else:
                out.append({
                    "tile": discard.tile,
                    "hidden": discard.hidden,
                    "tsumogiri": discard.tsumogiri,
                    "riichi": discard.riichi,
                    "declaration": discard.declaration,
                })
        return out

    def _view_player(self, player: int, viewer: int | None = None) -> dict[str, Any]:
        if viewer is None:
            viewer = self.viewer
        p = self.players[player]
        is_viewer = player == viewer
        return {
            "index": player,
            "name": p.name,
            "seat_wind": self._seat_wind(player),
            "is_dealer": player == self.dealer,
            "is_viewer": is_viewer,
            "score": self.scores[player],
            "riichi_sticks": self.riichi_sticks[player],
            "points": self.scores[player] + self.riichi_sticks[player] * KYOTAKU_POINTS,
            "hand": list(p.hand) if is_viewer else None,
            "hand_count": len(p.hand),
            "melds": [self._view_meld(m) for m in p.melds],
            "discards": self._view_discards(player, viewer),
            "last_drawn": p.last_drawn if is_viewer else None,
            "riichi": p.riichi,
            "declared": p.declared,
            "temp_furiten": p.temp_furiten if is_viewer else False,
        }

    def _last_discard_view(self, viewer: int | None = None) -> dict[str, Any] | None:
        if viewer is None:
            viewer = self.viewer
        if self.last_discard is None:
            return None
        item = self.last_discard
        if item.get("hidden") and item["player"] != viewer:
            tile = None
        else:
            tile = item["tile"]
        return {
            "player": item["player"],
            "tile": tile,
            "hidden": bool(item.get("hidden")),
            "tsumogiri": bool(item.get("tsumogiri")),
            "riichi": bool(item.get("riichi")),
            "declaration": item.get("declaration"),
        }

    def get_view(self) -> dict[str, Any]:
        """返回当前玩家视角；交接遮罩期间不返回任何手牌。"""
        viewer = self.viewer if self.viewer >= 0 else self.dealer
        return self._build_view(viewer, suppress_handoff=False, online=False)

    def get_view_for(
        self,
        viewer: int,
        *,
        suppress_handoff: bool = True,
        online: bool = True,
    ) -> dict[str, Any]:
        """按指定座位生成视角；联网服务端用这个入口逐个座位裁剪信息。"""
        if viewer not in (0, 1):
            raise ValueError("viewer 必须是 0 或 1")
        return self._build_view(
            viewer,
            suppress_handoff=suppress_handoff,
            online=online,
        )

    @staticmethod
    def _online_win_view(win: Any) -> Any:
        if win is None or isinstance(win, dict):
            return win
        return {
            "yaku": [[name, han] for name, han in win.yaku],
            "yakuman": list(win.yakuman),
            "han": win.han,
            "fu": win.fu,
            "dora": win.dora,
            "ura": win.ura,
            "points": win.points,
            "base_points": win.base_points,
            "limit": win.limit,
            "winning_tile": win.winning_tile,
            "wait": win.wait,
        }

    def _online_result(self, result: dict[str, Any] | None) -> dict[str, Any] | None:
        if result is None:
            return None
        copy = dict(result)
        if "win" in copy:
            copy["win"] = self._online_win_view(copy["win"])
        if "revealed_hands" in copy:
            copy["revealed_hands"] = [
                {
                    **entry,
                    "melds": [
                        self._view_meld(meld) if isinstance(meld, Meld) else meld
                        for meld in entry.get("melds", [])
                    ],
                }
                for entry in copy["revealed_hands"]
            ]
        return copy

    def _online_match_result(self) -> dict[str, Any] | None:
        if self.match_result is None:
            return None
        copy = dict(self.match_result)
        copy["last_result"] = self._online_result(copy.get("last_result"))
        return copy

    def _build_view(
        self,
        viewer: int,
        *,
        suppress_handoff: bool,
        online: bool,
    ) -> dict[str, Any]:
        handoff = self.handoff and not suppress_handoff
        result_view = self._online_result(self.result) if online else self.result
        match_view = self._online_match_result() if online else self.match_result
        base: dict[str, Any] = {
            "viewer": viewer,
            "viewer_name": self.names[viewer],
            "names": list(self.names),
            "hand_no": self.hand_no,
            "total_hands": self.total_hands,
            "dealer": self.dealer,
            "scores": list(self.scores),
            "points": self._total_points(),
            "riichi_sticks": list(self.riichi_sticks),
            "kyotaku": self.kyotaku,
            "honba": self.honba,
            "stage": self.stage,
            "a_junme": min(STAGE_A_TURNS, min(self.stage_a_discards) + 1),
            "handoff": handoff,
        }

        if handoff:
            base.update(
                {
                    "mode": "handoff",
                    "pending": {"type": "handoff"},
                }
            )
            return base

        if self.match_over and self.match_result is not None:
            base.update(
                {
                    "mode": "match_over",
                    "pending": {"type": "match_over"},
                    "match_result": match_view,
                }
            )
            return base

        players = [self._view_player(i, viewer) for i in range(2)]
        pending = self._pending_view(viewer, online=online)
        base.update(
            {
                "mode": "game",
                "players": players,
                "pending": pending,
                "wall_remaining": len(self.wall),
                "dora_indicators": list(self._active_dora()),
                "round_wind": ROUND_WIND,
                "last_discard": self._last_discard_view(viewer),
                "b": (
                    {
                        "attacker": self.b["attacker"],
                        "defender": self.b["defender"],
                        "batch_index": self.b["batch_index"],
                        "wrong_guesses": self.b["wrong_guesses"],
                        "round_guesses": list(self.b.get("round_guesses", [])),
                        "round_guess_count": len(self.b.get("round_guesses", [])),
                        "guessed_tiles": list(self.b.get("guesses", [])),
                    }
                    if self.b
                    else None
                ),
                "result": result_view,
            }
        )
        if self.result is not None and self.pending.get("type") == "hand_over":
            base["hand_result"] = result_view
        return base


__all__ = ["Game", "EngineError", "TOTAL_HANDS", "INITIAL_RIICHI_STICKS"]
