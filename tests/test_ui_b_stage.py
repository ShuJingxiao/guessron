"""B 阶段自动摸切判定测试。"""
from __future__ import annotations

import unittest

from guessron.ui.app import App


class AutoDiscardDecisionTests(unittest.TestCase):
    def make_view(
        self,
        *,
        viewer: int = 0,
        actions: dict | None = None,
    ) -> dict:
        return {
            "viewer": viewer,
            "pending": {
                "type": "b_draw",
                "player": 0,
                "tile": 0,
                "actions": (
                    {"batch_draws": 1}
                    if actions is None
                    else {"batch_draws": 1, **actions}
                ),
            },
            "b": {"batch_index": 0},
        }

    def test_only_auto_discards_when_actor_has_no_action(self) -> None:
        app = App.__new__(App)
        self.assertIsNotNone(app._b_draw_auto_key(self.make_view()))
        self.assertIsNotNone(
            app._b_draw_auto_key(self.make_view(viewer=0, actions={"tsumo": False, "ankan": []}))
        )
        self.assertIsNone(
            app._b_draw_auto_key(self.make_view(actions={"tsumo": True}))
        )
        self.assertIsNone(
            app._b_draw_auto_key(self.make_view(actions={"ankan": [0]}))
        )
        self.assertIsNone(app._b_draw_auto_key(self.make_view(viewer=1)))

        first = app._b_draw_auto_key(self.make_view())
        second = app._b_draw_auto_key(
            self.make_view(actions={"batch_draws": 2})
        )
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
