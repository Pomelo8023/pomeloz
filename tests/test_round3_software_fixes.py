import asyncio
import zipfile
from pathlib import Path

import pytest
from backend.tools.shell import _unsupported_win_syntax_hint
from backend.agent.task_verification import check_send_claims


def test_unsupported_win_syntax_hint():
    assert "heredoc" in _unsupported_win_syntax_hint("python - <<'PY'\nprint(1)\nPY")
    assert "head" in _unsupported_win_syntax_hint('node --check index.html 2>&1 | head -30')
    assert "不能" in _unsupported_win_syntax_hint("node --check index.html")
    assert _unsupported_win_syntax_hint("Get-Content index.html | Select-Object -First 20") == ""
    assert _unsupported_win_syntax_hint("node --check _tmp_check.js") == ""


def test_check_send_claims_catches_undelivered_html():
    msgs = [
        {"role": "assistant", "tool_calls": [{"id": "t1", "function": {"name": "send_file_to_user", "arguments": "{\"path\": \"dist/game.apk\"}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "已发送文件给用户: game.apk"},
    ]
    bad = check_send_claims("APK 已发给你，HTML 原文件也一并发出。", msgs)
    assert len(bad) == 1 and "HTML" in bad[0]
    # 只承诺保存 HTML 在目录里，不算虚报
    ok_txt = check_send_claims("APK 已发给你；HTML 保留在项目目录 index.html。", msgs)
    assert ok_txt == []
    # 补发 HTML 后问题清零
    msgs2 = msgs + [
        {"role": "assistant", "tool_calls": [{"id": "t2", "function": {"name": "send_file_to_user", "arguments": "{\"path\": \"index.html\"}"}}]},
        {"role": "tool", "tool_call_id": "t2", "content": "已发送"},
    ]
    assert check_send_claims("APK 和 HTML 原文件已一并发给你。", msgs2) == []


def test_verify_apk_builtin_template_and_html_subdir(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv

    sub = tmp_path / "game"
    sub.mkdir()
    html_txt = "<!doctype html><html><title>G</title><body><canvas></canvas><script>let x=1;</script></body></html>"
    (sub / "index.html").write_text(html_txt, encoding="utf-8")
    (tmp_path / ".pomeloz-build.json").write_text("{}", encoding="utf-8")
    # 同目录放一个无关的危险 .java 文件，也不应误伤 build_web_apk 包
    (tmp_path / "SampleOld.java").write_text("class MainActivity { void onBackPressed(){ findViewById(0); } }", encoding="utf-8")
    apk = tmp_path / "game.apk"
    from backend.tools.apk_builder import _encode_png

    def _solid_png(px):
        return _encode_png(px, px, [bytes((200, 60, 80, 255)) * px for _ in range(px)])

    with zipfile.ZipFile(apk, "w") as z:
        z.writestr("AndroidManifest.xml", b"binxml")
        z.writestr("classes.dex", b"dex\n035")
        z.writestr("assets/index.html", html_txt)
        z.writestr("assets/pad.bin", b"0" * 6000)
        z.writestr("res/mipmap-anydpi-v26/ic_launcher.xml", b"<adaptive-icon/>")
        for dpi, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
            z.writestr(f"res/mipmap-{dpi}-v4/ic_launcher.png", _solid_png(px))
    (tmp_path / ".pomeloz-build.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(tv, "_apksigner_cmd", lambda: ["apksigner"])
    async def fake_cmd(args, cwd=None, timeout=60):
        return 0, "Signer #1 certificate DN: CN=Test"
    monkeypatch.setattr(tv, "_run_cmd", fake_cmd)
    async def fake_smoke(*a, **k):
        return True, "网页冒烟检查通过"
    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)

    # 不传 project_path：root 应为 APK 所在目录（tmp_path），递归找到 game/index.html 匹配成功
    out = asyncio.run(tv.verify_apk(str(apk)))
    assert out.startswith("APK 验收通过"), out
    assert "findViewById" not in out.split("验收通过")[0]


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="需要 node")
def test_web_smoke_detects_missing_canvas_clear(tmp_path, monkeypatch):
    monkeypatch.setenv("POMELOZ_PLAYWRIGHT_NODE_PATH", str(Path(__file__).resolve().parents[1] / "node_modules"))
    # 不清屏但每帧画大量圆的游戏：之前只看 drawCalls 会误判通过
    html = tmp_path / "game.html"
    html.write_text("""<!doctype html><html><head><title>残影</title></head><body>
    <canvas id="c" width="400" height="600"></canvas><button id="startBtn">开始游戏</button>
    <script>
      const cv = document.getElementById('c'); const ctx = cv.getContext('2d');
      let started = false; let x = 20;
      document.getElementById('startBtn').onclick = () => { started = true; };
      function loop() {
        x = (x + 3) % 380;
        for (let i = 0; i < 30; i++) { ctx.fillStyle = '#5ea0ff'; ctx.beginPath(); ctx.arc(x + i, 100 + i*8, 10, 0, 7); ctx.fill(); }
        requestAnimationFrame(loop);
      }
      requestAnimationFrame(loop);
    </script></body></html>""", encoding="utf-8")
    from backend.tools.web_smoke import run_html_browser_smoke
    ok, msg = asyncio.run(run_html_browser_smoke(html, tmp_path, timeout=40, expect_game=True))
    assert not ok and "清屏" in msg, msg


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="需要 node")
def test_web_smoke_passes_game_with_clear_rect(tmp_path, monkeypatch):
    monkeypatch.setenv("POMELOZ_PLAYWRIGHT_NODE_PATH", str(Path(__file__).resolve().parents[1] / "node_modules"))
    html = tmp_path / "game.html"
    html.write_text("""<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>正常</title><style>html,body{margin:0;padding:0;overflow:hidden}button{min-width:120px;min-height:44px}</style></head><body>
    <canvas id="c" width="400" height="600" style="display:block;width:100vw;height:calc(100vh - 60px)"></canvas><button id="startBtn">开始游戏</button>
    <script>
      const cv = document.getElementById('c'); const ctx = cv.getContext('2d');
      let x = 20;
      function loop() {
        ctx.clearRect(0, 0, 400, 600);
        x = (x + 3) % 380;
        for (let i = 0; i < 30; i++) { ctx.fillStyle = '#5ea0ff'; ctx.beginPath(); ctx.arc(x + i, 100 + i*8, 10, 0, 7); ctx.fill(); }
        requestAnimationFrame(loop);
      }
      requestAnimationFrame(loop);
    </script></body></html>""", encoding="utf-8")
    from backend.tools.web_smoke import run_html_browser_smoke
    ok, msg = asyncio.run(run_html_browser_smoke(html, tmp_path, timeout=40, expect_game=True))
    assert ok, msg


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="需要 node")
def test_web_smoke_detects_clipped_hud_text(tmp_path, monkeypatch):
    monkeypatch.setenv("POMELOZ_PLAYWRIGHT_NODE_PATH", str(Path(__file__).resolve().parents[1] / "node_modules"))
    html = tmp_path / "game.html"
    html.write_text("""<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>HUD</title><style>html,body{margin:0}button{min-width:120px;min-height:44px}</style></head><body>
    <canvas id="c" width="800" height="900" style="display:block;width:100vw;height:90vh"></canvas><button id="startBtn" style="position:fixed;bottom:4px;left:10px">开始游戏</button>
    <script>
      const cv = document.getElementById('c'); const ctx = cv.getContext('2d');
      ctx.textAlign = 'left'; ctx.font = 'bold 24px sans-serif';
      function loop() {
        ctx.clearRect(0, 0, 800, 900);
        ctx.fillStyle = '#000'; ctx.fillRect(0, 0, 800, 60);
        ctx.fillStyle = '#ff0'; ctx.fillText('波次 3', 790, 30);
        ctx.fillStyle = '#0f0'; ctx.fillText('得分 100', 14, 30);
        requestAnimationFrame(loop);
      }
      requestAnimationFrame(loop);
    </script></body></html>""", encoding="utf-8")
    from backend.tools.web_smoke import run_html_browser_smoke
    ok, msg = asyncio.run(run_html_browser_smoke(html, tmp_path, timeout=40, expect_game=True))
    assert not ok and "超出画布左右边界" in msg, msg


def test_read_image_text_nonexistent_does_not_suggest_pip(tmp_path, monkeypatch):
    from backend.tools import image_text
    from backend.agent import ocr
    monkeypatch.setattr(ocr, "is_available", lambda: False)
    async def run():
        msg = await image_text.read_image_text("pomeloz://uploads/9999999999999_zzzz_0.png", str(tmp_path))
        assert "不存在" in msg and "pip install" not in msg and "文字需求" in msg, msg
        msg2 = await image_text.read_image_text("missing_local.png", str(tmp_path))
        assert "不存在" in msg2 and "pip install" not in msg2, msg2
        msg3 = await image_text.read_image_text("", str(tmp_path))
        assert "不要编造" in msg3
    asyncio.run(run())



def test_manual_apk_shell_hint_blocks_handrolled_build():
    from backend.tools.shell import _manual_apk_shell_hint
    assert "build_web_apk" in _manual_apk_shell_hint('& "C:\\sdk\\build-tools\\34.0.0\\aapt2.exe" link -o out.apk')
    assert "build_web_apk" in _manual_apk_shell_hint('d8.bat --output out --min-api 24 classes.dex')
    assert "build_web_apk" in _manual_apk_shell_hint('python apk_build\\build.py')
    assert _manual_apk_shell_hint('Get-ChildItem $env:ANDROID_HOME\\build-tools') == ""
    assert _manual_apk_shell_hint("$env:POMELOZ_ALLOW_MANUAL_APK='1'; python apk_build\\build.py") == ""


def test_max_iter_wrapup_delivers_existing_files(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import backend.agent.main_agent as mm
    from backend.config.settings import settings
    from tests.test_agent_completion_gates import _StubTrace

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auto_commit", False)

    class FakeLLM:
        _model_name = "fake"
        def __init__(self):
            self.calls = 0
            self.seen_wrap_prompt = False
        async def chat_with_tools(self, messages, tools=None, temperature=0.3, thinking_mode=False):
            self.calls += 1
            if any("进入收尾交付阶段" in str(m.get("content", "")) for m in messages):
                self.seen_wrap_prompt = True
                # 在收尾小回合里真实写出交付文件，然后给最终文本
                if self.calls <= 58:
                    return {"content": "", "tool_calls": [{"id": f"w{self.calls}", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"delivered.txt","content":"hello from wrapup"}'}}]}
                return {"content": "已完成收尾并汇报。", "tool_calls": []}
            # 主预算阶段一直做不重复的占位调用（不同路径避免 LoopGuard 去重）
            return {"content": "继续处理", "tool_calls": [{"id": f"c{self.calls}", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"file_' + str(self.calls) + '.txt"}'}}]}
        async def chat_with_tools_stream(self, messages, tools=None, temperature=0.3, thinking_mode=False, on_token=None, on_reasoning=None):
            return await self.chat_with_tools(messages, tools, temperature, thinking_mode)
        async def chat(self, messages, **kw):
            return "标题"

    async def scenario():
        llm = FakeLLM()
        monkeypatch.setattr(mm.registry, "get_resilient_client", lambda *a, **k: llm)
        monkeypatch.setattr(mm, "TaskTrace", _StubTrace, raising=False)
        monkeypatch.setattr("backend.agent.trace.TaskTrace", _StubTrace)
        agent = mm.MainAgent(harness_name="universal", project_path=tmp_path)
        base = agent.harness
        agent.harness = SimpleNamespace(available_tools=base.available_tools, system_prompt=base.system_prompt, max_iterations=8, temperature=0.3)
        async def allow(*a, **k):
            return True, ""
        agent._approve_tool = allow
        async def no_smoke(*a, **k):
            return True, ""
        monkeypatch.setattr(mm, "_auto_web_smoke", no_smoke)
        async def fake_gates(*a, **k):
            return (True, "", "", [])
        agent._run_delivery_gates = fake_gates
        async def no_op(*a, **k):
            return None
        agent._auto_commit = no_op
        agent._auto_extract_memory = no_op

        events = []
        async for ev in agent.run("请修改代码并修复项目里的问题", task_id="t-wrap"):
            events.append(ev)
        return events, llm

    events, llm = asyncio.run(scenario())
    assert llm.seen_wrap_prompt, "未进入收尾小回合"
    assert any("收尾交付" in str(e.get("message", "")) for e in events)
    assert (tmp_path / "delivered.txt").is_file(), "收尾小回合的 write_file 未落盘"
    import json
    saved = json.loads((tmp_path / "tasks" / "t-wrap.json").read_text(encoding="utf-8"))
    assert saved.get("status") == "completed"
    assert not (saved.get("verification") or {}).get("partial"), saved.get("verification")


def test_missing_deliverables_ignores_interpreter_exe_path(tmp_path):
    from backend.agent.main_agent import _missing_deliverables
    (tmp_path / "calc.py").write_text("x = 1", encoding="utf-8")
    prompt = '请修复 calc.py 并用解释器绝对路径 `C:\\Users\\Pomelo\\proj\\.venv\\Scripts\\python.exe -m pytest` 跑测试，输出 REPORT.md。'
    miss = _missing_deliverables(str(tmp_path), prompt)
    assert miss == ["REPORT.md"], miss


def test_task_html_targets_skips_temp_verify_page(tmp_path, monkeypatch):
    (tmp_path / "airwar.html").write_text("<html><body><canvas></canvas></body></html>", encoding="utf-8")
    (tmp_path / "verify_airwar.html").write_text("<html><body>tmp</body></html>", encoding="utf-8")
    import os, time
    # 确保临时测试页 mtime 更新（排在候选最前）
    now = time.time() + 10
    os.utime(tmp_path / "verify_airwar.html", (now, now))
    from backend.agent.task_verification import collect_task_html_files, is_aux_html_rel
    got = collect_task_html_files(str(tmp_path), "帮我做一个飞机大战游戏", extra_html_paths=["airwar.html", "verify_airwar.html"])
    assert "verify_airwar.html" not in got and "airwar.html" in got, got
    assert is_aux_html_rel("sub/verify_game.html") and not is_aux_html_rel("airwar.html")


def test_shell_multiline_python_c_hint():
    from backend.tools.shell import _unsupported_win_syntax_hint
    hint = _unsupported_win_syntax_hint('python -c "\nimport playwright\nprint(1)\n"')
    assert "python -c" in hint and "web_smoke_check" in hint, hint
