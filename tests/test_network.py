"""房主内嵌服务与同学端的集成测试（只用本机回环地址）。"""
from __future__ import annotations

import time
import unittest

from guessron.engine import EngineError
from guessron.network.client import RoomClient
from guessron.network.room import HostRoom
from guessron.tiles import parse_tiles


class NetworkHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.rooms: list[HostRoom] = []
        self.clients: list[RoomClient] = []

    def tearDown(self) -> None:
        for client in self.clients:
            try:
                client.close()
            except Exception:
                pass
        for room in self.rooms:
            try:
                room.close()
            except Exception:
                pass

    def make_room(self, *, seed: int = 7, dealer: int = 0) -> HostRoom:
        room = HostRoom(
            "房主",
            bind_host="127.0.0.1",
            port=0,
            seed=seed,
            initial_dealer=dealer,
        )
        self.rooms.append(room)
        return room

    def make_client(self, room: HostRoom, name: str = "同学") -> RoomClient:
        client = RoomClient(
            f"ws://127.0.0.1:{room.port}",
            room.token,
            name,
        )
        self.clients.append(client)
        return client

    def pump(
        self,
        room: HostRoom,
        condition,
        *,
        clients: list[RoomClient] | None = None,
        timeout: float = 5.0,
    ) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            room.poll()
            for client in clients or []:
                client.event_list()
            if condition():
                return
            time.sleep(0.005)
        raise AssertionError("等待网络状态超时")

    def join_and_start(
        self,
        room: HostRoom,
        client: RoomClient,
        *,
        dealer: int = 0,
    ) -> None:
        self.pump(
            room,
            lambda: room.guest_conn is not None and client.lobby is not None,
            clients=[client],
        )
        client.send_ready(True)
        self.pump(room, lambda: room.guest_ready, clients=[client])
        room.set_host_ready(True)
        self.pump(
            room,
            lambda: room.started
            and client.view is not None
            and client.version == room.version,
            clients=[client],
        )


