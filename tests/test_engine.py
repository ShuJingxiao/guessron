"""牌局状态机测试：A/B 阶段、鸣牌、8 局、视角裁剪。"""
from __future__ import annotations

import json
import unittest

from guessron.engine import Discard, EngineError, Game
from guessron.mahjong import Meld, count_tiles, structural_waits
from guessron.tiles import parse_tiles, tile_label

GARBAGE = "13579m13579p135s"  # 13 张，通常不可和 2z、9p 等测试牌
DORA_9S = (26,) * 5  # 9s 指示牌 -> 1s 宝牌；测试手牌中不放 1s


def T(text: str) -> int:
    values = parse_tiles(text)
    assert len(values) == 1, text
    return values[0]


def P(text: str) -> list[int]:
    return sorted(parse_tiles(text))


class EngineTestBase(unittest.TestCase):
    def make_game(self, dealer: int = 0) -> Game:
        game = Game(("甲", "乙"), seed=7, initial_dealer=dealer)
        return game

    def setup_a_turn(
        self,
        game: Game,
        player: int,
        hand_text: str,
        drawn: str | None,
        *,
        opponent_hand: str = GARBAGE,
        dealer: int | None = None,
        counts_at_start: tuple[int, int] = (0, 0),
        wall: list[int] | None = None,
    ) -> None:
        """把游戏改造成“玩家 player 刚摸到 drawn，需要弃牌”的状态。"""
        dealer = dealer if dealer is not None else player
        game.dealer = dealer
        game.hand_no = 1
        game.honba = 0
        game.kyotaku = 0
        game.scores = [0, 0]
        game.riichi_sticks = [10, 10]
        game.stage = "A"
        game.b = None
        game.declaration = None
        game.last_discard = None
        game.result = None
        game.match_over = False
        game.kan_count = 0
        game.stage_a_discards = list(counts_at_start)
        game.dora_indicators = DORA_9S
        game.ura_indicators = (T("9s"),) * 5
        game.rinshan = [T("2m"), T("3m"), T("4m"), T("5m")]
        game.dead_reserve = []
        game.wall = list(wall) if wall is not None else ([T("9m")] * 30)

        for i in range(2):
            p = game.players[i]
            p.hand = []
            p.melds = []
            p.discards = []
            p.discard_history = []
            p.temp_furiten = False
            p.riichi = False
            p.declared = None
            p.last_drawn = None

        game.players[player].hand = P(hand_text)
        game.players[player].last_drawn = T(drawn) if drawn else None
        game.players[1 - player].hand = P(opponent_hand)
        game.turn = player
        game.pending = {"type": "turn", "player": player}
        game.viewer = player
        game.handoff = False

    def setup_b(
        self,
        game: Game,
        *,
        attacker: int = 0,
        hand_text: str = "123m456m789p5567s",
        waits: list[int] | None = None,
        declaration: str = "riichi",
        wall: list[int] | None = None,
        rinshan: list[int] | None = None,
        dealer: int = 0,
    ) -> None:
        """直接构造 B 阶段初始状态（攻方已有 13 张听牌）。"""
        game.dealer = dealer
        game.hand_no = 1
        game.honba = 0
        game.kyotaku = 0
        game.scores = [0, 0]
        game.riichi_sticks = [10, 10]
        game.stage = "A"
        game.b = None
        game.declaration = None
        game.last_discard = None
        game.result = None
        game.match_over = False
        game.kan_count = 0
        game.stage_a_discards = [0, 0]
        game.dora_indicators = DORA_9S
        game.ura_indicators = (T("9s"),) * 5
        game.rinshan = list(rinshan) if rinshan is not None else [T("9m"), T("9m"), T("9m"), T("9m")]
        game.dead_reserve = []
        game.wall = list(wall) if wall is not None else ([T("1z")] * 20)

        for i in range(2):
            p = game.players[i]
            p.hand = []
            p.melds = []
            p.discards = []
            p.discard_history = []
            p.temp_furiten = False
            p.riichi = False
            p.declared = None
            p.last_drawn = None

        game.players[attacker].hand = P(hand_text)
        game.players[1 - attacker].hand = P(GARBAGE)
        hand_counts = count_tiles(game.players[attacker].hand)
        if waits is None:
            waits = structural_waits(hand_counts, 0)
        game.turn = attacker
        game.viewer = attacker
        game.handoff = False
        game._start_b(
            {
                "attacker": attacker,
                "type": declaration,
                "waits": list(waits),
            }
        )

    def confirm_and_view(self, game: Game) -> dict:
        if game.handoff:
            game.confirm_handoff()
        return game.get_view()


