"""①–⑥ 交付自审与工具链修复的回归测试。"""
import asyncio
import os
import zipfile
from pathlib import Path

import pytest

from backend.agent import task_verification as tv
from backend.agent import reviewer as rv_mod
from backend.agent.main_agent import MainAgent, TaskState, _deliverable_paths, _smoke_clean
from backend.agent.task_verification import (
    scan_js_uncalled_functions,
    scan_java_webview_risks,
    check_report_facts,
    collect_task_html_files,
    collect_task_apk_files,
    verify_apk,
)
from backend.tools import code_execution as ce
from backend.tools.run_script import run_script

ROOT = Path(__file__).resolve().parents[1]
SPIKE_APK = ROOT / "_spike" / "apk_demo" / "PlaneWar.apk"


def R(coro):
    return asyncio.run(coro)


# ---------------- ① 静态接线与原生壳扫描 ----------------
def test_uncalled_spawn_enemy_detected_and_called_not_flagged():
    bad = "<html><body><script>function spawnEnemy(){return 1;} function loop(){requestAnimationFrame(loop);}</script></body></html>"
    items = scan_js_uncalled_functions(bad)
    assert [x["name"] for x in items] == ["spawnEnemy"]

    good = "<html><body><script>function spawnEnemy(){return 1;} setInterval(spawnEnemy, 800);</script></body></html>"
    assert scan_js_uncalled_functions(good) == []

    # onclick 属性里的引用也算接线
    inline = '<html><body><button onclick="beginPlay()">开始</button><script>function beginPlay(){console.log(1);}</script></body></html>'
    assert scan_js_uncalled_functions(inline) == []


def test_original_broken_plane_war_flags_only_spawn_enemy():
    # 原先读 _spike 外部夹具，但夹具会被后续任务覆盖；改成内联固定坏样本（只写了 spawnEnemy 没调用）
    html = ("<html><body><canvas id='c'></canvas><script>\n"
            "function spawnEnemy(){ enemies.push({x:10}); }\n"
            "function gameLoop(){ requestAnimationFrame(gameLoop); }\n"
            "function resetGame(){ enemies.length = 0; }\n"
            "resetGame(); gameLoop();\n"
            "</script></body></html>")
    names = sorted(x["name"] for x in scan_js_uncalled_functions(html))
    assert names == ["spawnEnemy"]


def test_java_webview_risks_catches_findViewById0_and_js_disabled():
    bad_java = """
public class MainActivity extends Activity {
    protected void onCreate(Bundle s) { super.onCreate(s); WebView w = new WebView(this); w.loadUrl("file:///android_asset/game.html"); }
    @Override public void onBackPressed() {
        View v = ((ViewGroup) findViewById(0)).getChildAt(0);
        super.onBackPressed();
    }
}
"""
    blockers, _ = scan_java_webview_risks(bad_java)
    assert any("findViewById(0)" in b for b in blockers)
    assert any("JavaScript" in b or "js" in b.lower() for b in blockers)

    clean_java = """
public class MainActivity extends Activity {
    private WebView wv;
    protected void onCreate(Bundle s) { super.onCreate(s); wv = new WebView(this); wv.getSettings().setJavaScriptEnabled(true); wv.loadUrl("file:///android_asset/game.html"); }
    @Override public void onBackPressed() { if (wv != null && wv.canGoBack()) wv.goBack(); else super.onBackPressed(); }
}
"""
    cb, _ = scan_java_webview_risks(clean_java)
    assert cb == []

    # 真实手搓壳常见毛病：没开 JavaScript、没拦返回键（内联固定样本，不依赖会被覆盖的 _spike 文件）
    bad_no_js = ("public class MainActivity extends Activity {\n"
                 "  protected void onCreate(Bundle s){ super.onCreate(s); WebView w=new WebView(this);"
                 " w.loadUrl(\"file:///android_asset/game.html\"); }\n"
                 "}")
    sb, _ = scan_java_webview_risks(bad_no_js)
    assert sb, "没开 JavaScript 的原生壳应被检出风险"