class NetworkTests(NetworkHarness):
    def test_join_ready_start_and_views(self) -> None:
        room = self.make_room(dealer=0)
        client = self.make_client(room)
        client.connect()
        self.join_and_start(room, client)

        self.assertEqual(room.guest_name, "同学")
        self.assertEqual(room.host_name, "房主")
        assert client.view is not None
        assert room.host_view is not None
        self.assertEqual(client.view["viewer"], 1)
        self.assertEqual(room.host_view["viewer"], 0)
        self.assertFalse(client.view["handoff"])
        self.assertFalse(room.host_view["handoff"])
        self.assertIsNone(client.view["players"][0]["hand"])
        self.assertIsNotNone(client.view["players"][1]["hand"])
        self.assertIsNotNone(room.host_view["players"][0]["hand"])
        self.assertIsNone(room.host_view["players"][1]["hand"])
        # 不是行动方时，不发送动作列表和弃牌预览。
        self.assertEqual(client.view["pending"]["player"], 0)
        self.assertEqual(client.view["pending"]["actions"], {})
        self.assertNotIn("discard_previews", client.view["pending"])
        self.assertIn("discard_previews", room.host_view["pending"])
        self.assertNotIn("waits", client.view)
        self.assertEqual(client.version, room.version)
        self.assertEqual(client.view["online"]["seat"], 1)
        self.assertTrue(room.host_view["online"]["guest_online"])

    def test_guest_action_and_invalid_messages(self) -> None:
        room = self.make_room(dealer=1)
        client = self.make_client(room)
        client.connect()
        self.join_and_start(room, client)

        assert client.view is not None
        self.assertEqual(client.view["pending"]["player"], 1)
        self.assertIn("discard_previews", client.view["pending"])
        hand = client.view["players"][1]["hand"]
        assert hand
        old_version = room.version
        client.send_action({"type": "discard", "tile": hand[0], "declare": None, "tsumogiri": None})
        self.pump(room, lambda: room.version > old_version, clients=[client])
        self.pump(room, lambda: client.version == room.version, clients=[client])

        # 过期版本不会改变牌局。
        saved_version = client.version
        client.version = max(0, saved_version - 1)
        before = room.version
        client.send_action({"type": "respond", "action": "skip"})
        self.pump(room, lambda: "状态已更新" in client.last_error, clients=[client])
        self.assertEqual(room.version, before)
        client.version = saved_version

        # 非当前行动方的动作由引擎拒绝。
        before = room.version
        client.send_action({"type": "tsumo"})
        self.pump(
            room,
            lambda: "不可" in client.last_error,
            clients=[client],
        )
        self.assertEqual(room.version, before)

    def test_reconnect_restores_same_game(self) -> None:
        room = self.make_room(dealer=0)
        client = self.make_client(room)
        client.connect()
        self.join_and_start(room, client)
        assert client.view is not None
        version_before = room.version
        hand_before = list(client.view["players"][1]["hand"])
        client.disconnect()
        self.pump(room, lambda: room.guest_conn is None)
        assert room.host_view is not None
        self.assertFalse(room.host_view["online"]["guest_online"])

        replacement = self.make_client(room, "同学")
        replacement.connect()
        self.pump(
            room,
            lambda: replacement.view is not None and room.guest_conn is not None,
            clients=[replacement],
        )
        assert replacement.view is not None
        self.assertEqual(room.version, version_before)
        self.assertEqual(replacement.view["players"][1]["hand"], hand_before)
        self.assertEqual(replacement.view["viewer"], 1)
        self.assertTrue(room.host_view["online"]["guest_online"])

        # 同一个 RoomClient 对象重连也应恢复状态。
        replacement.reconnect()
        self.pump(
            room,
            lambda: replacement.view is not None
            and room.guest_conn is not None
            and replacement.version == room.version,
            clients=[replacement],
        )
        assert replacement.view is not None
        self.assertEqual(replacement.view["viewer"], 1)
        self.assertEqual(replacement.view["players"][1]["hand"], hand_before)

    def test_full_game_over_network(self) -> None:
        room = self.make_room(seed=11, dealer=0)
        client = self.make_client(room)
        client.connect()
        self.join_and_start(room, client)

        def send(player: int, action: dict) -> None:
            before = room.version
            if player == 0:
                room.host_action(action)
                self.pump(room, lambda: client.version == room.version, clients=[client])
            else:
                client.send_action(action)
                self.pump(room, lambda: room.version > before, clients=[client])
                self.pump(room, lambda: client.version == room.version, clients=[client])
            assert room.version >= before

        steps = 0
        while not room.engine.match_over:
            engine = room.engine
            assert engine is not None
            pending = engine.pending
            ptype = pending.get("type")
            if ptype == "turn":
                player = pending["player"]
                # 流局不消耗局数，若只自动摸切可能一直流局；
                # 这里强制给当前玩家一手有役和牌，验证 8 局制在网络端能正常终局。
                engine.players[player].hand = sorted(parse_tiles("123m123p123s111z22z"))
                engine.players[player].last_drawn = parse_tiles("2z")[0]
                send(player, {"type": "tsumo"})
            elif ptype == "response":
                send(pending["player"], {"type": "respond", "action": "skip"})
            elif ptype == "hand_over":
                # 双方分别确认下一局；服务器等两边都确认后才 advance。
                room.host_ready_next()
                self.pump(room, lambda: client.version == room.version, clients=[client])
                client.send_ready_next()
                self.pump(
                    room,
                    lambda: engine.pending.get("type") != "hand_over"
                    or room.engine.match_over,
                    clients=[client],
                )
            elif ptype == "b_guess":
                player = pending["player"]
                waits = engine.b["waits"] if engine.b else []
                used = set(engine.b["guesses"]) if engine.b else set()
                candidates = [tile for tile in list(waits) + list(range(34)) if tile not in used]
                send(player, {"type": "guess", "tile": candidates[0]})
            elif ptype == "b_draw":
                player = pending["player"]
                if engine._b_win(player) is not None:
                    action = {"type": "b_tsumo"}
                else:
                    action = {"type": "b_discard_drawn"}
                send(player, action)
            else:
                self.fail(f"未处理的网络牌局状态：{ptype}")
            steps += 1
            if steps > 2500:
                self.fail("网络牌局步数过多，疑似停滞")

        self.assertTrue(room.engine.match_result is not None)
        self.pump(
            room,
            lambda: client.view is not None
            and client.view.get("mode") == "match_over"
            and client.version == room.version,
            clients=[client],
        )
        assert client.view is not None
        self.assertEqual(client.view["mode"], "match_over")
        self.assertTrue(steps > 0)


if __name__ == "__main__":
    unittest.main()
