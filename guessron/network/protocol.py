"""联机协议的公共动作分发。房主是唯一执行这些动作的一方。"""
from __future__ import annotations

from typing import Any

from ..engine import EngineError, Game

PROTOCOL_VERSION = 1

ALLOWED_ACTIONS = frozenset(
    {
        "discard",
        "tsumo",
        "ankan",
        "kakan",
        "respond",
        "b_tsumo",
        "b_ankan",
        "b_discard_drawn",
        "guess",
    }
)


def _require_int(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise EngineError(f"{name} 必须是整数")
    return value


def apply_action(game: Game, action: Any) -> None:
    """把客户端动作交给权威 Game 执行；格式错误转成 EngineError。"""
    if not isinstance(action, dict):
        raise EngineError("动作格式错误")
    kind = action.get("type")
    if kind not in ALLOWED_ACTIONS:
        raise EngineError("未知动作")
    try:
        if kind == "discard":
            declare = action.get("declare")
            if declare not in (None, "riichi", "tenpai"):
                raise EngineError("未知的宣言类型")
            tsumogiri = action.get("tsumogiri")
            if tsumogiri is not None and not isinstance(tsumogiri, bool):
                raise EngineError("摸切标记格式错误")
            game.discard(
                _require_int(action.get("tile"), "tile"),
                declare,
                tsumogiri=tsumogiri,
            )
        elif kind == "tsumo":
            game.tsumo()
        elif kind == "ankan":
            game.ankan(_require_int(action.get("tile"), "tile"))
        elif kind == "kakan":
            game.kakan(_require_int(action.get("tile"), "tile"))
        elif kind == "respond":
            response = action.get("action")
            if response not in ("ron", "pon", "chi", "kan", "skip"):
                raise EngineError("未知的响应")
            chi = action.get("chi")
            if chi is not None:
                if not isinstance(chi, (list, tuple)) or len(chi) != 2:
                    raise EngineError("吃的牌格式错误")
                chi = (
                    _require_int(chi[0], "chi"),
                    _require_int(chi[1], "chi"),
                )
            game.respond(response, chi)
        elif kind == "b_tsumo":
            game.b_tsumo()
        elif kind == "b_ankan":
            game.b_ankan(_require_int(action.get("tile"), "tile"))
        elif kind == "b_discard_drawn":
            game.b_discard_drawn()
        elif kind == "guess":
            game.submit_guess(_require_int(action.get("tile"), "tile"))
    except EngineError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise EngineError("动作格式错误") from exc


__all__ = ["PROTOCOL_VERSION", "ALLOWED_ACTIONS", "apply_action"]
