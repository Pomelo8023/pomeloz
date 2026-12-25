"""web_smoke_check：交付 HTML 前的真实浏览器冒烟检查。"""
import asyncio

import pytest

from backend.tools.web_smoke import web_smoke_check, _static_problems
from backend.agent.main_agent import (
    READONLY_TOOLS,
    _existing_html_deliverables,
    _auto_web_smoke,
)
from backend.agent.tool_executor import _is_verification


def run(coro):
    return asyncio.run(coro)


def test_module_script_and_missing_assets_are_flagged(tmp_path):
    page = tmp_path / "index.html"
    html = (
        '<html><body><script type="module" src="app.js"></script>'
        '<link rel="stylesheet" href="missing.css"></body></html>'
    )
    page.write_text(html, encoding="utf-8")
    problems = _static_problems(page, html)
    joined = "\n".join(problems)
    assert "type=\"module\"" in joined and "CORS" in joined
    assert "app.js" in joined and "missing.css" in joined


def test_web_smoke_blocks_blank_page_blocked_by_cors(tmp_path):
    (tmp_path / "app.js").write_text(
        "export const answer = 42; document.body.innerHTML = '<h1>不该显示</h1>';",
        encoding="utf-8",
    )
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><title>坏页面</title></head>'
        '<body><script type="module" src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path)))
    assert "网页冒烟检查未通过" in out
    assert "module" in out and "CORS" in out


def test_web_smoke_passes_plain_working_page(tmp_path):
    (tmp_path / "app.js").write_text(
        "document.getElementById('out').textContent = '你好，世界';", encoding="utf-8"
    )
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><title>正常页面</title></head>'
        '<body><h1>标题</h1><div id="out"></div><button>开始</button>'
        '<script src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path)))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查通过" in out and "正常页面" in out


def test_html_deliverables_and_auto_smoke(tmp_path):
    game = tmp_path / "eval_game"
    game.mkdir()
    (game / "index.html").write_text(
        '<!doctype html><html><head><title>小游戏</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>button{min-width:40px;min-height:40px;background:#2563eb;color:#fff}</style>'
        '</head><body><canvas width="100" height="100"></canvas><button>重开</button></body></html>',
        encoding="utf-8",
    )
    prompt = "交付 eval_game\\index.html，删除 eval_game\\debug.html"
    targets = _existing_html_deliverables(str(tmp_path), prompt)
    assert targets == ["eval_game/index.html"]
    ok, text = run(_auto_web_smoke(str(tmp_path), prompt))
    if "仅静态检查" in text:
        assert ok
    else:
        assert ok and "网页冒烟检查通过" in text


def test_edited_html_is_auto_detected_without_filename_in_prompt(tmp_path):
    from backend.agent.discipline import EditGuard, set_current_guard, reset_guard

    pages = tmp_path / "pages"
    pages.mkdir()
    index = pages / "index.html"
    index.write_text("<!doctype html><html><body>hi</body></html>", encoding="utf-8")
    other = tmp_path / "a.html"
    other.write_text("<!doctype html><html><body>a</body></html>", encoding="utf-8")
    guard = EditGuard("t-edited-html")
    guard.edits.append({"path": str(index), "added": 1, "removed": 0, "existed": False})
    set_current_guard(guard)
    try:
        assert _existing_html_deliverables(
            str(tmp_path), "修好这个网页，确保双击能打开"
        ) == ["pages/index.html"]
        assert _existing_html_deliverables(
            str(tmp_path), "交付 a.html"
        ) == ["a.html", "pages/index.html"]
    finally:
        reset_guard()


def test_web_smoke_is_readonly_and_counts_as_verification():
    assert "web_smoke_check" in READONLY_TOOLS
    assert _is_verification("web_smoke_check", {})
    assert _is_verification("run_shell", {"command": "node eval_snake\\snake.test.js"})


def test_node_paths_discovers_playwright_in_parent_node_modules(tmp_path):
    from backend.tools.web_smoke import _node_paths

    (tmp_path / "node_modules" / "playwright").mkdir(parents=True)
    project = tmp_path / "apps" / "demo"
    project.mkdir(parents=True)
    paths = _node_paths(project)
    assert str(tmp_path / "node_modules") in paths


def test_polish_warnings_cover_mobile_and_accessibility():
    from backend.tools.web_smoke import _polish_warnings

    warnings = _polish_warnings(
        {"hasViewport": False},
        {"overflow": 120, "unnamedControls": 2, "placeholderOnlyInputs": 1, "smallTargets": 5, "lowContrastControls": 3},
    )
    joined = "\n".join(warnings)
    assert "viewport" in joined
    assert "120px" in joined
    assert "2 个控件" in joined
    assert "1 个输入框只有 placeholder" in joined
    assert "5 个手机端控件小于 36px" in joined
    assert "3 个控件的文字/图标与背景对比度偏低" in joined
    assert _polish_warnings({"hasViewport": True}, {
        "overflow": 0, "unnamedControls": 0, "placeholderOnlyInputs": 0, "smallTargets": 0, "lowContrastControls": 0,
    }) == []


