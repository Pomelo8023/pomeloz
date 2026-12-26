"""回归测试：APK 交付质量门禁。

覆盖真实事故：
- 两个不同游戏 APK 用同一张写死的模板图标、桌面上「撞脸」；
- 只有传统 mipmap、缺 Android 8+ 自适应图标 → 桌面缩成小白圈里的小图；
- 横版游戏没锁横屏 → 手机竖着打开只占屏幕一小条；
- 游戏主界面把音量/难度滑杆、键盘按键说明直接摆出来；
- 原生壳没有沉浸式全屏。
"""
import asyncio
import struct
import zipfile
from pathlib import Path

import pytest

from backend.tools import apk_builder as ab


def _png_dims(data: bytes):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def _flat_png(px: int, rgba=(200, 60, 80, 255)) -> bytes:
    return ab._encode_png(px, px, [bytes(rgba) * px for _ in range(px)])


def _solid_png(px: int, rgba=(200, 60, 80, 255)) -> bytes:
    """带简单渐变的图标 PNG（压缩后体积接近真实图标，不会命中「占位图」体积阈值）。"""
    r0, g0, b0, a0 = rgba
    rows = []
    for y in range(px):
        row = bytearray()
        for x in range(px):
            row.extend(((r0 + x * 3) & 255, (g0 + y * 5) & 255, (b0 + x + y) & 255, a0))
        rows.append(bytes(row))
    return ab._encode_png(px, px, rows)


def _aapt_dump(pkg: str, orient_val) -> str:
    body = f'package="{pkg}"\n  E: activity (line=13)\n    A: name(0x01010003)=".MainActivity"\n'
    if orient_val is not None:
        body += f"    A: http://schemas.android.com/apk/res/android:screenOrientation(0x0101001e)={orient_val}\n"
    return body


def _make_fake_apk(path: Path, html: str, *, adaptive=True, icons=True, icon_rgba=(10, 120, 200, 255)):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", b"binxml")
        z.writestr("classes.dex", b"dex\n035")
        z.writestr("assets/index.html", html)
        if icons:
            for dpi, px in ab._LEGACY_ICON_SIZES:
                z.writestr(f"res/mipmap-{dpi}-v4/ic_launcher.png", _solid_png(px, icon_rgba))
        if adaptive:
            z.writestr("res/mipmap-anydpi-v26/ic_launcher.xml", b"<adaptive-icon/>")
    path.write_bytes(path.read_bytes() + b"\x00" * 8192)  # 让体积 > 4KB


def _mock_verify_env(monkeypatch, tv, dump_text: str):
    monkeypatch.setattr(tv, "_apksigner_cmd", lambda: ["apksigner"])

    async def fake_run_cmd(argv, cwd=None, timeout=60):
        if "dump" in [str(a) for a in argv]:
            return 0, dump_text
        return 0, "Signer #1 certificate DN: CN=Test"

    monkeypatch.setattr(tv, "_run_cmd", fake_run_cmd)

    async def fake_smoke(*a, **k):
        return True, "网页冒烟检查通过：ok"

    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)


# --------------------------------------------------------------------------- 图标
def test_default_icons_differ_between_apps_and_include_adaptive(tmp_path):
    a = ab._write_icon_resources(tmp_path / "a", "跳跃英雄", None)
    b = ab._write_icon_resources(tmp_path / "b", "雪上疾行", None)
    a2 = ab._write_icon_resources(tmp_path / "a2", "跳跃英雄", None)
    assert a["icon_source"] == "generated" and b["icon_source"] == "generated"
    assert a["icon_sha256"] != b["icon_sha256"]
    assert (a["icon_glyph"], a["icon_bg_hex"]) != (b["icon_glyph"], b["icon_bg_hex"])
    assert a["icon_sha256"] == a2["icon_sha256"]  # 同名稳定
    for dpi, px in ab._LEGACY_ICON_SIZES:
        p = tmp_path / "a" / f"mipmap-{dpi}" / "ic_launcher.png"
        assert _png_dims(p.read_bytes()) == (px, px)
    for dpi, px in ab._ADAPTIVE_FG_SIZES:
        p = tmp_path / "a" / f"mipmap-{dpi}" / "ic_launcher_fg.png"
        assert _png_dims(p.read_bytes()) == (px, px)
    xml = (tmp_path / "a" / "mipmap-anydpi-v26" / "ic_launcher.xml").read_text(encoding="utf-8")
    assert "<adaptive-icon" in xml and "@color/ic_launcher_bg" in xml and "@mipmap/ic_launcher_fg" in xml
    colors = (tmp_path / "a" / "values" / "colors.xml").read_text(encoding="utf-8")
    assert a["icon_bg_hex"].lstrip("#") in colors