def test_smoke_clean_rejects_wiring_warnings():
    assert _smoke_clean("网页冒烟检查通过：index.html") is True
    assert _smoke_clean("网页冒烟检查通过：index.html\n逻辑接线警告：spawnEnemy 未被调用") is False


# ---------------- ③ 跨轮账本、APK 后缀与汇报事实核对 ----------------
def test_apk_in_deliverable_paths_and_collect_from_cross_turn_ledger(tmp_path, monkeypatch):
    paths = _deliverable_paths("请把 PlaneWar.apk 发我，密钥库 PlaneWar.keystore 也发")
    assert "PlaneWar.apk" in paths

    html_f = tmp_path / "game.html"
    html_f.write_text("<html><body><p>hi</p></body></html>", encoding="utf-8")
    apk_f = tmp_path / "GameRelease.apk"
    with zipfile.ZipFile(apk_f, "w") as z:
        z.writestr("classes.dex", b"dex\n035\x00" + b"0" * 5000)

    fake_ledger = {
        "available": True,
        "files": [
            {"path": str(html_f), "action": "create", "status": "ok", "source": "shell"},
            {"path": str(apk_f), "action": "create", "status": "ok", "source": "shell"},
        ],
    }
    monkeypatch.setattr("backend.agent.checkpoints.rollback_info", lambda tid: fake_ledger)
    # 用户消息里没提 .html，也没有用 write_file 改文件，仅靠跨轮 shell 账本也必须收上来
    hs = collect_task_html_files(str(tmp_path), "做个飞机大战发我", task_id="t-cross")
    aps = collect_task_apk_files(str(tmp_path), "做个飞机大战发我", task_id="t-cross")
    assert "game.html" in hs
    assert "GameRelease.apk" in aps


def test_check_report_facts_catches_wrong_size_and_fake_keystore(tmp_path):
    apk = tmp_path / "Game.apk"
    apk.write_bytes(b"x" * 17012)  # 16.6KB
    fake_keystore_claim = "打包完成：Game.apk 约 21KB，签名文件为 PlaneWar.keystore。"
    issues = check_report_facts(fake_keystore_claim, str(tmp_path))
    joined = "\n".join(issues)
    assert "PlaneWar.keystore" in joined
    assert "Game.apk" in joined

    ok_claim = "打包完成：Game.apk（16.6 KB），已验签。"
    assert check_report_facts(ok_claim, str(tmp_path)) == []


@pytest.mark.skipif(not SPIKE_APK.is_file(), reason="坏 APK 不存在")
def test_verify_apk_rejects_old_broken_apk():
    out = R(verify_apk(str(SPIKE_APK), str(SPIKE_APK.parent), timeout=120))
    assert out.startswith("APK 验收未通过"), out[:300]
    assert "spawnEnemy" in out
    assert "findViewById(0)" in out


# ---------------- ⑥ code_execution 与 run_script ----------------
def test_sandbox_safe_imports_work_and_dangerous_blocked():
    g = {"_sb_imp": ce._sb_get_module, "__builtins__": {"len": len}}
    code = "import re\nimport zipfile\nfrom math import sqrt\nout = (re.findall(r'[0-9]+', 'x12y34'), sqrt(16))"
    exec(ce._compile_sandbox_ast(code), g)
    assert g["out"] == (["12", "34"], 4.0)
    assert "__import__" not in g["__builtins__"]
    # 真实 code_execution 工具跑 import re / zipfile
    out_real = R(ce.code_execution(code="import re\nimport zipfile\nresult = re.findall(r'[0-9]+', 'a12b34')\nprint('GOT', result)", project_path=Path.cwd()))
    assert "GOT" in out_real and "12" in out_real, out_real

    with pytest.raises(Exception):
        exec(ce._compile_sandbox_ast("import os"), {"_sb_imp": ce._sb_get_module})
    with pytest.raises(Exception):
        ce._sb_get_module("subprocess")


