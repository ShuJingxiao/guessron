"""规则核心单元测试：和牌、听牌、役、符、点数。"""
from __future__ import annotations

import unittest

from guessron.mahjong import (
    Meld,
    WinContext,
    _score_points,
    count_tiles,
    evaluate_win,
    is_agari,
    is_chiitoitsu,
    is_kokushi,
    is_standard_agari,
    normalized_waits,
    structural_waits,
)
from guessron.tiles import parse_tiles

NONDEALER = 29  # 西家
DEALER = 27  # 东家


def counts(text: str) -> list[int]:
    return count_tiles(parse_tiles(text))


def tile(text: str) -> int:
    values = parse_tiles(text)
    assert len(values) == 1, text
    return values[0]


def yaku_names(result) -> set[str]:
    return {name for name, _ in result.yaku}


class AgariAndWaitTests(unittest.TestCase):
    def test_standard_agari(self) -> None:
        self.assertTrue(is_standard_agari(counts("123m456m789p111s22z")))
        self.assertFalse(is_standard_agari(counts("123m456m789p111s23z")))

    def test_special_shapes(self) -> None:
        self.assertTrue(is_chiitoitsu(counts("22334455m66p77p88s")))
        # 七对子也可以是字牌对子；此处同时是字一色，但牌形仍是七对子。
        self.assertTrue(is_chiitoitsu(counts("11223344556677z")))
        self.assertTrue(is_kokushi(counts("119m19p19s1234567z")))
        self.assertTrue(is_agari(counts("119m19p19s1234567z")))
        self.assertTrue(
            is_agari(counts("22334455m66p77p88s"))
        )

    def test_structural_waits_for_ryanmen(self) -> None:
        waits = structural_waits(counts("123m456m789p5567s"))
        self.assertEqual(waits, [tile("5s"), tile("8s")])

    def test_structural_waits_for_kokushi_thirteen(self) -> None:
        waits = structural_waits(counts("19m19p19s1234567z"))
        self.assertEqual(len(waits), 13)

    def test_normalized_waits_require_yaku(self) -> None:
        # 副露后的无役形：不可和，也不可立直。
        melds = [Meld("pon", (tile("1m"),) * 3)]
        # 副露 111m 后，手中 10 张：456m 789p 234s + 单张 5s，单骑 5s。
        concealed = counts("456m789p234s5s")
        ctx = WinContext(tsumo=False, seat_wind=NONDEALER)
        self.assertEqual(normalized_waits(concealed, melds, ctx), [])
        # 自摸仍无役（门前清自摸和只对门前手成立）。
        ctx_tsumo = WinContext(tsumo=True, seat_wind=NONDEALER)
        self.assertEqual(normalized_waits(concealed, melds, ctx_tsumo), [])