def test_custom_icon_png_decode_and_adaptive_foreground(tmp_path):
    # 纯标准库 PNG 解码（Pillow 缺失时的兜底路径）
    src = _flat_png(64, (200, 40, 60, 255))
    dec = ab._decode_png_rgba(src)
    assert dec and dec[0] == 64 and dec[1] == 64 and dec[2][:4] == bytes((200, 40, 60, 255))
    p = tmp_path / "icon.png"
    p.write_bytes(src)
    loaded = ab._read_image_rgba(p)
    assert loaded and loaded[0] == 512 and len(loaded[2]) == 512 * 512 * 4
    info = ab._write_icon_resources(tmp_path / "res", "任意名字", loaded[2])
    assert info["icon_source"] == "custom"
    assert info["icon_bg_hex"].upper() == "#C8283C"
    # 自适应前景：108dp 画布四周透明、中心是图片像素
    rows = ab._render_custom_fg_rows(loaded[2], 108)
    assert rows[0][:4] == b"\x00\x00\x00\x00"
    assert rows[54][54 * 4:54 * 4 + 4] == bytes((200, 40, 60, 255))


# --------------------------------------------------------------------------- 屏幕方向
def test_orientation_auto_lock_and_override():
    wide = '<!doctype html><canvas id="game" width="960" height="544"></canvas> 开始游戏 得分'
    tall = '<!doctype html><canvas id="g" width="440" height="600"></canvas> 开始游戏 金币'
    plain = "<html><body><h1>记账本</h1><button>保存</button></body></html>"
    assert ab._detect_canvas_ratio(wide) == pytest.approx(960 / 544)
    assert ab._detect_canvas_ratio(tall) == pytest.approx(440 / 600)
    assert ab._resolve_orientation("auto", wide)[0] == "landscape"
    assert ab._resolve_orientation("auto", tall)[0] == "portrait"
    assert ab._resolve_orientation("auto", plain)[0] == "unspecified"
    assert ab._resolve_orientation("sensor", wide)[0] == "unspecified"
    assert ab._resolve_orientation("portrait", wide)[0] == "portrait"
    meta = '<meta name="pomeloz-orientation" content="landscape"><canvas width="400" height="700"></canvas> 游戏'
    assert ab._resolve_orientation("auto", meta)[0] == "landscape"


def test_manifest_template_carries_orientation_attr():
    mf = ab._MANIFEST_TEMPLATE.format(
        package_attr='"com.test.app"', label_attr='"测试"',
        orientation_attr=' android:screenOrientation="landscape"',
    )
    assert 'android:screenOrientation="landscape"' in mf


# --------------------------------------------------------------------------- 原生壳
def test_java_shell_is_immersive_fullscreen_and_passes_scan():
    from backend.agent.task_verification import scan_java_webview_risks
    tpl = ab._JAVA_TEMPLATE.format(package_name="com.test.app")
    assert "applyImmersiveMode" in tpl and "setDecorFitsSystemWindows" in tpl
    assert "SYSTEM_UI_FLAG_IMMERSIVE_STICKY" in tpl
    assert "findViewById(0)" not in tpl
    blockers, warnings = scan_java_webview_risks(tpl)
    assert blockers == []
    assert warnings == []