def test_active_state_without_css_is_flagged(tmp_path):
    from backend.tools.web_smoke import _active_state_warnings

    (tmp_path / "app.js").write_text(
        'btn.classList.toggle("active", isActive);', encoding="utf-8"
    )
    (tmp_path / "styles.css").write_text("button { padding: 8px; }", encoding="utf-8")
    html = (
        '<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head>'
        '<body><button>全部</button><script src="app.js"></script></body></html>'
    )
    page = tmp_path / "index.html"
    page.write_text(html, encoding="utf-8")

    warnings = _active_state_warnings(page, tmp_path, html)
    assert len(warnings) == 1 and ".active" in warnings[0] and "选中态" in warnings[0]

    (tmp_path / "styles.css").write_text("button.active { background: #1d4ed8; color: #fff; }", encoding="utf-8")
    assert _active_state_warnings(page, tmp_path, html) == []


def test_active_state_accepts_aria_pressed_and_inline_style(tmp_path):
    from backend.tools.web_smoke import _active_state_warnings

    html = (
        '<!doctype html><html><head><style>.tab[aria-pressed="true"]{background:#1d4ed8}</style></head>'
        '<body><button class="tab">全部</button>'
        '<script>btn.classList.toggle("active", true);</script></body></html>'
    )
    page = tmp_path / "index.html"
    page.write_text(html, encoding="utf-8")
    assert _active_state_warnings(page, tmp_path, html) == []

    html2 = (
        '<!doctype html><html><head><style>.tab.active { background: #1d4ed8; }</style></head>'
        '<body><button class="tab">全部</button>'
        '<script>document.querySelector(".tab").classList.add("active");</script></body></html>'
    )
    page2 = tmp_path / "index2.html"
    page2.write_text(html2, encoding="utf-8")
    assert _active_state_warnings(page2, tmp_path, html2) == []


def test_web_smoke_reports_active_state_warning_in_result(tmp_path):
    (tmp_path / "app.js").write_text(
        "document.querySelector('button').classList.toggle('active', true);", encoding="utf-8"
    )
    (tmp_path / "styles.css").write_text(
        "button{min-width:44px;min-height:44px;background:#1d4ed8;color:#fff}", encoding="utf-8"
    )
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><title>筛选页</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="styles.css"></head>'
        '<body><h1>筛选</h1><button>全部</button><script src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path)))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查通过" in out
    assert ".active" in out and "细节提醒" in out


def test_interactive_warnings_cover_initial_filter_and_mixed_action():
    from backend.tools.web_smoke import _interactive_warnings

    warnings = _interactive_warnings({
        "filterCount": 4,
        "filterSelected": 0,
        "mixedActions": ["导出 CSV（.filter-btn）"],
    })
    joined = "\n".join(warnings)
    assert "初始没有任何选中态" in joined and "active" in joined
    assert "导出 CSV" in joined and ".filter-btn" in joined and "筛选事件" in joined
    assert _interactive_warnings({
        "filterCount": 3, "filterSelected": 1, "mixedActions": [],
    }) == []


def test_web_smoke_reports_filter_initial_state_and_mixed_action(tmp_path):
    (tmp_path / "styles.css").write_text(
        ".filter-btn{min-height:44px;min-width:44px;padding:8px 14px;background:#eff4ff;color:#1d4ed8}"
        ".filter-btn.active{background:#1d4ed8;color:#ffffff}",
        encoding="utf-8",
    )
    (tmp_path / "app.js").write_text(
        "document.querySelectorAll('.filter-btn').forEach(function(b){"
        "b.addEventListener('click', function(){ b.classList.add('active'); }); });",
        encoding="utf-8",
    )
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><title>筛选页</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="styles.css"></head><body><h1>明细</h1>'
        '<button class="filter-btn" data-filter="all">全部</button>'
        '<button class="filter-btn" data-filter="income">收入</button>'
        '<button class="filter-btn" data-filter="expense">支出</button>'
        '<button id="export" class="filter-btn export-btn">导出 CSV</button>'
        '<script src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path)))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查通过" in out and "细节提醒" in out
    assert "初始没有任何选中态" in out
    assert "导出 CSV" in out and "共用 class" in out


