"""断线期间待审批补发 + 删除对话时清理孤儿图片"""
import asyncio
import json
import os
import time

from backend.api.ws import ConnectionManager


class FakeWS:
    def __init__(self):
        self.sent = []

    async def accept(self):
        pass

    async def send_json(self, msg):
        self.sent.append(msg)


def test_pending_confirm_resent_on_reconnect():
    async def scenario():
        m = ConnectionManager()
        m.remember_confirm(
            "phone",
            {"request_id": "r1", "tool_name": "run_command", "tool_args": {}, "description": "跑命令"},
        )
        # 断线时"发送"没有连接，什么也不会发生
        await m.send_message("phone", {"type": "tool_confirm", "request_id": "r1"})

        # 人回来了：重连后自动补发，前端才能重新弹审批框
        ws = FakeWS()
        await m.connect(ws, "phone")
        await m.resend_pending_confirm("phone")
        resent = [x for x in ws.sent if x["type"] == "tool_confirm"]
        assert resent, "重连后没有补发待审批"
        assert resent[-1]["request_id"] == "r1"
        assert resent[-1]["resumed"] is True

    asyncio.run(scenario())


def test_pending_confirm_cleared_after_answer():
    async def scenario():
        m = ConnectionManager()
        m.remember_confirm("phone", {"request_id": "r2", "tool_name": "x"})
        m.forget_confirm("phone", "r2")
        ws = FakeWS()
        await m.connect(ws, "phone")
        await m.resend_pending_confirm("phone")
        assert all(x["type"] != "tool_confirm" for x in ws.sent)

    asyncio.run(scenario())


def test_cleanup_orphan_uploads(tmp_path, monkeypatch):
    from backend.api import rest as rest_mod

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    keep = uploads / "keep.png"
    orphan = uploads / "orphan.png"
    for f in (keep, orphan):
        f.write_bytes(b"x")

    (tasks / "t1.json").write_text(
        json.dumps({"messages": [{"role": "user", "content": "看这张", "images": ["pomeloz://uploads/keep.png"]}]}),
        encoding="utf-8",
    )
    old = time.time() - 3 * 86400
    os.utime(orphan, (old, old))

    monkeypatch.setattr(rest_mod.settings, "data_dir", tmp_path, raising=False)
    rest_mod._cleanup_orphan_uploads("t1")

    assert keep.exists()        # 还有对话在用，留着
    assert not orphan.exists()  # 没引用 + 不是今天刚传的 → 清掉
