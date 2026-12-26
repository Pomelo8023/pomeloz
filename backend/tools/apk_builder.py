"""build_web_apk —— 把单个 HTML 网页/小游戏打包成签名安卓 APK，并自动跑交付验收。

解决的核心问题（来自真实事故复盘）：
- 模型每次手敲十几条 aapt2/javac/d8 命令在 PowerShell 引号与路径参数上反复翻车；
- 原生壳手写 onBackPressed 用 findViewById(0) 导致按返回键 NPE 闪退；
- keystore 密码靠模型记忆，换轮次后忘记密码反复重建；
- 只跑 apksigner verify 和 zipfile list 就宣称「验证通过」，不看包内游戏能不能玩；
- 所有 APK 共用写死的同一张纸飞机模板图（两个游戏在手机桌面「撞脸」），
  且只有传统 mipmap、没有 Android 8+ 自适应图标，启动器把图标缩成小白圈里的小图；
- 横版游戏打包后没锁横屏，手机竖着打开只占屏幕一小条、上下大片黑边；
- 原生壳没做沉浸式全屏，状态栏/导航栏占掉游戏画面。
"""
from __future__ import annotations

import asyncio
import hashlib
import html as _html
import json
import math
import os
import re
import secrets
import shutil
import struct
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape, quoteattr

from backend.agent.task_verification import (
    find_build_tools,
    java_subprocess_env,
    verify_apk,
)


_JAVA_TEMPLATE = '''package {package_name};

import android.app.Activity;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;

public class MainActivity extends Activity implements View.OnLongClickListener {{
    private WebView wv;

    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        wv = new WebView(this);
        wv.setBackgroundColor(Color.BLACK);
        wv.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(wv);
        setContentView(root);

        WebSettings ws = wv.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setBuiltInZoomControls(false);
        ws.setDisplayZoomControls(false);
        ws.setSupportZoom(false);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setTextZoom(100);
        wv.setOverScrollMode(View.OVER_SCROLL_NEVER);
        wv.setLongClickable(false);
        wv.setOnLongClickListener(this);
        applyImmersiveMode();
        wv.loadUrl("file:///android_asset/index.html");
    }}

    @Override
    public boolean onLongClick(View v) {{
        return true;
    }}

    @SuppressWarnings("deprecation")
    private void applyImmersiveMode() {{
        Window w = getWindow();
        w.setStatusBarColor(Color.TRANSPARENT);
        w.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 28) {{
            WindowManager.LayoutParams lp = w.getAttributes();
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            w.setAttributes(lp);
        }}
        if (Build.VERSION.SDK_INT >= 30) {{
            w.setDecorFitsSystemWindows(false);
            WindowInsetsController c = w.getInsetsController();
            if (c != null) {{
                c.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }}
        }} else {{
            w.getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }}
    }}

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {{
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {{
            applyImmersiveMode();
        }}
    }}

    @Override
    public void onBackPressed() {{
        if (wv != null && wv.canGoBack()) {{
            wv.goBack();
        }} else {{
            super.onBackPressed();
        }}
    }}

    @Override
    protected void onDestroy() {{
        if (wv != null) {{
            wv.destroy();
            wv = null;
        }}
        super.onDestroy();
    }}
}}
'''


