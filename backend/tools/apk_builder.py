"""build_web_apk —— 把单个 HTML 网页/小游戏打包成签名安卓 APK，并自动跑交付验收。

解决的核心问题（来自真实事故复盘）：
- 模型每次手敲十几条 aapt2/javac/d8 命令在 PowerShell 引号与路径参数上反复翻车；
- 原生壳手写 onBackPressed 用 findViewById(0) 导致按返回键 NPE 闪退；
- keystore 密码靠模型记忆，换轮次后忘记密码反复重建；
- 只跑 apksigner verify 和 zipfile list 就宣称「验证通过」，不看包内游戏能不能玩。
"""
from __future__ import annotations

import asyncio
import html as _html
import json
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
import android.os.Bundle;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;

public class MainActivity extends Activity {{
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
        wv.loadUrl("file:///android_asset/index.html");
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
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
'''


# ---------------------------------------------------------------------------
# 纯标准库 PNG 图标生成（带圆角背景 + 简洁飞船图案，不依赖 Pillow 是否打进 PyInstaller）
# ---------------------------------------------------------------------------
def _point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def _make_png(size: int) -> bytes:
    c1 = (15, 23, 42)     # slate-900
    c2 = (30, 64, 175)    # blue-800
    poly = [(0.5, 0.14), (0.72, 0.62), (0.88, 0.76), (0.88, 0.84), (0.5, 0.74),
            (0.12, 0.84), (0.12, 0.76), (0.28, 0.62)]
    flame = [(0.42, 0.76), (0.58, 0.76), (0.5, 0.92)]
    win_poly = [(0.5, 0.27), (0.57, 0.46), (0.43, 0.46)]
    rows = []
    r = size * 0.2
    for y in range(size):
        row = bytearray([0])  # filter type 0
        for x in range(size):
            # 圆角矩形判断
            nx, ny = (x + 0.5) / size, (y + 0.5) / size
            cx = min(max(nx * size, r), size - r)
            cy = min(max(ny * size, r), size - r)
            if (nx * size - cx) ** 2 + (ny * size - cy) ** 2 > r * r:
                row.extend((0, 0, 0, 0))
                continue
            t = ny
            cr = int(c1[0] + (c2[0] - c1[0]) * t)
            cg = int(c1[1] + (c2[1] - c1[1]) * t)
            cb = int(c1[2] + (c2[2] - c1[2]) * t)
            col = (cr, cg, cb, 255)
            if _point_in_poly(nx, ny, flame):
                col = (251, 146, 60, 255)
            if _point_in_poly(nx, ny, poly):
                col = (34, 211, 238, 255)
            if _point_in_poly(nx, ny, win_poly):
                col = (15, 23, 42, 255)
            row.extend(col)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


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


async def build_web_apk(
    html_path: str,
    output_path: str = "",
    app_name: str = "",
    package_name: str = "com.pomeloz.game",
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

            # 1) 图标（多分辨率，不再只有 117 字节占位图和缺 xxhdpi）
            for dpi, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
                d = res_dir / f"mipmap-{dpi}"
                d.mkdir(parents=True, exist_ok=True)
                (d / "ic_launcher.png").write_bytes(_make_png(px))
            logs.append(f"图标已生成 mdpi/hdpi/xhdpi/xxhdpi/xxxhdpi 共 5 档真实 PNG")

            # 2) AndroidManifest.xml + MainActivity.java
            manifest_xml = _MANIFEST_TEMPLATE.format(
                package_attr=quoteattr(pkg),
                label_attr=quoteattr(label),
            )
            manifest_path = st / "AndroidManifest.xml"
            manifest_path.write_text(manifest_xml, encoding="utf-8")
            java_file = src_dir / "MainActivity.java"
            java_file.write_text(_JAVA_TEMPLATE.format(package_name=pkg), encoding="utf-8")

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
            logs.append("javac 编译通过（Java 8 class）")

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

        # 11) 自动跑完整交付验收（签名 + zip CRC + 包内 HTML 浏览器行为冒烟 + 静态接线检查）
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
                "并自动完成严格验收：验签、解压包内 HTML 跑无头浏览器行为冒烟与死函数/未接线检查。"
                "内置正确的 WebView 原生壳（已开 JS 与 DOM storage、返回键安全处理不会空指针崩溃）与多分辨率图标，"
                "密钥库与密码自动保存在输出目录 .pomeloz-build.json 并在后续构建复用。"
                "做安卓 APK 交付时优先用它，不要用 run_shell 手敲一长串 aapt2/d8 命令。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "html_path": {"type": "string", "description": "要打包的 HTML 文件路径（相对项目根目录或绝对路径）。HTML 里 src/href/url() 实际引用到的本地 js/css/图片会一并打进 assets/（没被引用的临时脚本不会打进去）。"},
                    "output_path": {"type": "string", "description": "输出 APK 路径（如 PlaneWar.apk），默认与 HTML 同名放在项目根目录"},
                    "app_name": {"type": "string", "description": "桌面图标下方显示的应用名称（中文也可以）"},
                    "package_name": {"type": "string", "description": "Android 包名，默认 com.pomeloz.game"},
                },
                "required": ["html_path"],
            },
        },
    }


build_web_apk.schema = schema