class YakuTests(unittest.TestCase):
    def test_pinfu_and_menzen_tsumo(self) -> None:
        hand = counts("123m456m789p55p234s")
        win = evaluate_win(
            hand,
            [],
            tile("2s"),
            WinContext(tsumo=True, seat_wind=NONDEALER),
        )
        self.assertIsNotNone(win)
        assert win is not None
        self.assertEqual(yaku_names(win), {"门前清自摸和", "平和"})
        self.assertEqual((win.han, win.fu, win.points), (2, 20, 1500))

    def test_riichi_ippatsu_pinfu_tsumo(self) -> None:
        hand = counts("123m456m789p55p234s")
        win = evaluate_win(
            hand,
            [],
            tile("2s"),
            WinContext(
                tsumo=True,
                riichi=True,
                ippatsu=True,
                seat_wind=NONDEALER,
            ),
        )
        assert win is not None
        self.assertEqual(
            yaku_names(win), {"立直", "一发", "门前清自摸和", "平和"}
        )
        self.assertEqual((win.han, win.fu, win.points), (4, 20, 5200))

    def test_closed_ron_without_yaku_is_invalid(self) -> None:
        hand = counts("123m456m789p111s22z")
        self.assertIsNone(
            evaluate_win(
                hand,
                [],
                tile("1s"),
                WinContext(tsumo=False, seat_wind=NONDEALER),
            )
        )
        win = evaluate_win(
            hand,
            [],
            tile("1s"),
            WinContext(tsumo=True, seat_wind=NONDEALER),
        )
        self.assertIsNotNone(win)
        assert win is not None
        self.assertEqual(yaku_names(win), {"门前清自摸和"})
        self.assertEqual((win.han, win.fu), (1, 30))

    def test_chiitoitsu_and_tanyao(self) -> None:
        hand = counts("22334455m66p77p88s")
        win = evaluate_win(
            hand,
            [],
            tile("8s"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertEqual(yaku_names(win), {"七对子", "断幺九"})
        self.assertEqual((win.han, win.fu, win.points), (3, 25, 3200))

        win_tsumo = evaluate_win(
            hand,
            [],
            tile("8s"),
            WinContext(tsumo=True, seat_wind=NONDEALER),
        )
        assert win_tsumo is not None
        self.assertEqual((win_tsumo.han, win_tsumo.fu, win_tsumo.points), (4, 25, 6400))

    def test_kokushi(self) -> None:
        win = evaluate_win(
            counts("119m19p19s1234567z"),
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertEqual(win.yakuman, ("国士无双",))
        self.assertEqual(win.points, 32000)
        self.assertEqual(win.limit, "役满")

    def test_double_wind_dealer(self) -> None:
        hand = counts("123m456m789p111z22z")
        win = evaluate_win(
            hand,
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=DEALER),
        )
        assert win is not None
        self.assertEqual(yaku_names(win), {"场风 东", "自风 东"})
        self.assertEqual((win.han, win.fu, win.points), (2, 40, 3900))

    def test_iipeikou_and_sanshoku_and_ittsuu(self) -> None:
        iipeikou = evaluate_win(
            counts("112233m456p789s55p"),
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert iipeikou is not None
        self.assertTrue({"一杯口", "平和"} <= yaku_names(iipeikou))

        sanshoku = evaluate_win(
            counts("123m123p123s456m77p"),
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert sanshoku is not None
        self.assertIn("三色同顺", yaku_names(sanshoku))

        ittsuu = evaluate_win(
            counts("123m456m789m123p55s"),
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert ittsuu is not None
        self.assertIn("一气通贯", yaku_names(ittsuu))

    def test_flush_and_mangan_cap(self) -> None:
        win = evaluate_win(
            counts("123m456m789m123m55m"),
            [],
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertIn("清一色", yaku_names(win))
        self.assertGreaterEqual(win.han, 10)
        self.assertEqual(win.limit, "倍满")
        self.assertEqual(win.points, 16000)

    def test_yakuman_combination(self) -> None:
        win = evaluate_win(
            counts("111z222z333z444z55z"),
            [],
            tile("5z"),
            WinContext(tsumo=True, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertEqual(
            set(win.yakuman), {"字一色", "大四喜", "四暗刻"}
        )
        self.assertEqual(win.points, 96000)

    def test_daisangen(self) -> None:
        win = evaluate_win(
            counts("123m555z666z777z22z"),
            [],
            tile("1m"),
            WinContext(tsumo=True, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertEqual(win.yakuman, ("大三元",))

    def test_open_hand_without_yaku(self) -> None:
        melds = [Meld("pon", (tile("1m"),) * 3)]
        win = evaluate_win(
            counts("456m789p234s55s"),
            melds,
            tile("2s"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        self.assertIsNone(win)

    def test_open_yakuhai(self) -> None:
        melds = [Meld("pon", (tile("1z"),) * 3)]
        win = evaluate_win(
            counts("123m456m789p55s"),
            melds,
            tile("1m"),
            WinContext(tsumo=False, seat_wind=NONDEALER),
        )
        assert win is not None
        self.assertEqual(yaku_names(win), {"场风 东"})
        self.assertEqual((win.han, win.fu, win.points), (1, 30, 1000))

    def test_dora_and_ura(self) -> None:
        hand = counts("123m456m789p55p234s")
        # 1m 指示牌 -> 2m 宝牌×1；4p 指示牌 -> 5p 宝牌×2；
        # 3s 里指示牌 -> 4s 里宝牌×1。
        win = evaluate_win(
            hand,
            [],
            tile("2s"),
            WinContext(
                tsumo=True,
                riichi=True,
                seat_wind=NONDEALER,
                dora_indicators=(tile("1m"), tile("4p")),
                ura_indicators=(tile("3s"),),
            ),
        )
        assert win is not None
        self.assertEqual((win.dora, win.ura), (3, 1))
        self.assertEqual(win.han, 7)
        self.assertEqual(win.limit, "跳满")


class PointTests(unittest.TestCase):
    def test_ron_values(self) -> None:
        cases = [
            ((4, 30, False, False, 0), 7700),
            ((4, 40, False, False, 0), 8000),
            ((3, 60, False, False, 0), 7700),
            ((5, 30, False, False, 0), 8000),
            ((6, 30, False, False, 0), 12000),
            ((8, 30, False, False, 0), 16000),
            ((11, 30, False, False, 0), 24000),
            ((13, 30, False, False, 0), 32000),
            ((5, 30, True, False, 0), 12000),
            ((8, 30, True, False, 0), 24000),
            ((13, 30, True, False, 0), 48000),
        ]
        for (han, fu, dealer, tsumo, yakuman), expected in cases:
            with self.subTest(han=han, fu=fu, dealer=dealer, tsumo=tsumo):
                self.assertEqual(
                    _score_points(han, fu, dealer, tsumo, yakuman)[0],
                    expected,
                )

    def test_tsumo_values(self) -> None:
        cases = [
            ((4, 30, False, True, 0), 7900),
            ((5, 30, False, True, 0), 8000),
            ((6, 30, False, True, 0), 12000),
            ((5, 30, True, True, 0), 12000),
            ((8, 30, True, True, 0), 24000),
        ]
        for (han, fu, dealer, tsumo, yakuman), expected in cases:
            with self.subTest(han=han, fu=fu, dealer=dealer):
                self.assertEqual(
                    _score_points(han, fu, dealer, tsumo, yakuman)[0],
                    expected,
                )

    def test_yakuman_values(self) -> None:
        self.assertEqual(_score_points(0, 0, False, False, 1)[0], 32000)
        self.assertEqual(_score_points(0, 0, True, False, 1)[0], 48000)
        self.assertEqual(_score_points(0, 0, False, True, 1)[0], 32000)
        self.assertEqual(_score_points(0, 0, True, True, 1)[0], 48000)
        self.assertEqual(_score_points(0, 0, False, False, 2)[0], 64000)


if __name__ == "__main__":
    unittest.main()
