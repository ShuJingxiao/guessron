"""立直/听牌宣言按钮与选牌状态测试。"""
from __future__ import annotations

import unittest

from guessron.ui.app import App


def preview(*, riichi: bool = False, tenpai: bool = False) -> dict:
    return {"can_riichi": riichi, "can_tenpai": tenpai}


class PreviewEngine:
    def __init__(self, previews: dict[int, dict]) -> None:
        self.previews = previews

    def preview_discard(self, tile: int) -> dict:
        return self.previews[tile]


class DeclarationUITests(unittest.TestCase):
    def make_app(self, previews: dict[int, dict]) -> App:
        app = App.__new__(App)
        app.engine = PreviewEngine(previews)
        app.declare_mode = None
        app.declare_eligible = set()
        app.discard_mode = "single"
        app.hover_key = None
        app.hover_tile = None
        app.hover_from_drawn = False
        app.selected_tile = None
        app.selected_from_drawn = False
        app.selected_key = None
        return app

    @staticmethod
    def make_view(hand: list[int]) -> dict:
        return {
            "pending": {"type": "turn", "player": 0, "actions": {}},
            "viewer": 0,
            "players": [
                {"hand": hand, "last_drawn": None},
                {"hand": []},
            ],
        }

    def test_buttons_only_when_a_discard_can_declare(self) -> None:
        view = self.make_view([0, 1, 2, 2])
        app = self.make_app(
            {0: preview(riichi=True, tenpai=True), 1: preview(), 2: preview(tenpai=True)}
        )
        self.assertEqual(app._declaration_eligible(view, "riichi"), {0})
        self.assertEqual(app._declaration_eligible(view, "tenpai"), {0, 2})
        items, _ = app._action_items(view)
        self.assertEqual([item["text"] for item in items], ["立直", "听牌宣言"])

        no_declare = self.make_app({0: preview(), 1: preview(), 2: preview()})
        items, _ = no_declare._action_items(view)
        self.assertEqual(items, [])

    def test_declare_mode_limits_and_cancels(self) -> None:
        view = self.make_view([0, 1, 2, 2])
        app = self.make_app(
            {0: preview(riichi=True, tenpai=True), 1: preview(), 2: preview(tenpai=True)}
        )
        app.declare_mode = "riichi"
        items, _ = app._action_items(view)
        self.assertEqual([item["text"] for item in items], ["取消立直"])
        self.assertEqual(app.declare_eligible, {0})

        app.declare_mode = "tenpai"
        items, _ = app._action_items(view)
        self.assertEqual([item["text"] for item in items], ["取消听牌宣言"])
        self.assertEqual(app.declare_eligible, {0, 2})

        app.declare_mode = "riichi"
        app.engine = PreviewEngine({0: preview(), 1: preview(), 2: preview()})
        items, _ = app._action_items(view)
        self.assertIsNone(app.declare_mode)
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
