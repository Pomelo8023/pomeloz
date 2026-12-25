from backend.agent.main_agent import _wrap_up_tools_filter, _summarize_real_actions


def test_wrap_up_tools_filter_removes_read_and_shell():
    tools = [
        {"type": "function", "function": {"name": "read_file"}},
        {"type": "function", "function": {"name": "run_shell"}},
        {"type": "function", "function": {"name": "build_web_apk"}},
        {"type": "function", "function": {"name": "send_file_to_user"}},
        {"type": "function", "function": {"name": "final_answer"}},
    ]
    assert _wrap_up_tools_filter(tools, False) == tools
    active = _wrap_up_tools_filter(tools, True)
    names = [t["function"]["name"] for t in active]
    assert names == ["build_web_apk", "send_file_to_user", "final_answer"]


def test_summarize_real_actions_counts_and_sent_files():
    msgs = [
        {"role": "user", "content": "做个飞机大战发给我"},
        {"role": "assistant", "tool_calls": [
            {"id": "1", "function": {"name": "write_file", "arguments": '{"path":"g.html"}'}},
            {"id": "2", "function": {"name": "send_file_to_user", "arguments": '{"path":"g.html"}'}},
        ]},
        {"role": "tool", "tool_call_id": "1", "ok": True, "content": "ok"},
        {"role": "tool", "tool_call_id": "2", "ok": True, "content": '{"type":"file_delivery","files":[{"name":"g.html"}]}'},
    ]
    s = _summarize_real_actions(msgs)
    assert "write_file×1" in s and "send_file_to_user×1" in s and "g.html" in s and "已成功发送" in s