# --------------------------------------------------------------------------- verify_apk 新门禁
def test_verify_apk_rejects_missing_adaptive_icon_and_unlocked_landscape(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv
    html = '<!doctype html><canvas id="g" width="960" height="544"></canvas><script>let score=0;</script> 开始游戏'
    apk = tmp_path / "app" / "Game.apk"
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "index.html").write_text(html, encoding="utf-8")
    _make_fake_apk(apk, html, adaptive=False)
    _mock_verify_env(monkeypatch, tv, _aapt_dump("com.test.game", -1))
    out = asyncio.run(tv.verify_apk(str(apk), str(tmp_path)))
    assert out.startswith("APK 验收未通过"), out
    assert "自适应图标" in out
    assert "没有锁定横屏" in out


def test_verify_apk_passes_modern_landscape_apk(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv
    html = '<!doctype html><canvas id="g" width="960" height="544"></canvas><script>let score=0;</script> 开始游戏'
    apk = tmp_path / "app" / "Game.apk"
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "index.html").write_text(html, encoding="utf-8")
    _make_fake_apk(apk, html, adaptive=True)
    _mock_verify_env(monkeypatch, tv, _aapt_dump("com.test.game", 0))
    out = asyncio.run(tv.verify_apk(str(apk), str(tmp_path)))
    assert out.startswith("APK 验收通过"), out
    assert "已锁定 landscape" in out and "自适应图标" in out


def test_verify_apk_rejects_bad_icon_sizes(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv
    html = "<!doctype html><canvas id='g' width='400' height='600'></canvas> 开始游戏 金币"
    apk = tmp_path / "app" / "Game.apk"
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "index.html").write_text(html, encoding="utf-8")
    apk.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(apk, "w") as z:
        z.writestr("AndroidManifest.xml", b"binxml")
        z.writestr("classes.dex", b"dex\n035")
        z.writestr("assets/index.html", html)
        z.writestr("res/mipmap-mdpi-v4/ic_launcher.png", _solid_png(30))  # 尺寸不对
        z.writestr("res/mipmap-anydpi-v26/ic_launcher.xml", b"<adaptive-icon/>")
    apk.write_bytes(apk.read_bytes() + b"\x00" * 8192)
    _mock_verify_env(monkeypatch, tv, _aapt_dump("com.test.game", 1))
    out = asyncio.run(tv.verify_apk(str(apk), str(tmp_path)))
    assert "桌面图标不合格" in out and "mdpi 尺寸 30x30" in out and "缺 hdpi" in out


def test_verify_apk_flags_icon_collision_between_two_apps(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv
    html = "<!doctype html><canvas width='400' height='600'></canvas> 开始游戏 金币"
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "index.html").write_text(html, encoding="utf-8")
    (tmp_path / "b" / "index.html").write_text(html, encoding="utf-8")
    a_apk = tmp_path / "a" / "A.apk"
    _make_fake_apk(a_apk, html, icon_rgba=(1, 2, 3, 255))
    _make_fake_apk(tmp_path / "b" / "B.apk", html, icon_rgba=(1, 2, 3, 255))
    (tmp_path / "a" / ".pomeloz-build.json").write_text('{"package_name": "com.test.a"}', encoding="utf-8")
    (tmp_path / "b" / ".pomeloz-build.json").write_text('{"package_name": "com.test.b"}', encoding="utf-8")
    _mock_verify_env(monkeypatch, tv, _aapt_dump("com.test.a", 1))
    out = asyncio.run(tv.verify_apk(str(a_apk), str(tmp_path)))
    assert "完全一致" in out and "B.apk" in out
    # 同一个应用的重复产物（包名相同）不算撞脸
    (tmp_path / "b" / ".pomeloz-build.json").write_text('{"package_name": "com.test.a"}', encoding="utf-8")
    out2 = asyncio.run(tv.verify_apk(str(a_apk), str(tmp_path)))
    assert "完全一致" not in out2 and out2.startswith("APK 验收通过"), out2