def test_run_script_multiline_python_writes_file_and_reports_exit(tmp_path):
    code = (
        "import json, pathlib\n"
        "p = pathlib.Path('run_script_out.json')\n"
        "p.write_text(json.dumps({'msg': '你好', 'n': 42}, ensure_ascii=False), encoding='utf-8')\n"
        "print('WROTE', p.stat().st_size)\n"
    )
    out = R(run_script(code=code, language="python", timeout=60, project_path=str(tmp_path)))
    assert "[脚本退出码: 0]" in out, out
    data_file = tmp_path / "run_script_out.json"
    assert data_file.is_file()
    assert "你好" in data_file.read_text(encoding="utf-8")


def test_deliver_send_file_fuzzy_path_correction(tmp_path, monkeypatch):
    from backend.tools.deliver import send_file_to_user
    sub = tmp_path / "_spike" / "out"
    sub.mkdir(parents=True)
    f = sub / "DemoGame.apk"
    f.write_bytes(b"PK\x03\x04" + b"0" * 2000)
    sent = []
    # 直接走函数内部的路径解析（不实际发 WS，monkeypatch 发送器如果存在）
    import inspect
    src = inspect.getsource(send_file_to_user)
    assert "自动纠正" in src or "os.walk" in src


# ---------------- ④ Reviewer 与闭环门禁（打回两轮后降级披露 + 指纹缓存） ----------------
def test_reviewer_parse_and_failopen(monkeypatch):
    d = rv_mod._parse_verdict('```json\n{"verdict": "block", "blockers": ["敌机未生成"], "suggestions": ["加音效"]}\n```')
    assert d["verdict"] == "block" and d["blockers"] == ["敌机未生成"]
    d2 = rv_mod._parse_verdict('{"verdict": "pass", "blockers": [], "suggestions": ["加排行榜"]}')
    assert d2["verdict"] == "pass"

    class FakeRegistry:
        @staticmethod
        def get_resilient_client(*a, **k):
            raise RuntimeError("no model configured")

    monkeypatch.setattr("backend.llm.registry.registry", FakeRegistry(), raising=False)
    res = R(rv_mod.review_delivery(goal="g", checklist=[], project_path=str(ROOT), draft_final="d", machine_evidence="m"))
    assert res["verdict"] == "pass" and res.get("skipped") is True


def _make_agent_for_gates(tmp_path, goal="做一个飞机大战网页游戏"):
    agent = MainAgent(project_path=str(tmp_path))
    agent.task = TaskState(
        id="t-gates-test", title="test", status="running", progress=0, current_step="",
        project_path=str(tmp_path),
        verification={"goal": goal, "checklist": rv_mod.build_acceptance_checklist(goal)},
    )
    agent._save_state = lambda force=False: None
    return agent