def test_auto_smoke_blocks_finish_when_polish_warnings_remain(tmp_path):
    """功能冒烟通过但还有细节提醒时，自动冒烟应返回未完成，让收尾闸门推回继续打磨。"""
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><title>有提醒的页面</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>button{width:30px;height:30px;background:#2563eb;color:#fff}</style>'
        '</head><body><h1>标题</h1><button>确定</button></body></html>',
        encoding="utf-8",
    )
    ok, text = run(_auto_web_smoke(str(tmp_path), "交付 index.html"))
    if "仅静态检查" in text:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查通过" in text and "细节提醒" in text
    assert ok is False, "有细节提醒时不应算自动冒烟通过"
    from backend.agent.main_agent import _smoke_clean
    assert _smoke_clean(text) is False
    assert _smoke_clean("网页冒烟检查通过：index.html") is True
# ---- build14: 开局敌机/进度活性运行时门禁 ----
_GAME_TEMPLATE = '''<!doctype html><html><head><meta charset="utf-8"><title>飞机大战</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;background:#000}canvas{display:block}#b{position:fixed;left:10px;top:10px;width:90px;height:40px}</style>
</head><body><canvas id="c" width="400" height="700"></canvas><button id="b">开始游戏</button>
<script>
const c=document.getElementById('c'),x=c.getContext('2d');
let run=false,score=0,t=0,enemies=[];
document.getElementById('b').onclick=()=>{run=true;};
function spawnEnemy(){enemies.push({x:200,y:0});}
function loop(){requestAnimationFrame(loop);
  x.fillStyle='#0a0e1a';x.fillRect(0,0,400,700);
  if(run){
    t+=1/60;
    /*SPAWN*/
    for(let i=enemies.length-1;i>=0;i--){const e=enemies[i];e.y+=90/60;
      x.fillStyle='#ff5964';x.beginPath();x.moveTo(e.x,e.y+22);x.lineTo(e.x+22,e.y-18);x.lineTo(e.x-22,e.y-18);x.closePath();x.fill();
      if(e.y>230){score+=10;enemies.splice(i,1);}}
    x.fillStyle='#4af';x.beginPath();x.moveTo(200,650);x.lineTo(220,690);x.lineTo(180,690);x.closePath();x.fill();
    x.fillStyle='#fff';x.font='20px sans-serif';x.textAlign='right';x.fillText('\u5f97\u5206 '+score,386,28);x.fillText('\u6ce2\u6b21 1',386,52);
  } else { x.fillStyle='#fff';x.font='24px sans-serif';x.textAlign='left';x.fillText('\u83dc\u5355',160,300); }
}
requestAnimationFrame(loop);
</script></body></html>'''


def test_game_without_enemies_at_start_is_blocked(tmp_path):
    # build14: init 忘记刷第一波（要等 20 秒才出敌机）——第 8 轮真实缺陷回归
    html = _GAME_TEMPLATE.replace("/*SPAWN*/", "if(enemies.length===0 && t>20) spawnEnemy();")
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path), expect_game=True))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查未通过" in out
    assert "移动的敌机/目标" in out or "移动精灵" in out


def test_game_with_immediate_enemies_passes_liveness_check(tmp_path):
    html = _GAME_TEMPLATE.replace("/*SPAWN*/", "if(enemies.length===0) spawnEnemy();")
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path), expect_game=True))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "网页冒烟检查通过" in out
    assert "移动精灵（敌机/目标）数=" in out
    assert "敌机/目标精灵——疑似开局根本没刷出" not in out

def test_gradient_button_not_flagged_low_contrast_and_solid_is_named(tmp_path):
    # build15: 渐变背景按钮不参与纯色对比度判定（第 9 轮误报根因）；纯色低对比控件要指名道姓
    html = (
        '<!doctype html><html><head><title>渐变对比度</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>body{margin:0;background:#0b1020;font-family:sans-serif}'
        '.g{min-width:80px;min-height:44px;border:none;font-size:18px;color:#04122a;background:linear-gradient(90deg,#7cf0ff,#b8f2d6)}'
        '.bad{display:block;min-width:80px;min-height:44px;border:none;font-size:16px;color:#111;background:#151a28}</style></head>'
        '<body><button class="g">开始游戏</button><button class="bad">暗字按钮</button></body></html>'
    )
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    out = run(web_smoke_check(path="index.html", project_path=str(tmp_path)))
    if "仅静态检查" in out:
        pytest.skip("本机没有可用的 Playwright/浏览器，跳过真实渲染用例")
    assert "对比度偏低" in out
    assert "「暗字按钮」" in out and "button.bad" in out
    assert "具体为 「开始游戏」" not in out and "button.g" not in out


def test_polish_warnings_include_low_contrast_item_detail():
    from backend.tools.web_smoke import _polish_warnings

    warnings = _polish_warnings(
        {"hasViewport": True},
        {"overflow": 0, "unnamedControls": 0, "placeholderOnlyInputs": 0, "smallTargets": 0,
         "lowContrastControls": 1, "lowContrastItems": ["「暗字按钮」(button.bad) 约 1.2:1"]},
    )
    assert len(warnings) == 1
    assert "「暗字按钮」" in warnings[0] and "1.2:1" in warnings[0]