# --------------------------------------------------------------------------- 冒烟提醒（纯函数）
def test_polish_warnings_game_portrait_layout_and_debug_controls():
    from backend.tools.web_smoke import _polish_warnings, _strict_game_page
    info = {"hasViewport": True}
    wide_small = {
        "portrait": {"coverage": 0.26, "canvas": {"w": 390, "h": 221, "ratio": 1.76}, "dbgHits": [], "rotateHint": False},
        "landscape": {"coverage": 0.81, "canvas": {"w": 688, "h": 390, "ratio": 1.76}, "dbgHits": [], "rotateHint": False},
    }
    warns = _polish_warnings(info, {}, wide_small, game_like=True)
    assert any("横版游戏画面只占屏幕" in w for w in warns)
    # 加了竖屏「请横屏游玩」遮罩就不再提醒
    wide_ok = {"portrait": dict(wide_small["portrait"], rotateHint=True), "landscape": wide_small["landscape"]}
    assert _polish_warnings(info, {}, wide_ok, game_like=True) == []
    # 普通网页/工具页不触发
    assert _polish_warnings(info, {}, wide_small, game_like=False) == []
    # 调试控件 / 键盘提示
    dbg = {
        "portrait": {"coverage": 0.6, "canvas": {"w": 390, "h": 780, "ratio": 0.5},
                     "dbgHits": ["range-slider", "keyboard-hint"], "rotateHint": False},
        "landscape": {},
    }
    w2 = _polish_warnings(info, {}, dbg, game_like=True)
    assert any("调试/键盘提示控件" in w for w in w2)
    assert _strict_game_page('<canvas id="c"></canvas><script>score++</script>') is True
    assert _strict_game_page('<html><body><h1>销售数据看板</h1><canvas id="chart"></canvas></body></html>') is False


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="需要 node")
def test_web_smoke_flags_landscape_game_that_shrinks_in_portrait(tmp_path, monkeypatch):
    node_mod = Path(__file__).resolve().parents[1] / "node_modules"
    if not (node_mod / "playwright").is_dir():
        pytest.skip("未安装 playwright")
    monkeypatch.setenv("POMELOZ_PLAYWRIGHT_NODE_PATH", str(node_mod))
    html = tmp_path / "game.html"
    html.write_text("""<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<title>横版测试</title><style>
html,body{margin:0;height:100%;background:#000;overflow:hidden}
#shell{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:min(100vw, calc(100vh * 1.7647));aspect-ratio:960/544}
canvas{display:block;width:100%;height:100%}
#go{position:absolute;left:50%;top:60%;transform:translateX(-50%);min-width:120px;min-height:44px}
</style></head><body>
<div id="shell"><canvas id="c" width="960" height="544"></canvas></div>
<button id="go">开始游戏</button>
<script>
const cv=document.getElementById('c'),ctx=cv.getContext('2d');let running=false,t=0,score=0;
function loop(){requestAnimationFrame(loop);if(!running)return;t++;ctx.clearRect(0,0,960,544);ctx.fillStyle='#123';ctx.fillRect(0,0,960,544);
ctx.fillStyle='#fff';ctx.beginPath();ctx.arc(100+(t*3)%800,200,16,0,7);ctx.fill();if(t%30===0)score++;
ctx.font='20px sans-serif';ctx.textAlign='left';ctx.fillText('得分 '+score,20,40);}
document.getElementById('go').onclick=()=>{running=true;};
requestAnimationFrame(loop);
</script></body></html>""", encoding="utf-8")
    from backend.tools.web_smoke import run_html_browser_smoke
    ok, msg = asyncio.run(run_html_browser_smoke(html, tmp_path, timeout=60, expect_game=True))
    assert not ok and "横版游戏画面只占屏幕" in msg, msg