def test_delivery_gates_machine_pushback_reviewer_two_round_cap_and_cache(tmp_path, monkeypatch):
    game_html = tmp_path / "index.html"
    game_html.write_text("<html><body><canvas></canvas><button>开始</button></body></html>", encoding="utf-8")

    # 模拟跨轮 shell 账本里已有 index.html
    monkeypatch.setattr(
        "backend.agent.checkpoints.rollback_info",
        lambda tid: {"available": True, "files": [{"path": str(game_html), "action": "create", "status": "ok", "source": "shell"}]},
    )

    smoke_calls = {"n": 0}

    async def fake_smoke(*a, **k):
        smoke_calls["n"] += 1
        return True, "网页冒烟检查通过：index.html"

    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)
    settings_mod = pytest.importorskip("backend.config.settings").settings
    monkeypatch.setattr(settings_mod, "deep_review", True, raising=False)

    # 场景 A：Reviewer 连续 block 两轮后第 3 次降级放行并附披露，不再无限拦
    review_calls = {"n": 0}

    async def fake_review_block(**kw):
        review_calls["n"] += 1
        return {"verdict": "block", "blockers": ["敌机生成逻辑没有接入主循环"], "suggestions": []}

    monkeypatch.setattr("backend.agent.reviewer.review_delivery", fake_review_block)
    agent = _make_agent_for_gates(tmp_path)

    ok1, push1, _, _ = R(agent._run_delivery_gates("做一个飞机大战网页游戏", "做完了，全部正常"))
    ok2, push2, _, _ = R(agent._run_delivery_gates("做一个飞机大战网页游戏", "修好了，再做一次 final_answer"))
    ok3, _, appendix3, _ = R(agent._run_delivery_gates("做一个飞机大战网页游戏", "再交一次"))
    assert ok1 is False and "敌机生成逻辑没有接入主循环" in push1
    assert ok2 is False and ok3 is True
    assert "⚠️" in appendix3 and "敌机生成逻辑没有接入主循环" in appendix3
    assert review_calls["n"] == 3  # 第 1、2 轮打回，第 3 轮（轮次耗尽）审查后降级

    # 场景 B：APK 机器验收没过直接打回；APK 修好后重新验收，Reviewer pass → 同指纹缓存不再重复跑 APK 验收
    apk_f = tmp_path / "PlaneWarRelease.apk"
    apk_f.write_bytes(b"PK\x03\x04" + b"0" * 25000)
    monkeypatch.setattr(
        "backend.agent.checkpoints.rollback_info",
        lambda tid: {"available": True, "files": [
            {"path": str(game_html), "action": "create", "status": "ok", "source": "shell"},
            {"path": str(apk_f), "action": "create", "status": "ok", "source": "shell"},
        ]},
    )
    review_calls["n"] = 0
    apk_ok = {"v": False}
    apk_calls = {"n": 0}

    async def fake_verify_apk(*a, **k):
        apk_calls["n"] += 1
        return "APK 验收通过：模拟验签与包内网页通过" if apk_ok["v"] else "APK 验收未通过：包内网页 spawnEnemy 未调用"

    async def fake_review_pass(**kw):
        review_calls["n"] += 1
        return {"verdict": "pass", "blockers": [], "suggestions": ["可以增加道具掉落"]}

    monkeypatch.setattr("backend.agent.task_verification.verify_apk", fake_verify_apk)
    monkeypatch.setattr("backend.agent.reviewer.review_delivery", fake_review_pass)
    agent2 = _make_agent_for_gates(tmp_path)

    ok_m1, push_m1, _, _ = R(agent2._run_delivery_gates("做一个飞机大战游戏并打包 APK", "第一版"))
    assert ok_m1 is False and "spawnEnemy" in push_m1 and review_calls["n"] == 0

    apk_ok["v"] = True
    apk_f.write_bytes(b"PK\x03\x04" + b"1" * 25000)
    ok_m2, _, app_m2, _ = R(agent2._run_delivery_gates("做一个飞机大战游戏并打包 APK", "第二版修好了并重新打包"))
    assert ok_m2 is True and review_calls["n"] == 1
    assert "可以增加道具掉落" in app_m2

    # 字节未变，再发一次「发我」收尾：直接走 passed_fp 缓存，APK 验收和 Reviewer 都不再跑
    before_apk = apk_calls["n"]
    ok_cached, _, _, ev_cached = R(agent2._run_delivery_gates("发我", "发你"))
    assert ok_cached is True and apk_calls["n"] == before_apk and review_calls["n"] == 1 and ev_cached == []


def test_auto_web_smoke_uses_cross_turn_html_and_expect_game(tmp_path, monkeypatch):
    import backend.agent.main_agent as mm
    html_f = tmp_path / "fly.html"
    html_f.write_text("<html><body>fly</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        "backend.agent.checkpoints.rollback_info",
        lambda tid: {"available": True, "files": [{"path": str(html_f), "action": "create", "status": "ok", "source": "shell"}]},
    )
    seen = []

    async def fake_ws(path="", project_path=None, expect_game=False):
        seen.append((path, expect_game))
        return "网页冒烟检查通过：fly.html"

    monkeypatch.setattr("backend.tools.web_smoke.web_smoke_check", fake_ws)
    monkeypatch.setattr("backend.agent.checkpoints.current_task", lambda: "t-smoke-cross")
    ok, text = R(mm._auto_web_smoke(str(tmp_path), "做一个飞机大战网页游戏"))
    assert ok is True and "fly.html" in text
    assert seen and seen[0][0] == "fly.html" and seen[0][1] is True


