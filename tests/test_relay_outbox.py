"""relay 断线补发（outbox）：手机短暂掉线时不能让终态事件彻底消失。

最容易踩的坑是"缓存所有事件"——流式 token 每分钟几百条，
真按这个思路写，重连后手机会被灌一脸过期碎片，还会把队列挤爆。
所以这里明确断言：只缓存终态，只补发终态，发不出去就留着。
"""
import asyncio
import json

import pytest

from backend.api import relay_client as rc


class FakeWS:
    """够用的假 websocket：记录收到的帧，可配置第几次发送开始失败。"""

    def __init__(self, fail_after=None):
        self.sent = []
        self.closed = False
        self.fail_after = fail_after

    async def send(self, raw):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise ConnectionError("模拟发送失败")
        self.sent.append(raw)


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """每个用例前后都把模块级单例清干净，避免用例互相污染。"""
    rc._outbox.clear()
    monkeypatch.setattr(rc, "_ws", None)
    yield
    rc._outbox.clear()
    rc._ws = None


def _types(ws):
    return [json.loads(raw)["type"] for raw in ws.sent]


class TestOutbox:
    def test_offline_caches_only_terminal_events(self):
        async def go():
            # 没连接时发一堆：终态的进队列，流式的直接丢
            await rc.send_to_phone({"type": "token", "text": "a"})
            await rc.send_to_phone({"type": "tool_call", "name": "read_file"})
            await rc.send_to_phone({"type": "task_end", "task_id": "t1"})
            await rc.send_to_phone({"type": "error", "message": "boom"})
            await rc.send_to_phone({"type": "tool_confirm", "request_id": "r1"})

        asyncio.run(go())
        assert [e["type"] for e in rc._outbox] == ["task_end", "error", "tool_confirm"]

    def test_flush_replays_in_order_and_clears(self, monkeypatch):
        async def go():
            await rc.send_to_phone({"type": "task_end", "task_id": "t1"})
            await rc.send_to_phone({"type": "error", "message": "boom"})
            ws = FakeWS()
            monkeypatch.setattr(rc, "_ws", ws)
            await rc._flush_outbox()
            return ws

        ws = asyncio.run(go())
        assert _types(ws) == ["task_end", "error"]
        assert len(rc._outbox) == 0

    def test_flush_keeps_events_when_send_fails(self, monkeypatch):
        """发不出去不能丢：下次重连还要接着补。"""
        async def go():
            await rc.send_to_phone({"type": "task_end", "task_id": "t1"})
            await rc.send_to_phone({"type": "task_end", "task_id": "t2"})
            ws = FakeWS(fail_after=1)
            monkeypatch.setattr(rc, "_ws", ws)
            await rc._flush_outbox()
            return ws

        ws = asyncio.run(go())
        assert _types(ws) == ["task_end"]
        # 第一条发成功了才出队，剩下的留着
        assert [e["task_id"] for e in rc._outbox] == ["t2"]

    def test_connected_sends_directly_without_queueing(self, monkeypatch):
        async def go():
            ws = FakeWS()
            monkeypatch.setattr(rc, "_ws", ws)
            await rc.send_to_phone({"type": "token", "text": "hi"})
            return ws

        ws = asyncio.run(go())
        assert _types(ws) == ["token"]
        assert len(rc._outbox) == 0

    def test_closed_socket_falls_back_to_queue(self, monkeypatch):
        """websocket 已关闭时要走队列，不能抛到调用方。"""
        async def go():
            ws = FakeWS()
            ws.closed = True
            monkeypatch.setattr(rc, "_ws", ws)
            await rc.send_to_phone({"type": "agent_finished"})
            return ws

        ws = asyncio.run(go())
        assert ws.sent == []
        assert [e["type"] for e in rc._outbox] == ["agent_finished"]

    def test_outbox_is_bounded(self):
        async def go():
            for i in range(rc._outbox.maxlen + 20):
                await rc.send_to_phone({"type": "task_end", "task_id": f"t{i}"})

        asyncio.run(go())
        assert len(rc._outbox) == rc._outbox.maxlen
        # 丢的是最老的，保留最近的
        assert rc._outbox[-1]["task_id"] == f"t{rc._outbox.maxlen + 19}"

    def test_flush_noop_without_connection(self):
        async def go():
            await rc.send_to_phone({"type": "task_end", "task_id": "t1"})
            await rc._flush_outbox()  # _ws 为 None

        asyncio.run(go())
        assert len(rc._outbox) == 1