class ViewAndPrivacyTests(EngineTestBase):
    def test_handoff_hides_everything(self) -> None:
        game = self.make_game()
        view = game.get_view()
        self.assertEqual(view["mode"], "handoff")
        self.assertEqual(view["pending"]["type"], "handoff")
        self.assertNotIn("players", view)
        self.assertNotIn("wall_remaining", view)

    def test_opponent_hand_is_hidden(self) -> None:
        game = self.make_game()
        game.confirm_handoff()
        view = game.get_view()
        self.assertEqual(view["mode"], "game")
        viewer = view["viewer"]
        own = view["players"][viewer]
        other = view["players"][1 - viewer]
        self.assertIsNotNone(own["hand"])
        self.assertIsNone(other["hand"])
        self.assertEqual(own["hand_count"], len(own["hand"]))
        self.assertEqual(view["pending"]["type"], "turn")
        self.assertEqual(view["wall_remaining"], 95)

    def test_b_guess_view_does_not_expose_waits(self) -> None:
        game = self.make_game()
        self.setup_b(game)
        self.assertTrue(game.handoff)
        game.confirm_handoff()
        view = game.get_view()
        self.assertEqual(view["pending"]["type"], "b_guess")
        self.assertEqual(view["pending"]["player"], 1)
        self.assertEqual(view["viewer"], 1)
        self.assertIsNone(view["players"][0]["hand"])
        self.assertIsNotNone(view["players"][1]["hand"])
        self.assertNotIn("waits", view["b"])
        self.assertNotIn("waits", view["pending"])

    def test_attacker_can_see_wrong_guess_in_real_time(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")])
        game.submit_guess(T("1m"))
        self.assertEqual(game.pending["type"], "b_guess")
        view = game.get_view_for(0, suppress_handoff=True, online=True)
        self.assertEqual(view["pending"]["type"], "b_guess")
        self.assertEqual(view["pending"]["player"], 1)
        self.assertEqual(view["pending"]["round_guesses"], [T("1m")])
        self.assertEqual(view["b"]["round_guesses"], [T("1m")])

        game.submit_guess(T("9m"))
        view = game.get_view_for(0, suppress_handoff=True, online=True)
        self.assertEqual(view["pending"]["type"], "b_draw")
        self.assertEqual(view["b"]["round_guesses"], [T("1m"), T("9m")])


class AStageTests(EngineTestBase):
    def test_a_stage_junme_counter(self) -> None:
        game = self.make_game()
        game.confirm_handoff()
        for counts, expected in (
            ([0, 0], 1),
            ([1, 0], 1),
            ([1, 1], 2),
            ([17, 17], 18),
            ([18, 17], 18),
        ):
            game.stage_a_discards = list(counts)
            self.assertEqual(game.get_view()["a_junme"], expected)

    def test_junme_with_pon_call(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand="99p13579m135p135s",
        )
        game.discard(T("9p"))
        self.assertEqual(game.stage_a_discards, [1, 0])
        self.assertEqual(game.get_view()["a_junme"], 1)
        game.respond("pon")
        self.assertEqual(game.stage_a_discards, [1, 0])
        self.assertEqual(game.get_view()["a_junme"], 1)
        game.discard(game.players[1].hand[0])
        self.assertEqual(game.stage_a_discards, [1, 1])
        self.assertEqual(game.get_view()["a_junme"], 2)

    def test_get_view_for_filters_by_seat(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand=GARBAGE,
        )
        game.handoff = True
        view0 = game.get_view_for(0)
        view1 = game.get_view_for(1)
        self.assertEqual(view0["mode"], "game")
        self.assertEqual(view1["mode"], "game")
        self.assertFalse(view0["handoff"])
        self.assertFalse(view1["handoff"])
        self.assertIsNotNone(view0["players"][0]["hand"])
        self.assertIsNone(view1["players"][0]["hand"])
        self.assertIsNone(view0["players"][1]["hand"])
        self.assertIsNotNone(view1["players"][1]["hand"])
        self.assertIn("discard_previews", view0["pending"])
        self.assertEqual(view1["pending"]["actions"], {})
        self.assertNotIn("discard_previews", view1["pending"])
        # 为交接画面准备的本地视角保持原行为。
        self.assertEqual(game.get_view()["mode"], "handoff")

    def test_online_views_are_json_serializable_after_win(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p99s",
            drawn="9s",
            dealer=0,
        )
        # 带副露的和牌也必须能序列化给客座，包含公开手牌里的 Meld。
        game.players[0].melds = [
            Meld("pon", (T("5z"),) * 3, called_tile=T("5z"))
        ]
        game.hand_no = game.total_hands
        game.tsumo()
        view = game.get_view_for(0)
        json.dumps(view, ensure_ascii=False)
        self.assertIsInstance(view["result"]["win"], dict)
        self.assertIsInstance(
            view["result"]["revealed_hands"][0]["melds"][0], dict
        )
        guest_view = game.get_view_for(1)
        json.dumps(guest_view, ensure_ascii=False)
        self.assertIsInstance(
            guest_view["result"]["revealed_hands"][0]["melds"][0], dict
        )
        game.advance()
        match_view = game.get_view_for(0)
        json.dumps(match_view, ensure_ascii=False)
        self.assertEqual(match_view["mode"], "match_over")
        self.assertIsInstance(
            match_view["match_result"]["last_result"]["win"], dict
        )

    def test_preview_and_declare_enters_b(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand=GARBAGE,
        )
        preview = game.preview_discard(T("9p"))
        self.assertEqual(preview["waits"], [T("5s"), T("8s")])
        self.assertTrue(preview["can_riichi"])
        self.assertTrue(preview["can_tenpai"])

        game.discard(T("9p"), declare="riichi")
        self.assertEqual(game.stage, "B")
        self.assertEqual(game.kyotaku, 1)
        self.assertEqual(game.riichi_sticks, [9, 10])
        self.assertTrue(game.players[0].discards[-1].riichi)
        self.assertEqual(game.players[0].discards[-1].declaration, "riichi")
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.pending["player"], 1)
        self.assertTrue(game.players[0].riichi)
        self.assertEqual(game.players[0].declared, "riichi")
        # 视角切到守方，交接画面应当出现。
        self.assertTrue(game.handoff)
        view = game.get_view()
        self.assertEqual(view["mode"], "handoff")

    def test_declaration_rejected_if_furiten(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
        )
        # 直接放入一张听牌张到自己的牌河。
        game.players[0].discards = [Discard(T("5s"), False)]
        preview = game.preview_discard(T("9p"))
        self.assertEqual(preview["waits"], [T("5s"), T("8s")])
        self.assertFalse(preview["can_tenpai"])
        self.assertFalse(preview["can_riichi"])
        before = list(game.players[0].hand)
        with self.assertRaises(EngineError):
            game.discard(T("9p"), declare="tenpai")
        self.assertEqual(game.players[0].hand, before)
        self.assertEqual(game.stage, "A")

    def test_called_discard_still_counts_as_furiten(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="345m123p456p789s55s",
            drawn="3m",
            opponent_hand="24m13579p13579s1z",
        )
        # 打 3m 被对手吃走后，牌河里不再有 3m，但必须保留在振听历史里。
        game.discard(T("3m"))
        game.respond("chi", chi=(T("2m"), T("4m")))
        self.assertNotIn(T("3m"), [d.tile for d in game.players[0].discards])
        self.assertIn(T("3m"), game.players[0].discard_history)
        self.assertIn(T("3m"), game._discard_tile_set(0))

        # 手牌 45m + 三组 + 55s 听 3m/6m；3m 已切过，必须判定振听，不可立直。
        game.players[0].hand = P("45m123p456p789s55s9m")
        status = game._declaration_status(0, T("9m"))
        self.assertEqual(set(status["structural_waits"]), {T("3m"), T("6m")})
        self.assertFalse(status["can_tenpai"])
        self.assertFalse(status["can_riichi"])
        self.assertIn("振听", status["tenpai_reason"])

    def test_declaration_not_callable_and_enters_b(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand="99p13579m135p135s",
        )
        game.discard(T("9p"), declare="riichi")
        self.assertEqual(game.stage, "B")
        self.assertIsNotNone(game.b)
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.pending["player"], 1)
        self.assertEqual(game.riichi_sticks, [9, 10])
        self.assertEqual(game.kyotaku, 1)
        self.assertTrue(game.players[0].riichi)
        self.assertEqual(game.players[0].discards[-1].declaration, "riichi")
        self.assertEqual(game.players[1].melds, [])

    def test_declaration_discard_allows_only_ron(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand="123m456m78p123s99s",
        )
        game.discard(T("9p"), declare="riichi")
        self.assertEqual(game.pending["type"], "response")
        options = game.pending["options"]
        self.assertTrue(options["ron"])
        self.assertFalse(options["pon"])
        self.assertEqual(options["chi"], [])
        self.assertFalse(options["kan"])
        self.assertEqual(game.pending["declaration_type"], "riichi")
        self.assertEqual(game.riichi_sticks, [10, 10])
        self.assertEqual(game.kyotaku, 0)
        game.respond("ron")
        self.assertEqual(game.pending["type"], "hand_over")
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "win")
        self.assertEqual(result["winner"], 1)
        self.assertIsNone(game.declaration)
        self.assertEqual(game.riichi_sticks, [10, 10])

    def test_chi_response(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
            opponent_hand="12m13579p135s135z",
        )
        # 对手用 1m2m 吃 3m：玩家 0 弃 3m。
        game.players[0].hand = P("123m456m789p5567s9p")
        game.players[0].last_drawn = T("3m")
        game.players[1].hand = P("12m13579p135s135z")
        game.discard(T("3m"))
        self.assertEqual(game.pending["type"], "response")
        self.assertIn([T("1m"), T("2m")], [list(x) for x in game.pending["options"]["chi"]])
        game.respond("chi", (T("1m"), T("2m")))
        self.assertEqual(game.players[1].melds[-1].kind, "chi")
        self.assertEqual(game.players[1].melds[-1].tiles, (T("1m"), T("2m"), T("3m")))
        self.assertEqual(game.players[1].melds[-1].called_tile, T("3m"))
        self.assertEqual(
            game._view_meld(game.players[1].melds[-1])["called_tile"],
            T("3m"),
        )
        self.assertEqual(game.pending["type"], "turn")
        self.assertEqual(game.pending["player"], 1)

    def test_ron(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p55s66s2z",
            drawn="2z",
            opponent_hand="123m456m789p111z2z",
        )
        game.players[0].hand = P("123m456m789p55s66s2z")
        game.players[0].last_drawn = T("2z")
        game.players[1].hand = P("123m456m789p111z2z")
        game.discard(T("2z"))
        self.assertEqual(game.pending["type"], "response")
        self.assertTrue(game.pending["options"]["ron"])
        game.respond("ron")
        self.assertEqual(game.pending["type"], "hand_over")
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "win")
        self.assertEqual(result["winner"], 1)
        self.assertFalse(result["tsumo"])
        self.assertEqual(result["from_player"], 0)
        self.assertEqual(result["win"].points, 1300)
        self.assertEqual(game.scores, [0, 1300])
        self.assertEqual(game.honba, 0)
        self.assertEqual(game.players[0].discards, [])
        self.assertIn(T("2z"), game.players[1].hand)
        self.assertEqual(result["next_dealer"], 1)
        self.assertEqual(result["revealed"], [1])

    def test_tsumo(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p111z22z",
            drawn="2z",
            dealer=0,
        )
        game.players[0].hand = P("123m456m789p111z22z")
        game.players[0].last_drawn = T("2z")
        game.tsumo()
        result = game.result
        assert result is not None
        self.assertEqual(result["winner"], 0)
        self.assertTrue(result["tsumo"])
        self.assertEqual(result["win"].points, 7800)
        self.assertEqual(game.scores, [7800, 0])
        self.assertEqual(result["next_dealer"], 0)
        names = {name for name, _ in result["win"].yaku}
        self.assertEqual(names, {"门前清自摸和", "场风 东", "自风 东"})

    def test_eighteen_discard_draw(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s5z",
            drawn="5z",
            opponent_hand=GARBAGE,
            counts_at_start=(17, 18),
        )
        game.players[0].hand = P("123m456m789p5567s5z")
        game.players[0].last_drawn = T("5z")
        game.discard(T("5z"))
        self.assertEqual(game.pending["type"], "hand_over")
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "draw")
        self.assertEqual(result["reason"], "十八巡")
        self.assertEqual(game.honba, 1)
        self.assertEqual(game.scores, [0, 0])
        self.assertEqual(result["next_dealer"], 0)
        self.assertFalse(result["last_hand"])
        game.advance()
        self.assertFalse(game.match_over)
        self.assertEqual(game.hand_no, 1)
        self.assertEqual(game.dealer, 0)
        self.assertEqual(game.honba, 1)
        self.assertEqual(game.stage, "A")

    def test_preview_rejects_non_tenpai(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="1379m2468p1357s1z2z",
            drawn="2z",
        )
        # 打 2z 后剩下的 13 张不是听牌。
        status = game.preview_discard(T("2z"))
        self.assertFalse(status["can_tenpai"])
        self.assertFalse(status["can_riichi"])
        with self.assertRaises(EngineError):
            game.discard(T("2z"), declare="tenpai")

    def test_a_stage_ankan_draws_rinshan(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="1111m234m567p789s5p",
            drawn="1m",
        )
        game.ankan(T("1m"))
        self.assertEqual(game.players[0].melds[-1].kind, "ankan")
        self.assertEqual(game.players[0].melds[-1].tiles, (T("1m"),) * 4)
        self.assertEqual(game.kan_count, 1)
        self.assertEqual(game.players[0].last_drawn, T("5m"))
        self.assertEqual(len(game.players[0].hand), 11)
        self.assertEqual(game.pending["type"], "turn")

    def test_a_stage_kakan_draws_rinshan(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="1m234m567p789s5p",
            drawn="1m",
        )
        game.players[0].melds = [Meld("pon", (T("1m"),) * 3)]
        self.assertEqual(len(game.players[0].hand), 11)
        game.kakan(T("1m"))
        self.assertEqual(game.players[0].melds[-1].kind, "kakan")
        self.assertEqual(game.players[0].melds[-1].tiles, (T("1m"),) * 4)
        self.assertEqual(game.kan_count, 1)
        self.assertEqual(game.players[0].last_drawn, T("5m"))
        self.assertEqual(len(game.players[0].hand), 11)


    def test_points_include_remaining_riichi_sticks(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
        )
        game.discard(T("9p"), declare="riichi")
        if game.handoff:
            game.confirm_handoff()
        view = game.get_view()
        self.assertEqual(view["points"], [9000, 10000])
        self.assertEqual(view["players"][0]["points"], 9000)
        self.assertEqual(view["players"][1]["points"], 10000)

    def test_discard_records_tsumogiri(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
        )
        game.discard(T("9p"))
        self.assertTrue(game.players[0].discards[-1].tsumogiri)
        assert game.last_discard is not None
        self.assertTrue(game.last_discard["tsumogiri"])
        if game.handoff:
            game.confirm_handoff()
        view = game.get_view()
        assert view.get("last_discard") is not None
        self.assertTrue(view["last_discard"]["tsumogiri"])

    def test_discard_records_hand_cut(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
        )
        game.discard(T("1m"))
        self.assertFalse(game.players[0].discards[-1].tsumogiri)
        assert game.last_discard is not None
        self.assertFalse(game.last_discard["tsumogiri"])

    def test_same_tile_can_be_discarded_from_hand(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p55s6s5z5z",
            drawn="5z",
        )
        game.discard(T("5z"), tsumogiri=False)
        self.assertFalse(game.players[0].discards[-1].tsumogiri)
        assert game.last_discard is not None
        self.assertFalse(game.last_discard["tsumogiri"])

    def test_tsumogiri_choice_validation(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s5z",
            drawn="5z",
        )
        before = list(game.players[0].hand)
        with self.assertRaises(EngineError):
            game.discard(T("5z"), tsumogiri=False)
        self.assertEqual(game.players[0].hand, before)

        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s9p",
            drawn="9p",
        )
        with self.assertRaises(EngineError):
            game.discard(T("1m"), tsumogiri=True)

    def test_b_guess_accepts_no_yaku_shape_wait(self) -> None:
        game = self.make_game()
        # 副露 123m，暗手 123p456m55s23s9p。打 9p 后：
        # 1s 成三色同顺（有役），4s 只能成无役牌形；B 阶段猜 4s 也算猜中。
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123p456m55s23s9p",
            drawn="9p",
        )
        game.players[0].melds = [
            Meld("chi", (T("1m"), T("2m"), T("3m")))
        ]
        preview = game.preview_discard(T("9p"))
        self.assertEqual(preview["waits"], [T("1s")])
        self.assertEqual(preview["structural_waits"], [T("1s"), T("4s")])
        self.assertTrue(preview["can_tenpai"])

        game.discard(T("9p"), declare="tenpai")
        self.assertFalse(game.players[0].discards[-1].riichi)
        self.assertEqual(game.players[0].discards[-1].declaration, "tenpai")
        self.assertEqual(game.pending["type"], "b_guess")
        assert game.b is not None
        self.assertIn(T("4s"), game.b["waits"])

        game.submit_guess(T("4s"))
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "b_guard")
        self.assertEqual(result["guessed"], (T("4s"),))
        self.assertEqual(set(result["b"]["waits"]), {T("1s"), T("4s")})