_MANIFEST_TEMPLATE = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package={package_attr}
    android:versionCode="1"
    android:versionName="1.0">
    <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="34" />
    <application
        android:allowBackup="true"
        android:icon="@mipmap/ic_launcher"
        android:label={label_attr}
        android:hardwareAccelerated="true"
        android:theme="@android:style/Theme.Black.NoTitleBar">
        <activity android:name=".MainActivity" android:exported="true"{orientation_attr}>
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
'''


# ---------------------------------------------------------------------------
# 图标：纯标准库渲染（不依赖 Pillow 是否打进 PyInstaller）+ 自适应图标
#  - 没给图标时按应用名（label）生成专属「配色 + 图案」的默认图标，不同游戏不再撞脸；
#  - 给了 icon_path 或 HTML 同目录有 icon.png 等图片时，用自定义图片生成 5 档传统图标
#    与 108dp 自适应前景（84/108 居中，避免被启动器圆形遮罩裁切）；
#  - 同时输出 mipmap-anydpi-v26/ic_launcher.xml 自适应图标 + 背景色，桌面不再缩成小白圈小图。
# ---------------------------------------------------------------------------
_LEGACY_ICON_SIZES = (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192))
_ADAPTIVE_FG_SIZES = (("mdpi", 108), ("hdpi", 162), ("xhdpi", 216), ("xxhdpi", 324), ("xxxhdpi", 432))

_PNG_SIG = b"\x89PNG\r\n\x1a\n"

# 12 组渐变配色 + 12 种图案 → 144 种组合，按应用名 MD5 取模，名字不同基本不会撞脸
_ICON_PALETTES: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = [
    ((79, 70, 229), (56, 189, 248)),     # 靛蓝 → 天蓝
    ((13, 148, 136), (52, 211, 153)),    # 青绿 → 翠绿
    ((219, 39, 119), (251, 146, 60)),    # 玫红 → 橙
    ((124, 58, 237), (232, 121, 249)),   # 紫 → 品红
    ((234, 88, 12), (250, 204, 21)),     # 橘 → 黄
    ((2, 132, 199), (34, 211, 238)),     # 深天蓝 → 青
    ((22, 163, 74), (163, 230, 53)),     # 绿 → 黄绿
    ((71, 85, 105), (167, 139, 250)),    # 石板灰 → 淡紫
    ((220, 38, 38), (244, 114, 182)),    # 红 → 粉
    ((30, 64, 175), (96, 165, 250)),     # 宝蓝 → 亮蓝
    ((180, 83, 9), (253, 224, 71)),      # 琥珀 → 亮黄
    ((6, 95, 70), (45, 212, 191)),       # 墨绿 → 薄荷
]
_GLYPH_NAMES = ["star", "hexagon", "play", "ring", "diamond", "bolt",
                "moon", "plus", "arrow", "shield", "heart", "clover"]

_GLYPH_EXTENT = 1.15  # 图案坐标系 [-1.15, 1.15] 映射到母版全幅，留抗锯齿余量
_GLYPH_GRID = 320

_STAR_POLY = [
    (
        (0.95 if i % 2 == 0 else 0.42) * math.cos(-math.pi / 2 + i * math.pi / 5),
        (0.95 if i % 2 == 0 else 0.42) * math.sin(-math.pi / 2 + i * math.pi / 5),
    )
    for i in range(10)
]
_PLAY_POLY = [(-0.5, -0.82), (0.82, 0.0), (-0.5, 0.82)]
_BOLT_POLY = [(0.18, -0.95), (-0.5, 0.08), (-0.05, 0.08), (-0.2, 0.95), (0.5, -0.12), (0.05, -0.12), (0.3, -0.95)]
_ARROW_POLY = [(0.0, -0.92), (0.82, 0.28), (0.34, 0.28), (0.34, 0.9), (-0.34, 0.9), (-0.34, 0.28), (-0.82, 0.28)]
_SHIELD_POLY = [(0.0, -0.95), (0.8, -0.62), (0.8, 0.0), (0.5, 0.55), (0.0, 0.95), (-0.5, 0.55), (-0.8, 0.0), (-0.8, -0.62)]


def _poly_sdf(poly: list[tuple[float, float]], x: float, y: float) -> float:
    """多边形有符号距离（内部为负，外部为正）。"""
    inside = False
    best = 1e18
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        ex, ey = xj - xi, yj - yi
        wx, wy = x - xi, y - yi
        ee = ex * ex + ey * ey
        t = (wx * ex + wy * ey) / ee if ee else 0.0
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        dx, dy = wx - ex * t, wy - ey * t
        d2 = dx * dx + dy * dy
        if d2 < best:
            best = d2
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    d = math.sqrt(best)
    return -d if inside else d


def _glyph_sdf(idx: int, x: float, y: float) -> float:
    """12 种图案的有符号距离函数（内部为负）。"""
    ax, ay = abs(x), abs(y)
    if idx == 0:  # 五角星
        return _poly_sdf(_STAR_POLY, x, y)
    if idx == 1:  # 六边形
        return max(ax * 0.8660254 + ay * 0.5, ay) - 0.86
    if idx == 2:  # 播放三角
        return _poly_sdf(_PLAY_POLY, x, y)
    if idx == 3:  # 圆环靶心
        return abs(math.hypot(x, y) - 0.62) - 0.2
    if idx == 4:  # 菱形
        return (ax + ay - 1.15) * 0.70710678
    if idx == 5:  # 闪电
        return _poly_sdf(_BOLT_POLY, x, y)
    if idx == 6:  # 弯月
        d1 = math.hypot(x, y) - 0.86
        d2 = math.hypot(x - 0.42, y + 0.08) - 0.74
        return max(d1, -d2)
    if idx == 7:  # 加号
        return min(max(ax - 0.26, ay - 0.86), max(ax - 0.86, ay - 0.26))
    if idx == 8:  # 向上箭头
        return _poly_sdf(_ARROW_POLY, x, y)
    if idx == 9:  # 盾牌
        return _poly_sdf(_SHIELD_POLY, x, y)
    if idx == 10:  # 爱心
        c1 = math.hypot(x + 0.36, y + 0.2) - 0.47
        c2 = math.hypot(x - 0.36, y + 0.2) - 0.47
        dia = (ax + abs(y - 0.16) - 0.78) * 0.70710678
        return min(c1, c2, dia)
    # 11: 四叶草
    return min(
        math.hypot(x - 0.34, y - 0.34) - 0.42,
        math.hypot(x + 0.34, y - 0.34) - 0.42,
        math.hypot(x - 0.34, y + 0.34) - 0.42,
        math.hypot(x + 0.34, y + 0.34) - 0.42,
    )


def _glyph_alpha_master(idx: int, n: int = _GLYPH_GRID) -> list[bytes]:
    """把图案光栅化成 n×n 的 alpha 母版（0..255，带解析抗锯齿）。"""
    span = 2.0 * _GLYPH_EXTENT
    step = span / n
    half = step * 0.5
    sdf = _glyph_sdf
    rows: list[bytes] = []
    for py in range(n):
        gy = -_GLYPH_EXTENT + (py + 0.5) * step
        row = bytearray(n)
        for px in range(n):
            gx = -_GLYPH_EXTENT + (px + 0.5) * step
            d = sdf(idx, gx, gy)
            if d >= half:
                continue
            if d <= -half:
                row[px] = 255
            else:
                row[px] = int((0.5 - d / step) * 255.0 + 0.5)
        rows.append(bytes(row))
    return rows


def _sample_master(master: list[bytes], n: int, u: float, v: float) -> int:
    """双线性采样图案母版；u/v 为图案坐标（-1.15..1.15）。"""
    fx = (u + _GLYPH_EXTENT) / (2.0 * _GLYPH_EXTENT) * (n - 1)
    fy = (v + _GLYPH_EXTENT) / (2.0 * _GLYPH_EXTENT) * (n - 1)
    if fx < 0 or fy < 0 or fx > n - 1 or fy > n - 1:
        return 0
    x0 = int(fx)
    y0 = int(fy)
    x1 = x0 + 1 if x0 + 1 < n else n - 1
    y1 = y0 + 1 if y0 + 1 < n else n - 1
    tx = fx - x0
    ty = fy - y0
    a = master[y0][x0] * (1.0 - tx) + master[y0][x1] * tx
    b = master[y1][x0] * (1.0 - tx) + master[y1][x1] * tx
    return int(a * (1.0 - ty) + b * ty + 0.5)


def _encode_png(width: int, height: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        _PNG_SIG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _default_icon_seed(label: str) -> tuple[int, int, str]:
    """由应用名决定配色与图案（同名稳定、异名基本不撞）。"""
    h = hashlib.md5(("pomeloz-icon|" + (label or "app").strip()).encode("utf-8")).hexdigest()
    return int(h[0:8], 16) % len(_ICON_PALETTES), int(h[8:16], 16) % len(_GLYPH_NAMES), h[:8]


def _render_default_legacy_rows(size: int, c1: tuple[int, int, int], c2: tuple[int, int, int],
                                master: list[bytes], glyph_frac: float = 0.56) -> list[bytes]:
    """传统图标：圆角方形渐变底 + 白色居中图案（带抗锯齿）。"""
    n = _GLYPH_GRID
    half = size * 0.5
    r = size * 0.225
    half_glyph = size * glyph_frac * 0.5
    rows: list[bytes] = []
    for py in range(size):
        ny = (py + 0.5) / size
        yc = py + 0.5 - half
        dy = abs(yc) - (half - r)
        v = yc / half_glyph
        row = bytearray()
        for px in range(size):
            xc = px + 0.5 - half
            dx = abs(xc) - (half - r)
            ox = dx if dx > 0 else 0.0
            oy = dy if dy > 0 else 0.0
            inner = dx if dx > dy else dy
            if inner < 0:
                inner = 0.0
            d = math.hypot(ox, oy) + inner - r
            cov = 0.5 - d
            if cov <= 0.0:
                row.extend(b"\x00\x00\x00\x00")
                continue
            if cov > 1.0:
                cov = 1.0
            t = ny * 0.72 + ((px + 0.5) / size) * 0.28
            cr = int(c1[0] + (c2[0] - c1[0]) * t)
            cg = int(c1[1] + (c2[1] - c1[1]) * t)
            cb = int(c1[2] + (c2[2] - c1[2]) * t)
            ga = _sample_master(master, n, xc / half_glyph, v) / 255.0
            if ga > 0.0:
                cr = int(cr * (1.0 - ga) + 255.0 * ga + 0.5)
                cg = int(cg * (1.0 - ga) + 255.0 * ga + 0.5)
                cb = int(cb * (1.0 - ga) + 255.0 * ga + 0.5)
            row.extend((cr, cg, cb, int(cov * 255.0 + 0.5)))
        rows.append(bytes(row))
    return rows


def _render_default_fg_rows(size: int, master: list[bytes], glyph_frac: float = 0.44) -> list[bytes]:
    """自适应图标前景：透明底 + 白色图案，只占中央安全区（108dp 画布的 44%），不被圆形遮罩裁切。"""
    n = _GLYPH_GRID
    half = size * 0.5
    half_glyph = size * glyph_frac * 0.5
    rows: list[bytes] = []
    for py in range(size):
        v = (py + 0.5 - half) / half_glyph
        row = bytearray()
        for px in range(size):
            ga = _sample_master(master, n, (px + 0.5 - half) / half_glyph, v)
            if ga <= 0:
                row.extend(b"\x00\x00\x00\x00")
            else:
                row.extend((255, 255, 255, ga))
        rows.append(bytes(row))
    return rows


# ---- 自定义图标图片：优先 Pillow，缺失时退回纯标准库 PNG 解码 ----
_PNG_BPP = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _decode_png_rgba(data: bytes) -> Optional[tuple[int, int, bytes]]:
    """纯标准库解码 8 位非隔行 PNG（灰度/RGB/调色板/灰度+α/RGBA）→ (w, h, rgba)。"""
    if data[:8] != _PNG_SIG:
        return None
    pos = 8
    idat = bytearray()
    w = h = depth = ctype = interlace = 0
    palette = b""
    trns = b""
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h, depth, ctype, _c, _f, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"tRNS":
            trns = chunk
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if depth != 8 or interlace != 0 or ctype not in _PNG_BPP or w <= 0 or h <= 0 or w * h > 4096 * 4096:
        return None
    bpp = _PNG_BPP[ctype]
    try:
        raw = zlib.decompress(bytes(idat))
    except Exception:
        return None
    stride = w * bpp
    if len(raw) < (stride + 1) * h:
        return None
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        prev = line
        base = y * w * 4
        if ctype == 6:
            out[base:base + w * 4] = line
        elif ctype == 2:
            for x in range(w):
                j = x * 3
                out[base + x * 4] = line[j]
                out[base + x * 4 + 1] = line[j + 1]
                out[base + x * 4 + 2] = line[j + 2]
                out[base + x * 4 + 3] = 255
        elif ctype == 0:
            for x in range(w):
                v = line[x]
                out[base + x * 4] = v
                out[base + x * 4 + 1] = v
                out[base + x * 4 + 2] = v
                out[base + x * 4 + 3] = 255
        elif ctype == 4:
            for x in range(w):
                v = line[2 * x]
                out[base + x * 4] = v
                out[base + x * 4 + 1] = v
                out[base + x * 4 + 2] = v
                out[base + x * 4 + 3] = line[2 * x + 1]
        else:  # 3: 调色板
            for x in range(w):
                idx = line[x]
                if palette and 3 * idx + 2 < len(palette):
                    out[base + x * 4] = palette[3 * idx]
                    out[base + x * 4 + 1] = palette[3 * idx + 1]
                    out[base + x * 4 + 2] = palette[3 * idx + 2]
                out[base + x * 4 + 3] = trns[idx] if idx < len(trns) else 255
    return w, h, bytes(out)


def _read_image_rgba(src: Path, master: int = 512) -> Optional[tuple[int, int, bytes]]:
    """读取图片并居中裁成正方形、缩放到 master×master 的 RGBA。失败返回 None。"""
    try:
        data = src.read_bytes()
    except OSError:
        return None
    if len(data) > 24 * 1024 * 1024:
        return None
    try:
        from PIL import Image  # type: ignore
    except Exception:
        Image = None  # type: ignore
    if Image is not None:
        try:
            import io
            with Image.open(io.BytesIO(data)) as im:
                im = im.convert("RGBA")
                w, h = im.size
                side = min(w, h)
                if side <= 0:
                    return None
                left = (w - side) // 2
                top = (h - side) // 2
                im = im.crop((left, top, left + side, top + side)).resize((master, master), Image.LANCZOS)
                return master, master, im.tobytes()
        except Exception:
            pass
    dec = _decode_png_rgba(data)
    if not dec:
        return None
    w, h, rgba = dec
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    out = bytearray(master * master * 4)
    for oy in range(master):
        sy = top + int((oy + 0.5) * side / master)
        if sy >= h:
            sy = h - 1
        for ox in range(master):
            sx = left + int((ox + 0.5) * side / master)
            if sx >= w:
                sx = w - 1
            si = (sy * w + sx) * 4
            di = (oy * master + ox) * 4
            out[di:di + 4] = rgba[si:si + 4]
    return master, master, bytes(out)


def _custom_bg_hex(master_rgba: bytes, master: int = 512) -> str:
    """取自定义图标四周边缘像素的平均色，作为自适应图标背景色（遮罩外溢时与图片底色一致）。"""
    r = g = b = n = 0
    for i in range(master):
        for idx in (i, (master - 1) * master + i):
            j = idx * 4
            if master_rgba[j + 3] > 40:
                r += master_rgba[j]
                g += master_rgba[j + 1]
                b += master_rgba[j + 2]
                n += 1
        for idx in (i * master, i * master + master - 1):
            j = idx * 4
            if master_rgba[j + 3] > 40:
                r += master_rgba[j]
                g += master_rgba[j + 1]
                b += master_rgba[j + 2]
                n += 1
    if n == 0:
        return "#1E293B"
    return "#%02X%02X%02X" % (r // n, g // n, b // n)


def _render_custom_legacy_rows(master_rgba: bytes, size: int, master: int = 512) -> list[bytes]:
    """自定义图片 → 传统圆角方形图标。"""
    half = size * 0.5
    r = size * 0.225
    rows: list[bytes] = []
    for py in range(size):
        yc = py + 0.5 - half
        dy = abs(yc) - (half - r)
        my = int((py + 0.5) * master / size)
        if my >= master:
            my = master - 1
        row = bytearray()
        for px in range(size):
            xc = px + 0.5 - half
            dx = abs(xc) - (half - r)
            ox = dx if dx > 0 else 0.0
            oy = dy if dy > 0 else 0.0
            inner = dx if dx > dy else dy
            if inner < 0:
                inner = 0.0
            cov = 0.5 - (math.hypot(ox, oy) + inner - r)
            if cov <= 0.0:
                row.extend(b"\x00\x00\x00\x00")
                continue
            if cov > 1.0:
                cov = 1.0
            mx = int((px + 0.5) * master / size)
            if mx >= master:
                mx = master - 1
            j = (my * master + mx) * 4
            a = master_rgba[j + 3] / 255.0
            row.extend((master_rgba[j], master_rgba[j + 1], master_rgba[j + 2], int(a * cov * 255.0 + 0.5)))
        rows.append(bytes(row))
    return rows


def _render_custom_fg_rows(master_rgba: bytes, size: int, master: int = 512) -> list[bytes]:
    """自定义图片 → 自适应前景：108dp 画布中央按 84/108 放整张图，四周透明（遮罩裁切后主体完整）。"""
    side = max(1, int(round(size * 84.0 / 108.0)))
    off = (size - side) // 2
    zero = b"\x00\x00\x00\x00"
    rows: list[bytes] = []
    for py in range(size):
        if not (off <= py < off + side):
            rows.append(zero * size)
            continue
        my = int((py - off + 0.5) * master / side)
        if my >= master:
            my = master - 1
        row = bytearray()
        if off > 0:
            row.extend(zero * off)
        for px in range(side):
            mx = int((px + 0.5) * master / side)
            if mx >= master:
                mx = master - 1
            j = (my * master + mx) * 4
            row.extend(master_rgba[j:j + 4])
        tail = size - off - side
        if tail > 0:
            row.extend(zero * tail)
        rows.append(bytes(row))
    return rows


def _write_icon_resources(res_dir: Path, label: str, custom_rgba: Optional[bytes]) -> dict:
    """生成并写入图标资源：5 档传统 mipmap + 5 档自适应前景 + 背景色 + mipmap-anydpi-v26 自适应 XML。"""
    legacy: dict[str, bytes] = {}
    fg: dict[str, bytes] = {}
    info: dict = {}
    if custom_rgba is not None:
        bg_hex = _custom_bg_hex(custom_rgba)
        for dpi, px in _LEGACY_ICON_SIZES:
            legacy[dpi] = _encode_png(px, px, _render_custom_legacy_rows(custom_rgba, px))
        for dpi, px in _ADAPTIVE_FG_SIZES:
            fg[dpi] = _encode_png(px, px, _render_custom_fg_rows(custom_rgba, px))
        info["icon_source"] = "custom"
    else:
        pal_idx, glyph_idx, digest = _default_icon_seed(label)
        c1, c2 = _ICON_PALETTES[pal_idx]
        bg_hex = "#%02X%02X%02X" % c1
        master = _glyph_alpha_master(glyph_idx)
        for dpi, px in _LEGACY_ICON_SIZES:
            legacy[dpi] = _encode_png(px, px, _render_default_legacy_rows(px, c1, c2, master))
        for dpi, px in _ADAPTIVE_FG_SIZES:
            fg[dpi] = _encode_png(px, px, _render_default_fg_rows(px, master))
        info["icon_source"] = "generated"
        info["icon_glyph"] = _GLYPH_NAMES[glyph_idx]
        info["icon_digest"] = digest

    for dpi, _px in _LEGACY_ICON_SIZES:
        d = res_dir / f"mipmap-{dpi}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "ic_launcher.png").write_bytes(legacy[dpi])
        (d / "ic_launcher_fg.png").write_bytes(fg[dpi])

    values_dir = res_dir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    (values_dir / "colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        f'    <color name="ic_launcher_bg">{bg_hex}</color>\n</resources>\n',
        encoding="utf-8",
    )
    anydpi = res_dir / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    (anydpi / "ic_launcher.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@color/ic_launcher_bg" />\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_fg" />\n'
        '</adaptive-icon>\n',
        encoding="utf-8",
    )
    info["icon_bg_hex"] = bg_hex
    info["icon_sha256"] = hashlib.sha256(legacy["xxxhdpi"]).hexdigest()
    return info


# ---------------------------------------------------------------------------
# 屏幕方向：游戏按画布宽高比自动锁定；普通网页/显式 sensor 不锁
# ---------------------------------------------------------------------------
_CANVAS_TAG_RE = re.compile(r"<canvas\b[^>]*>", re.I)
_ATTR_W_RE = re.compile(r"""\bwidth\s*=\s*["']?(\d{2,5})""", re.I)
_ATTR_H_RE = re.compile(r"""\bheight\s*=\s*["']?(\d{2,5})""", re.I)
_CSS_AR_RE = re.compile(r"aspect-ratio\s*:\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", re.I)
_VH_MUL_RE = re.compile(r"min\(\s*100vw\s*,\s*(?:calc\(\s*)?100vh\s*\*\s*(\d+(?:\.\d+)?)", re.I)
_JS_WH_RE = re.compile(r"\.width\s*=\s*(\d{3,4})\s*[;\n]\s*[^\n;]{0,40}?\.height\s*=\s*(\d{3,4})")
_JS_OBJ_RE = re.compile(r"\{\s*width\s*:\s*(\d{3,4})\s*,\s*height\s*:\s*(\d{3,4})")


def _reasonable_ratio(w: float, h: float) -> Optional[float]:
    try:
        if w < 100 or h < 100 or w > 8000 or h > 8000:
            return None
        r = float(w) / float(h)
    except Exception:
        return None
    return r if 0.3 <= r <= 3.5 else None


def _detect_meta_orientation(html: str) -> str:
    """HTML 里 <meta name="pomeloz-orientation" content="landscape|portrait"> 显式声明。"""
    for m in re.finditer(r"<meta\b[^>]*>", html or "", re.I):
        tag = m.group(0)
        if "pomeloz-orientation" not in tag.lower():
            continue
        cm = re.search(r"""content\s*=\s*["']?\s*(landscape|portrait)""", tag, re.I)
        if cm:
            return cm.group(1).lower()
    return ""


def _detect_canvas_ratio(html: str) -> Optional[float]:
    """从 HTML 里猜主画布宽高比（宽/高）。找不到返回 None。"""
    text = html or ""
    for m in _CANVAS_TAG_RE.finditer(text):
        tag = m.group(0)
        wm = _ATTR_W_RE.search(tag)
        hm = _ATTR_H_RE.search(tag)
        if wm and hm:
            r = _reasonable_ratio(float(wm.group(1)), float(hm.group(1)))
            if r:
                return r
    for rx, swap in ((_CSS_AR_RE, False), (_CSS_AR_RE, True)):
        for m in rx.finditer(text):
            w, h = float(m.group(1)), float(m.group(2))
            if swap:
                w, h = h, w
            if w >= 100 or h >= 100:
                r = _reasonable_ratio(w * 10, h * 10)
                if r:
                    return r
    for m in _VH_MUL_RE.finditer(text):
        try:
            r = float(m.group(1))
            if 0.3 <= r <= 3.5:
                return r
        except Exception:
            pass
    for rx in (_JS_WH_RE, _JS_OBJ_RE):
        for m in rx.finditer(text):
            r = _reasonable_ratio(float(m.group(1)), float(m.group(2)))
            if r:
                return r
    return None


def _resolve_orientation(orientation: str, html: str) -> tuple[str, str]:
    """返回 (manifest 取值 landscape/portrait/unspecified, 说明)。"""
    raw = str(orientation or "auto").strip().lower()
    if raw in ("landscape", "portrait"):
        return raw, f"按参数 orientation={raw} 锁定{'横屏' if raw == 'landscape' else '竖屏'}"
    if raw in ("sensor", "unspecified", "any", "none", "free"):
        return "unspecified", "按参数不锁屏幕方向（跟随系统传感器旋转）"
    meta_o = _detect_meta_orientation(html)
    if meta_o:
        return meta_o, f"按 HTML 的 <meta name=\"pomeloz-orientation\"> 锁定{'横屏' if meta_o == 'landscape' else '竖屏'}"
    try:
        from backend.tools.web_smoke import looks_like_game
        is_game = looks_like_game(html)
    except Exception:
        is_game = "<canvas" in (html or "").lower()
    if not is_game:
        return "unspecified", "普通网页不锁屏幕方向"
    ratio = _detect_canvas_ratio(html)
    if ratio is not None:
        if ratio >= 1.3:
            return "landscape", f"检测到横版画布（宽高比 {ratio:.2f}），已自动锁定横屏"
        if ratio <= 0.77:
            return "portrait", f"检测到竖版画布（宽高比 {ratio:.2f}），已自动锁定竖屏"
    return "unspecified", "画布接近方形或未识别到固定画布，不锁屏幕方向"


def _wrap_batch(argv: list) -> list[str]:
    out = [str(a) for a in argv]
    if sys.platform == "win32" and out[0].lower().endswith((".bat", ".cmd")):
        return ["cmd", "/c"] + out
    return out


async def _exec(argv: list, cwd: Path, timeout: int = 120) -> tuple[int, str]:
    from backend.agent.task_verification import _run_cmd
    return await _run_cmd(_wrap_batch(argv), cwd=cwd, timeout=timeout)


def _collect_html_assets(html_path: Path, assets_dir: Path) -> list[str]:
    """把 index.html 以及它相对引用的本地 js/css/图片一起放进 assets/。"""
    text = html_path.read_text(encoding="utf-8", errors="replace")
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "index.html").write_text(text, encoding="utf-8")
    copied = ["index.html"]

    refs: list[str] = []
    # src/href 同时支持带引号和不带引号的写法：<script src="./game.js"> / <script src=game.js>
    for m in re.finditer(r"""(?:src|href)\s*=\s*(?:["']([^"']+)["']|([^\s>"']+))""", text, re.I):
        refs.append((m.group(1) or m.group(2) or "").strip())
    for m in re.finditer(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", text, re.I):
        refs.append(m.group(1).strip())
    for m in re.finditer(r"""@import\s+(?:url\(\s*)?['"]?([^'")\s;]+)""", text, re.I):
        refs.append(m.group(1).strip())

    # 只收集 HTML 真正引用到的本地文件。
    # 以前这里会把 HTML 同目录的所有 .js/.css 一律塞进 APK：模型写游戏时常在同目录留下
    # _smoke.js / _verify.js 之类的临时验证脚本，结果单文件游戏的 APK 里被打进一堆垃圾脚本。
    seen: set[str] = set()
    queue = list(refs)

    while queue:
        ref = queue.pop(0)
        if not ref or ref in seen:
            continue
        seen.add(ref)
        low = ref.lower()
        if low.startswith(("http://", "https://", "//", "data:", "blob:", "javascript:", "#", "file://")):
            continue
        clean = ref.split("?")[0].split("#")[0].strip()
        if clean.startswith("./"):
            clean = clean[2:]
        clean = clean.lstrip("/")
        if not clean or ".." in Path(clean).parts:
            continue
        src = (html_path.parent / clean).resolve()
        try:
            src.relative_to(html_path.parent.resolve())
        except ValueError:
            continue
        if not src.is_file():
            continue
        dest = (assets_dir / clean).resolve()
        try:
            dest.relative_to(assets_dir.resolve())
        except ValueError:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        if clean not in copied:
            copied.append(clean)
    return copied


_AUTO_ICON_NAMES = ("icon.png", "icon.jpg", "icon.jpeg", "icon.webp", "appicon.png", "appicon.jpg", "logo.png")


async def build_web_apk(
    html_path: str,
    output_path: str = "",
    app_name: str = "",
    package_name: str = "com.pomeloz.game",
    icon_path: str = "",
    orientation: str = "auto",
    project_path=None,
    timeout: int = 240,
) -> str:
    root = Path(project_path).resolve() if project_path else Path.cwd()
    raw_html = Path(str(html_path).strip().strip('"').strip("'")).expanduser()
    hp = (raw_html if raw_html.is_absolute() else (root / raw_html)).resolve()
    if not hp.is_file():
        return f"APK 构建失败：找不到 HTML 文件 {hp}"
    if hp.suffix.lower() not in (".html", ".htm"):
        return f"APK 构建失败：{hp} 不是 HTML 文件"

    # 包名合法性校验
    pkg = str(package_name or "com.pomeloz.game").strip()
    if not re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", pkg):
        return f"APK 构建失败：package_name 不合法（需如 com.example.game）：{pkg}"

    label = (app_name or hp.stem).strip()[:30] or "Game"
    if output_path and str(output_path).strip():
        ro = Path(str(output_path).strip().strip('"').strip("'"))
        out_apk = (ro if ro.is_absolute() else (root / ro)).resolve()
    else:
        out_apk = (root / f"{hp.stem}.apk").resolve()
    if out_apk.suffix.lower() != ".apk":
        out_apk = out_apk.with_suffix(".apk")
    out_dir = out_apk.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    # 图标来源：icon_path 指定 > HTML 同目录自动发现 icon.png 等 > 按应用名生成专属默认图标
    html_text = hp.read_text(encoding="utf-8", errors="replace")
    custom_rgba: Optional[bytes] = None
    icon_origin = ""
    if str(icon_path or "").strip():
        ip = Path(str(icon_path).strip().strip('"').strip("'")).expanduser()
        if not ip.is_absolute():
            ip = (root / ip).resolve()
        if not ip.is_file():
            return f"APK 构建失败：找不到图标文件 {ip}"
        loaded = _read_image_rgba(ip, 512)
        if not loaded:
            return f"APK 构建失败：图标文件读取失败或格式不支持（请用 PNG/JPG/WebP 正方形图片）：{ip}"
        custom_rgba = loaded[2]
        icon_origin = f"自定义图标 {ip.name}"
    else:
        for cand_name in _AUTO_ICON_NAMES:
            cand = hp.parent / cand_name
            if cand.is_file():
                loaded = _read_image_rgba(cand, 512)
                if loaded:
                    custom_rgba = loaded[2]
                    icon_origin = f"自动发现同目录图片 {cand_name}"
                    break

    resolved_orientation, orientation_note = _resolve_orientation(orientation, html_text)

    ti = find_build_tools()
    bt = ti.get("build_tools")
    aj = ti.get("android_jar")
    javac = ti.get("javac")
    keytool = ti.get("keytool")
    missing = []
    if not bt or not (Path(bt) / "aapt2.exe").is_file():
        missing.append("Android build-tools (aapt2)")
    if not aj:
        missing.append("platforms/android-*/android.jar")
    if not javac:
        missing.append("JDK javac（请安装 JDK 11+ 并加入 PATH）")
    if not keytool:
        missing.append("JDK keytool")
    if missing:
        return "APK 构建失败：本机缺少必要工具链：" + "、".join(missing) + "。请确认已安装 Android SDK build-tools 与 JDK。"

    bt = Path(bt)
    aapt2 = bt / ("aapt2.exe" if os.name == "nt" else "aapt2")
    zipalign = bt / ("zipalign.exe" if os.name == "nt" else "zipalign")
    apksigner = bt / ("apksigner.bat" if os.name == "nt" else "apksigner")
    d8 = bt / ("d8.bat" if os.name == "nt" else "d8")

    logs: list[str] = []
    build_t0 = time.time()

    try:
        with tempfile.TemporaryDirectory(prefix="pomeloz_apkbuild_") as td:
            st = Path(td)
            res_dir = st / "res"
            src_dir = (st / "java_src" / pkg.replace(".", "\\"))
            src_dir.mkdir(parents=True, exist_ok=True)
            assets_dir = st / "assets"
            copied_assets = _collect_html_assets(hp, assets_dir)

            # 1) 图标：5 档传统 mipmap + 5 档自适应前景 + 背景色 + mipmap-anydpi-v26 自适应 XML
            icon_info = _write_icon_resources(res_dir, label, custom_rgba)
            if custom_rgba is not None:
                logs.append(
                    f"图标：{icon_origin} → 生成 5 档传统图标 + Android 8+ 自适应图标（背景 {icon_info['icon_bg_hex']}）"
                )
            else:
                logs.append(
                    f"图标：未提供专属图片，已按应用名「{label}」生成专属图标"
                    f"（背景 {icon_info['icon_bg_hex']} / 图案 {icon_info['icon_glyph']} / 摘要 {icon_info['icon_digest']}）"
                    f"→ 5 档传统图标 + Android 8+ 自适应图标"
                )

            # 2) AndroidManifest.xml + MainActivity.java（按需锁屏幕方向 + 沉浸式全屏）
            orientation_attr = (
                f' android:screenOrientation="{resolved_orientation}"'
                if resolved_orientation in ("landscape", "portrait") else ""
            )
            manifest_xml = _MANIFEST_TEMPLATE.format(
                package_attr=quoteattr(pkg),
                label_attr=quoteattr(label),
                orientation_attr=orientation_attr,
            )
            manifest_path = st / "AndroidManifest.xml"
            manifest_path.write_text(manifest_xml, encoding="utf-8")
            java_file = src_dir / "MainActivity.java"
            java_file.write_text(_JAVA_TEMPLATE.format(package_name=pkg), encoding="utf-8")
            logs.append(f"屏幕方向：{orientation_note}（screenOrientation={resolved_orientation}）")

            # 3) aapt2 compile
            compiled_zip = st / "compiled_res.zip"
            rc, out = await _exec([aapt2, "compile", "--dir", res_dir, "-o", compiled_zip], st, timeout=90)
            if rc != 0 or not compiled_zip.is_file():
                return "APK 构建失败：aapt2 compile 未通过：\n" + out[-2000:]
            logs.append("aapt2 compile 通过")

            # 4) aapt2 link
            base_apk = st / "base.apk"
            rc, out = await _exec([
                aapt2, "link", "-o", base_apk, "-I", aj, "--manifest", manifest_path,
                "--min-sdk-version", "24", "--target-sdk-version", "34", compiled_zip,
            ], st, timeout=90)
            if rc != 0 or not base_apk.is_file():
                return "APK 构建失败：aapt2 link 未通过：\n" + out[-2000:]
            logs.append("aapt2 link 通过")

            # 5) javac
            classes_dir = st / "classes"
            classes_dir.mkdir(parents=True, exist_ok=True)
            rc, out = await _exec([
                javac, "-source", "8", "-target", "8", "-encoding", "UTF-8",
                "-classpath", aj, "-d", classes_dir, java_file,
            ], st, timeout=90)
            if rc != 0:
                return "APK 构建失败：javac 编译 MainActivity 失败：\n" + out[-2000:]
            logs.append("javac 编译通过（Java 8 class，沉浸式全屏壳）")

            # 6) d8（输出目录必须先创建存在）
            dex_dir = st / "dex_out"
            dex_dir.mkdir(parents=True, exist_ok=True)
            class_files = [str(p) for p in classes_dir.rglob("*.class")]
            rc, out = await _exec([
                d8, "--release", "--min-api", "24", "--lib", aj, "--output", dex_dir, *class_files,
            ], st, timeout=120)
            dex_file = dex_dir / "classes.dex"
            if rc != 0 or not dex_file.is_file():
                return "APK 构建失败：d8 生成 DEX 失败：\n" + out[-2000:]
            logs.append(f"d8 生成 classes.dex（{dex_file.stat().st_size} 字节）")

            # 7) 合并 base.apk + classes.dex + assets -> combined.apk
            combined = st / "combined.apk"
            with zipfile.ZipFile(base_apk, "r") as zin, zipfile.ZipFile(combined, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    if item.filename == "classes.dex" or item.filename.startswith("assets/"):
                        continue
                    zout.writestr(item, zin.read(item.filename))
                zout.write(dex_file, "classes.dex")
                for af in sorted(assets_dir.rglob("*")):
                    if af.is_file():
                        zout.write(af, "assets/" + af.relative_to(assets_dir).as_posix())

            # 8) zipalign
            aligned = st / "aligned.apk"
            rc, out = await _exec([zipalign, "-f", "-p", "4", combined, aligned], st, timeout=60)
            if rc != 0 or not aligned.is_file():
                return "APK 构建失败：zipalign 对齐失败：\n" + out[-1500:]

            # 9) keystore 复用（密码落盘到 .pomeloz-build.json，不再靠模型记忆）
            meta_file = out_dir / ".pomeloz-build.json"
            meta = {}
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    meta = {}
            ks_path = Path(meta.get("keystore_path") or "") if meta.get("keystore_path") else None
            alias = str(meta.get("alias") or "pomeloz")
            storepass = str(meta.get("storepass") or "")
            keypass = str(meta.get("keypass") or storepass)

            need_new_ks = True
            if ks_path and ks_path.is_file() and storepass:
                rc_kl, _ = await _exec([
                    keytool, "-list", "-keystore", ks_path, "-storepass", storepass, "-alias", alias,
                ], out_dir, timeout=45)
                if rc_kl == 0:
                    need_new_ks = False
            if need_new_ks:
                # 不覆盖已有但密码不明的旧文件，用带时间戳的新文件名
                base_name = "pomeloz-release.keystore"
                cand_ks = out_dir / base_name
                if cand_ks.exists():
                    cand_ks = out_dir / f"pomeloz-release-{time.strftime('%m%d%H%M%S')}.keystore"
                storepass = "PZ" + secrets.token_hex(5)
                keypass = storepass
                alias = "pomeloz"
                rc_kg, out_kg = await _exec([
                    keytool, "-genkeypair", "-v", "-keystore", cand_ks, "-storetype", "PKCS12",
                    "-keyalg", "RSA", "-keysize", "2048", "-validity", "10950",
                    "-alias", alias, "-storepass", storepass, "-keypass", keypass,
                    "-dname", "CN=PomeloZ, OU=Mobile, O=PomeloZ, C=CN",
                ], out_dir, timeout=60)
                if rc_kg != 0 or not cand_ks.is_file():
                    return "APK 构建失败：keytool 生成签名密钥库失败：\n" + out_kg[-1500:]
                ks_path = cand_ks
                logs.append(f"已生成新密钥库并保存密码记录到 {meta_file.name}（后续自动复用）")
            else:
                logs.append("复用已有密钥库（密码记录匹配，无需重建）")

            try:
                meta_file.write_text(json.dumps({
                    "keystore_path": str(ks_path),
                    "alias": alias,
                    "storepass": storepass,
                    "keypass": keypass,
                    "package_name": pkg,
                    "label": label,
                    "orientation": resolved_orientation,
                    "icon_source": icon_info.get("icon_source"),
                    "icon_origin": icon_origin or "generated",
                    "icon_bg_hex": icon_info.get("icon_bg_hex"),
                    "icon_sha256": icon_info.get("icon_sha256"),
                    "adaptive_icon": True,
                }, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as e:
                logs.append(f"保存密钥配置提示：{e}")

            # 10) apksigner sign
            rc, out = await _exec([
                apksigner, "sign", "--ks", ks_path, "--ks-key-alias", alias,
                "--ks-pass", f"pass:{storepass}", "--key-pass", f"pass:{keypass}",
                "--out", out_apk, aligned,
            ], out_dir, timeout=90)
            if rc != 0 or not out_apk.is_file():
                return "APK 构建失败：apksigner 签名失败：\n" + out[-2000:]
            logs.append(f"apksigner 签名完成（{time.time() - build_t0:.1f}s）")

        # 11) 自动跑完整交付验收（签名 + zip CRC + 图标/自适应/方向 + 包内 HTML 浏览器行为冒烟 + 静态接线检查）
        report = await verify_apk(str(out_apk), str(root))
        pkg_size = out_apk.stat().st_size
        rel_out = out_apk.relative_to(root).as_posix() if root in (out_apk, *out_apk.parents) else str(out_apk)
        summary_head = (
            f"APK 构建成功并已通过全部自动验收：{rel_out}（{pkg_size / 1024:.1f}KB / {pkg_size} 字节，"
            f"app 名称「{label}」，包名 {pkg}，assets 文件 {len(copied_assets)} 个）\n"
            if report.startswith("APK 验收通过")
            else f"APK 已生成在 {out_apk}（{pkg_size / 1024:.1f}KB），但自动验收未通过，请勿宣称验证完成：\n"
        )
        return summary_head + "\n构建步骤：\n- " + "\n- ".join(logs) + "\n\n" + report
    except Exception as e:
        import traceback
        return f"APK 构建异常：{type(e).__name__}: {e}\n{traceback.format_exc()[-1200:]}"


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "build_web_apk",
            "description": (
                "把 HTML 网页/小游戏一键打包成可安装的安卓签名 APK（自动调用 aapt2/javac/d8/zipalign/apksigner），"
                "并自动完成严格验收：验签、解压包内 HTML 跑无头浏览器行为冒烟与死函数/未接线检查、"
                "检查图标/自适应图标/屏幕方向。"
                "内置正确的 WebView 原生壳（已开 JS 与 DOM storage、返回键安全处理不会空指针崩溃、沉浸式全屏）；"
                "默认按应用名生成专属配色+图案的图标（不同游戏图标不会撞脸），也支持 icon_path 传专属图标图片；"
                "默认按画布宽高比自动锁定横屏/竖屏（横版游戏竖着打开不会缩成一条）；"
                "密钥库与密码自动保存在输出目录 .pomeloz-build.json 并在后续构建复用。"
                "做安卓 APK 交付时优先用它，不要用 run_shell 手敲一长串 aapt2/d8 命令。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "html_path": {"type": "string", "description": "要打包的 HTML 文件路径（相对项目根目录或绝对路径）。HTML 里 src/href/url() 实际引用到的本地 js/css/图片会一并打进 assets/（没被引用的临时脚本不会打进去）。"},
                    "output_path": {"type": "string", "description": "输出 APK 路径（如 PlaneWar.apk），默认与 HTML 同名放在项目根目录"},
                    "app_name": {"type": "string", "description": "桌面图标下方显示的应用名称（中文也可以）；没传 icon_path 且目录里没有 icon.png 时，图标配色与图案由它决定"},
                    "package_name": {"type": "string", "description": "Android 包名，默认 com.pomeloz.game（不同游戏请用不同包名，否则会互相覆盖安装）"},
                    "icon_path": {"type": "string", "description": "可选：专属桌面图标图片（正方形 PNG/JPG/WebP，建议 512×512 以上）。不传时自动找 HTML 同目录的 icon.png/logo.png；再没有就按应用名生成专属默认图标。"},
                    "orientation": {"type": "string", "enum": ["auto", "landscape", "portrait", "sensor"], "description": "屏幕方向：auto（默认，游戏按画布宽高比自动锁横屏/竖屏）、landscape、portrait、sensor（不锁方向）。"},
                },
                "required": ["html_path"],
            },
        },
    }


build_web_apk.schema = schema