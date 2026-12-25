from pathlib import Path

from backend.agent.main_agent import _seed_activity_counts
from backend.agent.task_verification import find_external_local_assets, standalone_html_issues


def test_find_external_local_assets_ignores_cdn_and_data():
    html = (
        '<link rel="stylesheet" href="https://cdn.example.com/a.css">'
        '<script src="https://cdn.example.com/vue.js"></script>'
        '<script src="game.js?v=2"></script>'
        '<link rel="stylesheet" href="./css/style.css">'
        '<script>const x = 1;</script>'
    )
    assert find_external_local_assets(html) == ["game.js", "./css/style.css"]


def test_standalone_html_issues_flags_external_game_js(tmp_path):
    (tmp_path / "game.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "airwar.html").write_text('<canvas id="game"></canvas><script src="game.js"></script>', encoding="utf-8")
    issues = standalone_html_issues(str(tmp_path), ["airwar.html"])
    assert len(issues) == 1 and "game.js" in issues[0] and "黑屏" in issues[0]


def test_standalone_html_issues_passes_inline_and_missing_external(tmp_path):
    (tmp_path / "ok.html").write_text('<canvas id="game"></canvas><script>let a=1;</script>', encoding="utf-8")
    (tmp_path / "broken.html").write_text('<script src="missing.js"></script>', encoding="utf-8")
    assert standalone_html_issues(str(tmp_path), ["ok.html"]) == []
    issues = standalone_html_issues(str(tmp_path), ["broken.html"])
    assert len(issues) == 1 and "missing.js" in issues[0]




def test_seed_activity_counts_restores_resume_work_and_edits():
    msgs = [
        {"role": "assistant", "tool_calls": [
            {"id": "c1", "function": {"name": "write_file", "arguments": "{}"}},
            {"id": "c2", "function": {"name": "edit_file", "arguments": "{}"}},
            {"id": "c3", "function": {"name": "run_shell", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "ok": True, "content": "ok"},
        {"role": "tool", "tool_call_id": "c2", "ok": False, "content": "failed"},
        {"role": "tool", "tool_call_id": "c3", "ok": True, "content": "ok"},
        {"role": "assistant", "tool_calls": [{"id": "c4", "function": {"name": "final_answer", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c4", "ok": True, "content": "ok"},
    ]
    w, e = _seed_activity_counts(msgs)
    assert (w, e) == (2, 1)
    assert _seed_activity_counts([]) == (0, 0)



def test_estimate_tokens_ascii_code_not_overcounted():
    from backend.agent.main_agent import MainAgent
    ag = MainAgent.__new__(MainAgent)
    code_msg = [{"role": "tool", "content": "const x = 123; function foo() { return x + 1; }\n" * 50}]
    cn_msg = [{"role": "user", "content": "请帮我检查这个文件里的错误"}]
    # 3600 字符纯 ASCII 代码实际约 1100 token，旧算法估成 3600+
    est_code = ag._estimate_tokens(code_msg)
    assert est_code < len(code_msg[0]["content"]) * 0.4
    # 中文仍按接近 1 字 1 token 估算
    assert ag._estimate_tokens(cn_msg) == len(cn_msg[0]["content"])