class BStageTests(EngineTestBase):
    def test_online_view_hides_b_draw_private_data(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")], wall=[T("1z")] * 10)
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        self.assertEqual(game.pending["type"], "b_draw")
        attacker = game.b["attacker"]
        defender = game.b["defender"]
        attacker_view = game.get_view_for(attacker)
        defender_view = game.get_view_for(defender)
        self.assertIsNotNone(attacker_view["pending"]["tile"])
        self.assertNotEqual(attacker_view["pending"]["actions"], {})
        self.assertIsNone(defender_view["pending"]["tile"])
        self.assertEqual(defender_view["pending"]["actions"], {})
        self.assertNotIn("waits", defender_view["b"])
        self.assertIsNone(defender_view["players"][attacker]["hand"])

    def test_guard_hit_is_draw(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")])
        self.assertEqual(game.kyotaku, 1)
        self.assertEqual(game.riichi_sticks, [9, 10])
        game.submit_guess(T("5s"))
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "b_guard")
        self.assertIsNone(result["winner"])
        self.assertEqual(result["guessed"], (T("5s"),))
        self.assertEqual(set(result["b"]["waits"]), {T("5s"), T("8s")})
        self.assertEqual(result["revealed"], [0])
        self.assertEqual(game.honba, 1)
        self.assertEqual(game.scores, [0, 0])
        self.assertEqual(game.kyotaku, 1)
        self.assertEqual(result["next_dealer"], 0)
        self.assertFalse(result["last_hand"])
        self.assertEqual(game.pending["type"], "hand_over")
        game.advance()
        self.assertFalse(game.match_over)
        self.assertEqual(game.hand_no, 1)
        self.assertEqual(game.honba, 1)
        self.assertEqual(game.dealer, 0)
        self.assertEqual(game.stage, "A")

    def test_second_submission_can_hit(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")])
        game.submit_guess(T("1m"))
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.b["round_guesses"], [T("1m")])
        self.assertEqual(game.b["wrong_guesses"], 1)
        game.submit_guess(T("8s"))
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "b_guard")
        self.assertEqual(result["guessed"], (T("8s"),))

    def test_same_tile_twice_in_one_round_rejected(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")])
        game.submit_guess(T("1m"))
        with self.assertRaises(EngineError):
            game.submit_guess(T("1m"))
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.b["round_guesses"], [T("1m")])
        self.assertEqual(game.b["wrong_guesses"], 1)

    def test_guessed_tile_rejected_in_later_round(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")], wall=[T("1z")] * 10)
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        for _ in range(5):
            self.assertEqual(game.pending["type"], "b_draw")
            game.b_discard_drawn()
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.b["batch_index"], 1)
        if game.handoff:
            game.confirm_handoff()
        view = game.get_view()
        self.assertIn(T("1m"), view["b"]["guessed_tiles"])
        self.assertIn(T("1m"), view["pending"]["guessed_tiles"])
        with self.assertRaises(EngineError):
            game.submit_guess(T("1m"))
        self.assertEqual(game.pending["type"], "b_guess")

    def test_guess_miss_then_tsumo(self) -> None:
        game = self.make_game()
        # 牌山用 pop() 取牌：最后一张先摸。先摸到 8s（攻方的和牌张）。
        self.setup_b(
            game,
            waits=[T("5s"), T("8s")],
            wall=[T("1z"), T("8s")],
        )
        game.confirm_handoff()
        view = game.get_view()
        self.assertNotIn("waits", view["b"])
        game.submit_guess(T("1m"))
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.b["round_guesses"], [T("1m")])
        game.submit_guess(T("9m"))
        self.assertEqual(game.pending["type"], "b_draw")
        self.assertEqual(game.viewer, 0)
        self.assertTrue(game.handoff)
        game.confirm_handoff()
        view = game.get_view()
        self.assertEqual(view["pending"]["type"], "b_draw")
        self.assertIsNotNone(view["pending"]["actions"]["tsumo"])
        game.b_tsumo()
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "win")
        self.assertEqual(result["winner"], 0)
        self.assertTrue(result["tsumo"])
        names = {name for name, _ in result["win"].yaku}
        self.assertIn("立直", names)
        self.assertIn("一发", names)
        self.assertIn("门前清自摸和", names)
        self.assertIn("平和", names)
        # 亲家 4 番 20 符自摸 7800 + 供托 1000
        self.assertEqual(result["win"].points, 7800)
        self.assertEqual(game.scores, [8800, 0])
        self.assertEqual(game.kyotaku, 0)

    def test_riichi_win_exposes_ura_indicators(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")], wall=[T("1z"), T("8s")])
        game.ura_indicators = (T("7s"),) * 5
        game.confirm_handoff()
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        game.b_tsumo()
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "win")
        self.assertEqual(result["ura_indicators"], [T("7s")])
        self.assertEqual(result["win"].ura, 1)
        self.assertEqual(result["win"].dora, 0)
        online = game.get_view_for(0)
        self.assertEqual(online["hand_result"]["ura_indicators"], [T("7s")])
        self.assertEqual(online["hand_result"]["win"]["ura"], 1)

    def test_tenpai_win_does_not_expose_ura_indicators(self) -> None:
        game = self.make_game()
        self.setup_b(
            game,
            hand_text="234m456m678p345s5s",
            declaration="tenpai",
            wall=[T("1z"), T("5s")],
        )
        game.ura_indicators = (T("4s"),) * 5
        game.confirm_handoff()
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        game.b_tsumo()
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "win")
        self.assertEqual(result["ura_indicators"], [])
        self.assertEqual(result["win"].ura, 0)

    def test_decline_win_discards_face_down(self) -> None:
        game = self.make_game()
        self.setup_b(
            game,
            waits=[T("5s"), T("8s")],
            wall=[T("1z"), T("1z"), T("8s")],
        )
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        self.assertEqual(game.pending["type"], "b_draw")
        game.b_discard_drawn()
        self.assertEqual(game.players[0].discards[-1].tile, T("8s"))
        self.assertTrue(game.players[0].discards[-1].hidden)
        self.assertTrue(game.players[0].discards[-1].tsumogiri)
        self.assertEqual(game.pending["type"], "b_draw")
        self.assertEqual(game.players[0].last_drawn, T("1z"))

    def test_five_draws_return_to_guard_guess(self) -> None:
        game = self.make_game()
        # 1z 不是 5s/8s 的听牌张；牌山够 5 次摸牌后还剩下牌。
        self.setup_b(game, waits=[T("5s"), T("8s")], wall=[T("1z")] * 10)
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        for _ in range(5):
            self.assertEqual(game.pending["type"], "b_draw")
            game.b_discard_drawn()
        self.assertEqual(game.pending["type"], "b_guess")
        self.assertEqual(game.viewer, 1)
        self.assertTrue(game.handoff)
        self.assertEqual(game.b["batch_index"], 1)
        self.assertEqual(game.b["round_guesses"], [])
        self.assertFalse(game.b["ippatsu"])
        self.assertEqual(len(game.wall), 5)
        self.assertEqual(len(game.players[0].hand), 13)

    def test_wall_exhausted_is_draw(self) -> None:
        game = self.make_game()
        self.setup_b(game, waits=[T("5s"), T("8s")], wall=[T("1z")] * 5)
        game.submit_guess(T("1m"))
        game.submit_guess(T("9m"))
        for _ in range(5):
            self.assertEqual(game.pending["type"], "b_draw")
            game.b_discard_drawn()
        result = game.result
        assert result is not None
        self.assertEqual(result["kind"], "draw")
        self.assertEqual(result["reason"], "荒牌")
        self.assertEqual(result["revealed"], [0])
        self.assertEqual(game.honba, 1)
        self.assertFalse(result["last_hand"])

    def test_b_ankan_must_keep_waits(self) -> None:
        game = self.make_game()
        hand = "111m234m567p789s5p"
        waits = structural_waits(count_tiles(P(hand)), 0)
        self.assertIn(T("5p"), waits)
        self.setup_b(
            game,
            hand_text=hand,
            waits=waits,
            wall=[T("1z"), T("1m")],
            rinshan=[T("9m")],
            declaration="tenpai",
        )
        game.submit_guess(T("2z"))
        game.submit_guess(T("3z"))
        self.assertEqual(game.pending["type"], "b_draw")
        self.assertEqual(game.players[0].last_drawn, T("1m"))
        game.b_ankan(T("1m"))
        self.assertEqual(game.players[0].melds[-1].kind, "ankan")
        self.assertEqual(game.players[0].melds[-1].tiles, (T("1m"),) * 4)
        self.assertEqual(game.kan_count, 1)
        self.assertEqual(game.players[0].last_drawn, T("9m"))
        self.assertFalse(game.b["ippatsu"])
        self.assertEqual(game.pending["type"], "b_draw")
        self.assertEqual(count_tiles(game.players[0].hand)[T("1m")], 0)

    def test_b_ankan_rejected_when_waits_change(self) -> None:
        game = self.make_game()
        # 1112345678999m 是九莲形；摸 1m 后暗杠会改变听牌形，禁止。
        hand = "1112345678999m"
        waits = structural_waits(count_tiles(P(hand)), 0)
        self.setup_b(
            game,
            hand_text=hand,
            waits=waits,
            wall=[T("1z"), T("1m")],
            rinshan=[T("9m")],
            declaration="tenpai",
        )
        game.submit_guess(T("2z"))
        game.submit_guess(T("3z"))
        self.assertEqual(game.pending["type"], "b_draw")
        self.assertEqual(game.players[0].last_drawn, T("1m"))
        with self.assertRaises(EngineError):
            game.b_ankan(T("1m"))


