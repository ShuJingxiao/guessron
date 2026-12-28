"""副露牌面摆放规则测试。"""
from __future__ import annotations

import unittest

from guessron.mahjong import Meld
from guessron.ui.app import App


class MeldGeometryTests(unittest.TestCase):
    TILE_W = 26
    TILE_H = 36

    def geometry(self, meld: Meld):
        return App._meld_geometry(meld, self.TILE_W, self.TILE_H)

    def test_ankan_outer_tiles_are_backs(self) -> None:
        pieces = self.geometry(Meld("ankan", (5, 5, 5, 5)))
        self.assertEqual(len(pieces), 4)
        self.assertEqual([p["back"] for p in pieces], [True, False, False, True])
        self.assertTrue(all(not p["rotated"] for p in pieces))
        self.assertEqual(
            sorted(p["x"] for p in pieces),
            [0, self.TILE_W + 1, 2 * (self.TILE_W + 1), 3 * (self.TILE_W + 1)],
        )

    def test_chi_has_called_tile_horizontal_in_middle(self) -> None:
        # 吃 1-2-3，对家打出 2；中间必须是 2 且横放。
        pieces = self.geometry(Meld("chi", (1, 2, 3), called_tile=2))
        self.assertEqual([p["tile"] for p in pieces], [1, 2, 3])
        self.assertFalse(pieces[0]["rotated"])
        self.assertTrue(pieces[1]["rotated"])
        self.assertTrue(pieces[1]["rotate_left"])
        self.assertFalse(pieces[2]["rotated"])
        self.assertEqual(pieces[1]["w"], self.TILE_H)
        self.assertEqual(pieces[1]["h"], self.TILE_W)
        self.assertAlmostEqual(pieces[1]["y"], self.TILE_H - self.TILE_W)

    def test_pon_has_horizontal_middle_tile(self) -> None:
        pieces = self.geometry(Meld("pon", (5, 5, 5)))
        self.assertEqual(len(pieces), 3)
        self.assertEqual([p["rotated"] for p in pieces], [False, True, False])
        self.assertTrue(pieces[1]["rotate_left"])
        self.assertFalse(any(p["back"] for p in pieces))

    def test_open_and_added_kan_stack_horizontal_tile_above_middle(self) -> None:
        for meld in (
            Meld("kan", (5, 5, 5, 5)),
            Meld("kakan", (5, 5, 5, 5), called_tile=5),
        ):
            pieces = self.geometry(meld)
            self.assertEqual(len(pieces), 4)
            self.assertEqual([p["rotated"] for p in pieces], [False, True, False, True])
            self.assertTrue(pieces[1]["rotate_left"])
            self.assertTrue(pieces[3]["rotate_left"])
            base_mid = pieces[1]
            extra = pieces[3]
            self.assertEqual(extra["w"], self.TILE_H)
            self.assertEqual(extra["h"], self.TILE_W)
            self.assertAlmostEqual(base_mid["y"], self.TILE_H - self.TILE_W)
            self.assertLess(extra["y"], base_mid["y"])
            self.assertEqual(extra["x"], base_mid["x"])

    def test_width_accounts_for_horizontal_tiles(self) -> None:
        self.assertEqual(
            App._meld_width(Meld("chi", (1, 2, 3), called_tile=2), 26, 36),
            2 * 26 + 36 + 2,
        )
        self.assertEqual(
            App._meld_width(Meld("ankan", (5, 5, 5, 5)), 26, 36),
            4 * 26 + 3,
        )

    def test_hand_tile_width_is_stable_across_draws_and_melds(self) -> None:
        app = App.__new__(App)
        plain = app._hand_meld_layout(1400, list(range(14)), 0, [])
        no_drawn = app._hand_meld_layout(1400, list(range(13)), None, [])
        with_meld = app._hand_meld_layout(
            1400,
            list(range(11)),
            0,
            [{"kind": "pon", "tiles": [0, 0, 0]}],
        )
        self.assertEqual(plain["tile_w"], no_drawn["tile_w"])
        self.assertEqual(plain["tile_w"], with_meld["tile_w"])

    def test_meld_gap_is_wider_than_drawn_tile_gap(self) -> None:
        app = App.__new__(App)
        layout = app._hand_meld_layout(
            1400,
            list(range(11)),
            0,
            [{"kind": "pon", "tiles": [0, 0, 0]}],
        )
        self.assertGreater(layout["meld_gap"], layout["drawn_gap"])

    def test_river_row_capacity_is_three_times_old_width(self) -> None:
        self.assertEqual(App._river_capacity(900, 32), 24)
        self.assertEqual(App._river_capacity(556, 32), 15)


if __name__ == "__main__":
    unittest.main()