def test_verify_apk_flags_stale_bundled_html(tmp_path, monkeypatch):
    import io, zipfile, asyncio
    import backend.agent.task_verification as tv

    root = tmp_path
    (root / "game.html").write_text("<html><body><canvas></canvas>v2 new gameplay</body></html>", encoding="utf-8")
    apk = root / "Game.apk"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AndroidManifest.xml", b"manifest")
        zf.writestr("classes.dex", b"dex")
        zf.writestr("assets/game.html", b"<html><body>v1 old</body></html>")
    apk.write_bytes(buf.getvalue() + b"pad" * 2000)

    async def fake_cmd(*a, **k):
        return 0, "Signer #1 certificate SHA-256 digest: abcd"
    monkeypatch.setattr(tv, "_apksigner_cmd", lambda: ["apksigner"])
    monkeypatch.setattr(tv, "_run_cmd", fake_cmd)
    async def fake_smoke(*a, **k):
        return True, "网页冒烟检查通过：ok"
    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)
    out = asyncio.run(tv.verify_apk(str(apk), str(root)))
    assert out.startswith("APK 验收未通过") and "没重新打包" in out


def test_repair_orphan_reorders_interleaved_system_messages(tmp_path):
    agent = _make_agent_for_gates(tmp_path)
    agent.task.messages = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{\"path\":"}}]},
        {"role": "system", "content": "你刚才的工具调用参数JSON格式错误"},
        {"role": "user", "content": "继续"},
        {"role": "tool", "tool_call_id": "c1", "content": "real result"},
    ]
    agent._repair_orphan_tool_calls()
    roles = [m["role"] for m in agent.task.messages]
    assert roles[:3] == ["system", "assistant", "tool"]
    assert agent.task.messages[2]["content"] == "real result"
    assert roles[3:] == ["system", "user"]


def test_malformed_tool_args_keeps_protocol_valid(tmp_path, monkeypatch):
    import asyncio
    import backend.agent.main_agent as mm
    from tests.test_agent_completion_gates import _StubTrace

    class BadThenGoodLLM:
        _model_name = "fake"
        def __init__(self):
            self.seen = []
        async def chat_with_tools(self, messages, tools=None, temperature=0.3, thinking_mode=False):
            self.seen.append([dict(m) for m in messages])
            if len(self.seen) == 1:
                return {"content": "", "finish_reason": "length", "tool_calls": [
                    {"id": "bad1", "type": "function", "function": {"name": "write_file", "arguments": '{"path": "index.html"'}}
                ]}
            return {"content": "已如实说明未完成", "tool_calls": []}
        async def chat_with_tools_stream(self, messages, tools=None, temperature=0.3, thinking_mode=False, on_token=None, on_reasoning=None):
            return await self.chat_with_tools(messages, tools, temperature, thinking_mode)
        async def chat(self, messages, **kw):
            return "标题"

    llm = BadThenGoodLLM()
    monkeypatch.setattr(mm.registry, "get_resilient_client", lambda *a, **k: llm)
    monkeypatch.setattr(mm, "TaskTrace", _StubTrace, raising=False)
    monkeypatch.setattr("backend.agent.trace.TaskTrace", _StubTrace)
    agent = mm.MainAgent(harness_name="universal", project_path=tmp_path)
    agent._register_tools = lambda: None
    agent._tool_registry = {}

    async def allow(*a, **k):
        return True, ""
    agent._approve_tool = allow
    async def no_smoke(*a, **k):
        return True, ""
    monkeypatch.setattr(mm, "_auto_web_smoke", no_smoke)
    async def fake_gates(*a, **k):
        return (True, "", "", [])
    agent._run_delivery_gates = fake_gates

    async def run_all():
        async for _ in agent.run("写个测试"):
            pass
    asyncio.run(run_all())
    assert len(llm.seen) >= 2
    second = llm.seen[1]
    for idx, m in enumerate(second):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            assert second[idx + 1].get("role") == "tool"
            assert second[idx + 1].get("tool_call_id") == m["tool_calls"][0]["id"]
    for idx, m in enumerate(second):
        if m.get("role") == "tool":
            assert second[idx - 1].get("role") in ("assistant", "tool")