class MatchEndTests(EngineTestBase):
    def test_draw_at_final_hand_repeats_without_ending(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p5567s5z",
            drawn="5z",
            counts_at_start=(17, 18),
        )
        game.hand_no = 8
        game.scores = [10000, 8000]
        game.kyotaku = 2
        game.players[0].hand = P("123m456m789p5567s5z")
        game.players[0].last_drawn = T("5z")
        game.discard(T("5z"))
        self.assertEqual(game.pending["type"], "hand_over")
        self.assertFalse(game.result["last_hand"])
        game.advance()
        self.assertFalse(game.match_over)
        self.assertEqual(game.hand_no, 8)
        self.assertEqual(game.honba, 1)
        self.assertEqual(game.kyotaku, 2)
        self.assertEqual(game.dealer, 0)

    def test_next_hand_dealer_rotation(self) -> None:
        game = self.make_game()
        self.setup_a_turn(
            game,
            player=0,
            hand_text="123m456m789p55s66s2z",
            drawn="2z",
            opponent_hand="123m456m789p111z2z",
        )
        game.players[0].hand = P("123m456m789p55s66s2z")
        game.players[0].last_drawn = T("2z")
        game.players[1].hand = P("123m456m789p111z2z")
        game.discard(T("2z"))
        game.respond("ron")
        self.assertEqual(game.result["next_dealer"], 1)
        game.advance()
        self.assertFalse(game.match_over)
        self.assertEqual(game.dealer, 1)
        self.assertEqual(game.hand_no, 2)
        self.assertEqual(game.stage, "A")
        self.assertTrue(game.handoff)
        self.assertEqual(game.pending["type"], "turn")


if __name__ == "__main__":
    unittest.main()