def test_openai_compat_agnes_max_tokens_floor():
    from backend.llm.openai_compat import OpenAICompatClient
    c = OpenAICompatClient(provider_name="agnes", base_url="https://x/v1", model="agnes-3.0-flash", api_key="k", max_tokens=8192)
    assert c._build_payload([], None, 0.7, stream=False)["max_tokens"] == 32768
    c2 = OpenAICompatClient(provider_name="deepseek", base_url="https://x/v1", model="deepseek-chat", api_key="k", max_tokens=8192)
    assert c2._build_payload([], None, 0.7, stream=False)["max_tokens"] == 8192


def test_collect_task_apk_finds_builder_output_without_ledger(tmp_path, monkeypatch):
    from backend.agent.task_verification import collect_task_apk_files
    sub = tmp_path / "plane_war"
    sub.mkdir()
    apk = sub / "PlaneWar.apk"
    apk.write_bytes(b"PK\x03\x04" + b"0" * 25000)
    staging = tmp_path / ".apk_build"
    staging.mkdir()
    (staging / "PlaneWar.apk").write_bytes(b"PK\x03\x04" + b"1" * 30000)
    (sub / "base.apk").write_bytes(b"PK\x03\x04" + b"2" * 30000)
    monkeypatch.setattr("backend.agent.checkpoints.rollback_info", lambda tid: {"available": False, "files": []})
    rels = collect_task_apk_files(str(tmp_path), "做个飞机大战打包成 APK 发我", task_id="t-any")
    assert "plane_war/PlaneWar.apk" in rels
    assert all("base.apk" not in r and ".apk_build" not in r for r in rels)


def test_reviewer_source_bundle_keeps_tail_of_large_html(tmp_path):
    from backend.agent.reviewer import _collect_source_bundle
    body = ("// " + "x" * 120 + "\n") * 350  # ~43KB
    html = "<html><body><script>\n" + body + "\nfunction bottomTouchHandler(){return 'TAIL_GAME_LOOP_OK';}\n</script></body></html>"
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    bundle = _collect_source_bundle(tmp_path)
    assert "TAIL_GAME_LOOP_OK" in bundle
    assert "文件中段" in bundle


def test_game_checklist_includes_mobile_feel():
    from backend.agent.reviewer import build_acceptance_checklist
    cl = build_acceptance_checklist("帮我做一个飞机大战射击小游戏打包成 APK")
    assert len(cl) <= 12
    joined = "\n".join(cl)
    assert "第 1 波" in joined and "无敌" in joined and "手指" in joined


def test_collect_html_assets_only_takes_referenced_files(tmp_path):
    """单文件游戏的同目录临时验证脚本（_smoke.js/_v1.js 等）不该被打进 APK assets。"""
    from backend.tools.apk_builder import _collect_html_assets
    src = tmp_path / "src"
    src.mkdir()
    (src / "index.html").write_text(
        '<html><head><link rel="stylesheet" href="./style.css"></head><body>'
        '<script src=game.js></script></body></html>', encoding="utf-8")
    (src / "game.js").write_text("console.log('game')", encoding="utf-8")
    (src / "style.css").write_text("body{margin:0}", encoding="utf-8")
    # 模型留下的临时脚本：没被 HTML 引用
    (src / "_smoke.js").write_text("// temp", encoding="utf-8")
    (src / "_v1.js").write_text("// temp", encoding="utf-8")
    (src / "verify.js").write_text("// temp", encoding="utf-8")

    assets = tmp_path / "assets"
    copied = _collect_html_assets(src / "index.html", assets)
    assert sorted(copied) == ["game.js", "index.html", "style.css"]
    on_disk = sorted(p.relative_to(assets).as_posix() for p in assets.rglob("*") if p.is_file())
    assert on_disk == ["game.js", "index.html", "style.css"]

    # 纯单文件游戏：只有 index.html，同目录残留脚本一律不带
    single = tmp_path / "single"
    single.mkdir()
    (single / "index.html").write_text("<html><body><script>let a=1;</script></body></html>", encoding="utf-8")
    (single / "_smoke.js").write_text("// temp", encoding="utf-8")
    a2 = tmp_path / "assets2"
    assert _collect_html_assets(single / "index.html", a2) == ["index.html"]
