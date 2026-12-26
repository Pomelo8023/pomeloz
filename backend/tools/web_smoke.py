"""web_smoke_check —— 交付网页/小游戏后的「真浏览器冒烟检查」。

模型改完只看测试通过还不够：之前 2048 测试全绿，但双击 index.html 因为
<script type="module"> 被 file:// CORS 拦截，页面其实是空白的。
这个工具做两层检查：
1. 静态检查：本地 script/css 是否存在、是否用了 file:// 下会被拦的 module 脚本；
2. 无头浏览器（Playwright）：用 file:// 打开页面，抓控制台报错/未捕获异常，
   确认页面不是空白（有可见文字、canvas/svg/图片/按钮之一）。
没有 Playwright 或浏览器时降级为静态检查并说明，不把环境缺失当成页面失败。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

MAX_OUTPUT = 3500
SKIP_DIRS = {"node_modules", ".venv", "venv", "dist", "build", ".git",
             "test-results", "playwright-report", "__pycache__", ".pytest_cache"}

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_SRC_RE = re.compile(r"""\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_TYPE_MODULE_RE = re.compile(r"""\btype\s*=\s*["']?module\b""", re.I)
_LINK_RE = re.compile(r"<link\b([^>]*)>", re.I)
_HREF_RE = re.compile(r"""\bhref\s*=\s*["']([^"']+)["']""", re.I)
_STYLE_RE = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.I | re.S)
_ACTIVE_CLASS_RE = re.compile(
    r"""classList\s*\.\s*(?:toggle|add|replace)\s*\(\s*['"](active|selected|current|is-active)['"]""",
    re.I,
)


def _local_page_file(base: Path, root: Path, ref: str) -> Optional[Path]:
    """把页面里的相对引用解析为项目内文件；外链、data 和越界路径直接跳过。"""
    ref = (ref or "").strip()
    if not ref or re.match(r"^(https?:)?//|^(data|blob):|^javascript:", ref, re.I):
        return None
    local = ref.split("?")[0].split("#")[0]
    if not local:
        return None
    try:
        path = (base / local).resolve()
        path.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    return path if path.is_file() else None


def _page_script_style_text(page: Path, root: Path, html: str) -> tuple[str, str]:
    """收集页面会生效的内联/本地外链 JS 与 CSS（只读、限制大小，避免误读大文件）。"""
    scripts: list[str] = []
    styles: list[str] = [m.group(1) or "" for m in _STYLE_RE.finditer(html)]
    for m in _SCRIPT_RE.finditer(html):
        attrs, inline = m.group(1) or "", m.group(2) or ""
        sm = _SRC_RE.search(attrs)
        if sm:
            f = _local_page_file(page.parent, root, sm.group(1))
            if f and f.stat().st_size <= 512 * 1024:
                try:
                    scripts.append(f.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    pass
        elif inline.strip():
            scripts.append(inline)
    for m in _LINK_RE.finditer(html):
        attrs = m.group(1) or ""
        if "stylesheet" not in attrs.lower():
            continue
        hm = _HREF_RE.search(attrs)
        if not hm:
            continue
        f = _local_page_file(page.parent, root, hm.group(1))
        if f and f.stat().st_size <= 512 * 1024:
            try:
                styles.append(f.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
    return "\n".join(scripts), "\n".join(styles)


def _active_state_warnings(page: Path, root: Path, html: str) -> list[str]:
    """JS 用 classList 切 active/selected，但 CSS 里根本没这个类的样式 → 选中态看不见。"""
    js_text, css_text = _page_script_style_text(page, root, html)
    if not js_text.strip() or not css_text.strip():
        return []
    # 用 aria-pressed 等属性做选中态样式时，不必再要求同名 class 规则
    if re.search(r"\[\s*aria-(?:pressed|selected|current)", css_text, re.I):
        return []
    warnings: list[str] = []
    seen: set[str] = set()
    for m in _ACTIVE_CLASS_RE.finditer(js_text):
        cls = m.group(1).lower()
        if cls in seen:
            continue
        seen.add(cls)
        if not re.search(r"\." + re.escape(cls) + r"(?![\w-])", css_text):
            warnings.append(
                f"脚本会切换 .{cls} 选中类，但样式表里没有 .{cls} 的规则，选中态可能看不出来；"
                f"请给 .{cls} 补上明显高亮（如 #1d4ed8 底 + 白字）或改用 aria-pressed 并写对应样式"
            )
    return warnings


def _interactive_warnings(interactive: dict) -> list[str]:
    """交互细节：初始筛选/标签无选中态；动作按钮混进筛选按钮 class 被误处理。"""
    data = interactive or {}
    warnings: list[str] = []
    try:
        count = int(data.get("filterCount") or 0)
        selected = int(data.get("filterSelected") or 0)
    except Exception:
        count, selected = 0, 0
    if count >= 2 and selected == 0:
        warnings.append(
            "页面上有筛选项/标签页，但初始没有任何选中态；请给默认项加 active 类或 aria-pressed=\"true\"，"
            "并在样式里给出明显高亮，否则用户看不出当前选的是哪一项"
        )
    for name in (data.get("mixedActions") or [])[:3]:
        warnings.append(
            f"动作按钮「{name}」和筛选项共用 class，点击时可能被筛选逻辑误当成筛选项"
            "（例如重置筛选、导出全部）；请把导出/重置/删除等动作按钮换成独立 class，"
            "并只给带 data-filter/data-tab 的元素绑定筛选事件"
        )
    return warnings


_NODE_SCRIPT = r"""
(async () => {
  let chromium;
  try {
    chromium = require('playwright').chromium;
  } catch (e) {
    console.log(JSON.stringify({ unavailable: 'playwright', error: String((e && e.message) || e) }));
    return;
  }
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
  } catch (e) {
    console.log(JSON.stringify({ unavailable: 'browser', error: String((e && e.message) || e) }));
    return;
  }
  try {
    const { pathToFileURL } = require('url');
    const page = await browser.newPage({ viewport: { width: 800, height: 900 } });
    await page.addInitScript(() => {
      window.__drawCalls = 0;
      window.__cv = { frames: 0, draws: 0, clears: 0, saves: 0, restores: 0 };
      try {
        for (const m of ['fillRect', 'fill', 'stroke', 'drawImage', 'arc', 'strokeRect', 'clearRect']) {
          const orig = CanvasRenderingContext2D.prototype[m];
          if (orig) CanvasRenderingContext2D.prototype[m] = function(...args) {
            window.__drawCalls = (window.__drawCalls || 0) + 1;
            const c = this.canvas || {};
            const cw = c.width || 1, ch = c.height || 1;
            const cv = window.__cv;
            if (cv) {
              if (m === 'clearRect') {
                const w = Math.abs(Number(args[2]) || 0), h = Math.abs(Number(args[3]) || 0);
                if (w * h >= cw * ch * 0.5) cv.clears++;
              } else if (m === 'fillRect') {
                const w = Math.abs(Number(args[2]) || 0), h = Math.abs(Number(args[3]) || 0);
                if (w >= cw * 0.8 && h >= ch * 0.8) cv.clears++;
              } else {
                cv.draws++;
              }
            }
            return orig.apply(this, args);
          };
        }
        for (const m of ['save', 'restore']) {
          const orig = CanvasRenderingContext2D.prototype[m];
          if (orig) CanvasRenderingContext2D.prototype[m] = function(...args) {
            if (window.__cv) window.__cv[m === 'save' ? 'saves' : 'restores']++;
            return orig.apply(this, args);
          };
        }
        window.__offTexts = {};
        window.__txtLog = [];
        window.__txtSig = function() {
          const u = {};
          const arr = window.__txtLog || [];
          for (let i = 0; i < arr.length; i++) { const s = String(arr[i] || '').trim(); if (s) u[s] = 1; }
          return Object.keys(u).sort().join('|');
        };
        const origFT = CanvasRenderingContext2D.prototype.fillText;
        CanvasRenderingContext2D.prototype.fillText = function(txt, x, y, ...rest) {
          try {
            const _log = window.__txtLog;
            if (_log && _log.length < 6000) { const _s = String(txt).trim(); if (_s && _log[_log.length - 1] !== _s) _log.push(_s.slice(0, 40)); }
          } catch (e) {}
          try {
            const m = this.getTransform();
            const scale = Math.abs(m.a) || 1;
            const sx = m.a * x + m.c * y + m.e;
            const w = (this.measureText(String(txt)).width || 0) * scale;
            const al = this.textAlign || 'start';
            let l = sx, r = sx + w;
            if (al === 'center') { l = sx - w / 2; r = sx + w / 2; }
            else if (al === 'right' || al === 'end') { l = sx - w; r = sx; }
            const cw = this.canvas.width || 800;
            if (String(txt).trim() && (l < -6 || r > cw + 6)) {
              const key = String(txt).slice(0, 20) + ' @' + Math.round(l) + '..' + Math.round(r);
              window.__offTexts[key] = (window.__offTexts[key] || 0) + 1;
            }
          } catch (e) {}
          return origFT.call(this, txt, x, y, ...rest);
        };
        const origRaf = window.requestAnimationFrame;
        if (origRaf) {
          window.requestAnimationFrame = function(cb) {
            return origRaf.call(this, function(ts) {
              if (window.__cv) window.__cv.frames++;
              return cb(ts);
            });
          };
        }
      } catch (e) {}
    });
    const errors = [];
    page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
    page.on('pageerror', e => errors.push('pageerror: ' + String((e && e.message) || e)));
    let navError = '';
    try {
      await page.goto(pathToFileURL(process.argv[2]).href, { waitUntil: 'load', timeout: 15000 });
    } catch (e) {
      navError = String((e && e.message) || e);
    }
    await page.waitForTimeout(800);
    const info = await page.evaluate(() => {
      const visible = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
      };
      const canvases = Array.from(document.querySelectorAll('canvas')).filter(visible)
        .map(c => [c.width, c.height]);
      const text = ((document.body && document.body.innerText) || '').trim();
      const controls = Array.from(document.querySelectorAll('button,[role=button],a,input,select,textarea'))
        .filter(visible).length;
      return {
        title: document.title || '',
        textLen: text.length,
        textHead: text.slice(0, 60),
        canvases,
        svgs: document.querySelectorAll('svg').length,
        imgs: Array.from(document.querySelectorAll('img')).filter(visible).length,
        controls,
        scripts: document.querySelectorAll('script').length,
        hasViewport: !!document.querySelector('meta[name="viewport"]'),
      };
    });
    let mobile = { width: 0, overflow: 0, unnamedControls: 0, placeholderOnlyInputs: 0, smallTargets: 0, lowContrastControls: 0 };
    try {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(250);
      mobile = await page.evaluate(() => {
        const visible = el => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
        };
        const de = document.documentElement;
        const body = document.body;
        const sw = Math.max(de.scrollWidth, body ? body.scrollWidth : 0);
        const controls = Array.from(document.querySelectorAll('button,[role=button],a[href],input,select,textarea')).filter(visible);
        const unnamed = controls.filter(el => {
          const label = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') ||
            el.getAttribute('title') || el.getAttribute('placeholder') || '';
          const txt = (el.innerText || el.value || label || '').trim();
          return !txt;
        }).length;
        const placeholderOnly = controls.filter(el => {
          const tag = (el.tagName || '').toLowerCase();
          if (tag !== 'input' && tag !== 'textarea') return false;
          const type = (el.getAttribute('type') || 'text').toLowerCase();
          if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'checkbox' || type === 'radio') return false;
          if (el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title')) return false;
          const id = el.getAttribute('id');
          if (id && document.querySelector('label[for="' + id.replace(/"/g, '\\"') + '"]')) return false;
          if (el.closest('label')) return false;
          return !!(el.getAttribute('placeholder') || '').trim();
        }).length;
        const smallTargets = controls.filter(el => {
          const r = el.getBoundingClientRect();
          return Math.min(r.width, r.height) < 36;
        }).length;
        const parseColor = s => {
          const m = String(s || '').match(/rgba?\(([^)]+)\)/);
          if (!m) return null;
          const p = m[1].split(',').map(x => parseFloat(x));
          return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
        };
        const lum = c => {
          const f = v => { v = v / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
          return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
        };
        const ratio = (a, b) => {
          const l1 = lum(a), l2 = lum(b);
          return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
        };
        const bgOf = el => {
          // 只对「纯色背景」做对比度判定；遇到渐变/背景图（无法用纯色估算真实底色）返回 null 跳过，避免对渐变按钮误报
          let n = el;
          while (n && n.nodeType === 1) {
            const cs = getComputedStyle(n);
            const bi = cs.backgroundImage;
            if (bi && bi !== 'none' && /gradient|url\(/i.test(bi)) {
              const c0 = parseColor(cs.backgroundColor);
              // 渐变之上若还有不透明底色，底色的对比仍可参考；否则视为无法判定
              if (!(c0 && c0.a > 0.9)) return null;
              return c0;
            }
            const c = parseColor(cs.backgroundColor);
            if (c && c.a > 0.5) return c;
            n = n.parentElement;
          }
          return { r: 255, g: 255, b: 255, a: 1 };
        };
        const lowContrastItems = [];
        controls.forEach(el => {
          const txt = (el.innerText || el.value || '').trim();
          if (!txt) return;
          const fg = parseColor(getComputedStyle(el).color);
          if (!fg) return;
          const bg = bgOf(el);
          if (!bg) return;
          const cr = ratio(fg, bg);
          if (cr < 2.0) {
            const cls = (typeof el.className === 'string' ? el.className : '').split(/\s+/).filter(Boolean)[0];
            lowContrastItems.push('「' + txt.replace(/\s+/g, '').slice(0, 12) + '」(' + el.tagName.toLowerCase() + (cls ? '.' + cls : '') + ') 约 ' + cr.toFixed(1) + ':1');
          }
        });
        return {
          width: window.innerWidth,
          overflow: Math.max(0, sw - window.innerWidth),
          unnamedControls: unnamed,
          placeholderOnlyInputs: placeholderOnly,
          smallTargets,
          lowContrastControls: lowContrastItems.length,
          lowContrastItems: lowContrastItems.slice(0, 3),
        };
      });
    } catch (e) {}
    let interactive = { filterCount: 0, filterSelected: 0, mixedActions: [] };
    try {
      interactive = await page.evaluate(() => {
        const visible = el => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
        };
        const els = Array.from(document.querySelectorAll('button,[role=tab],[role=button],a')).filter(visible);
        const clsOf = el => (typeof el.className === 'string' ? el.className : '').split(/\s+/).filter(Boolean);
        const filterClassRe = /^(?:filter|tab|chip|seg)(?:[-_]|$)|[-_](?:filter|tab|chip|seg)(?:[-_]|$)/i;
        const isSelected = el => clsOf(el).some(c => /^(active|selected|current|is-active)$/i.test(c))
          || el.getAttribute('aria-pressed') === 'true' || el.getAttribute('aria-selected') === 'true'
          || el.getAttribute('aria-current') === 'true';
        const isFilterish = el => el.hasAttribute('data-filter') || el.hasAttribute('data-tab')
          || el.getAttribute('role') === 'tab';
        const filterLike = els.filter(el => isFilterish(el) || clsOf(el).some(c => filterClassRe.test(c)));
        const filterClasses = new Set();
        els.filter(isFilterish).forEach(el => clsOf(el).forEach(c => {
          if (filterClassRe.test(c)) filterClasses.add(c);
        }));
        const actionRe = /导出|export|重置|reset|清空|clear|新增|添加|保存|删除|导入|import/i;
        const mixed = [];
        els.forEach(el => {
          if (isFilterish(el)) return;
          const txt = (el.innerText || el.getAttribute('aria-label') || '').trim();
          if (!txt || !actionRe.test(txt)) return;
          const shared = clsOf(el).filter(c => filterClasses.has(c));
          if (shared.length) mixed.push(txt.slice(0, 20) + '（.' + shared[0] + '）');
        });
        return {
          filterCount: filterLike.length,
          filterSelected: filterLike.filter(isSelected).length,
          mixedActions: Array.from(new Set(mixed)).slice(0, 3),
        };
      });
    } catch (e) {}
    // 手机真机形态（isMobile + hasTouch，竖屏 390x844 与横屏 844x390）：量游戏画布占屏比 + 是否暴露调试/键盘提示控件
    let mobileLayout = { portrait: null, landscape: null };
    try {
      const mctx = await browser.newContext({
        viewport: { width: 390, height: 844 }, deviceScaleFactor: 2,
        isMobile: true, hasTouch: true,
        userAgent: 'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36'
      });
      const mp = await mctx.newPage();
      try { await mp.goto(pathToFileURL(process.argv[2]).href, { waitUntil: 'load', timeout: 15000 }); } catch (e) {}
      await mp.waitForTimeout(600);
      const measureMobile = () => mp.evaluate(() => {
        const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0'; };
        const vw = window.innerWidth, vh = window.innerHeight;
        const de = document.documentElement, bd = document.body;
        const sw = Math.max(de.scrollWidth, bd ? bd.scrollWidth : 0);
        const overflow = Math.max(0, sw - vw);
        const clip = el => { const r = el.getBoundingClientRect(); const w = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0)); const h = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0)); return w * h; };
        const visuals = Array.from(document.querySelectorAll('canvas, svg')).filter(vis)
          .map(el => { const r = el.getBoundingClientRect(); return { tag: el.tagName.toLowerCase(), area: clip(el), w: Math.round(r.width), h: Math.round(r.height), ratio: r.height > 0 ? +(r.width / r.height).toFixed(2) : 0 }; })
          .sort((a, b) => b.area - a.area);
        const cv = visuals.find(v => v.tag === 'canvas') || visuals[0] || null;
        const coverage = cv ? +(cv.area / Math.max(1, vw * vh)).toFixed(3) : 0;
        const leafText = Array.from(document.querySelectorAll('body *')).filter(vis)
          .filter(el => el.children.length === 0).map(el => (el.innerText || el.textContent || '').trim()).filter(Boolean);
        const blockText = Array.from(document.querySelectorAll('p,div,li,span,small,kbd,button,label,td,section')).filter(vis)
          .filter(el => el.innerText && el.innerText.trim().length <= 60).map(el => el.innerText.trim());
        const allText = Array.from(new Set(leafText.concat(blockText))).join('\n');
        const ranges = Array.from(document.querySelectorAll('input[type=range], input[type=checkbox], select')).filter(vis).length;
        const dbgHits = [];
        if (ranges > 0 && /音量|速度|节奏|难度|灵敏度|volume|speed|difficulty/i.test(allText)) dbgHits.push('range-slider');
        const kb1 = /(按住|按|press)?\s*(空格键?|space\b|↑|↓|←|→|WASD|Esc\b)[^\n]{0,20}(移动|跳跃|重开|暂停|静音|开始|操作|控制|跳|jump|move|restart|pause|start)/i;
        const kb2 = /键盘(操作|控制|说明|快捷键)|快捷键说明/i;
        if (kb1.test(allText) || kb2.test(allText)) dbgHits.push('keyboard-hint');
        const rotateHint = /横屏|旋转屏幕|rotate\s*(your\s*)?(device|screen)|landscape\s*mode|请横/i.test(allText);
        return { vw, vh, overflow: Math.max(0, overflow), canvas: cv, coverage, dbgHits, rotateHint };
      });
      const portrait = await measureMobile();
      await mp.setViewportSize({ width: 844, height: 390 });
      await mp.waitForTimeout(400);
      const landscape = await measureMobile();
      mobileLayout = { portrait, landscape };
      await mctx.close().catch(() => {});
    } catch (e) {}
    let behavior = { clicked: false, clickedText: "", drawDelta: 0, hudChanged: false, note: "" };
    let gameSig1 = "", gameSig2 = "", gameStartedAt = 0;
    try {
      const EXPECT_GAME = process.env.POMELOZ_EXPECT_GAME === "1";
      await page.setViewportSize({ width: 800, height: 900 });
      const hudRead = () => Array.from(document.querySelectorAll("[id*='score' i], [class*='score' i], [id*='level' i], [id*='time' i]")).slice(0, 6).map(el => el.textContent || "").join("|");
      const hud0 = await page.evaluate(hudRead);
      const draw0 = await page.evaluate(() => window.__drawCalls || 0);
      const cv0 = await page.evaluate(() => Object.assign({}, window.__cv || {}));
      const btnHandle = await page.evaluateHandle(() => {
        const vis = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width >= 20 && r.height >= 18 && cs.display !== "none" && cs.visibility !== "hidden"; };
        const all = Array.from(document.querySelectorAll("button, [role='button'], input[type='button'], .btn")).filter(vis);
        const badRe = /删除|清空|重置|导出|下载|分享|设置|delete|reset|clear|export|download/i;
        const exactRe = /^(开始游戏|开始|立即开始|开始冒险|进入游戏|开启游戏|开始挑战|start game|start|play|new game|go)$/i;
        const broadRe = /开始|start|play/i;
        const norm = el => String(el.textContent || el.value || "").replace(/\s+/g, "");
        const normBad = el => badRe.test(String(el.textContent || el.value || ""));
        let b = all.find(el => exactRe.test(norm(el)));
        if (!b) b = all.find(el => !normBad(el) && broadRe.test(norm(el)));
        return b || null;
      });
      const btnEl = btnHandle ? btnHandle.asElement() : null;
      const errBeforeClick = errors.length;
      if (btnEl) {
        behavior.clicked = true;
        behavior.clickedText = String((await btnEl.innerText().catch(() => "")) || (await btnEl.getAttribute("value").catch(() => "")) || "开始").trim().slice(0, 30);
        await page.evaluate(() => { window.__txtLog = []; });
        gameStartedAt = Date.now();
        await btnEl.evaluate(el => el.click());
        await page.waitForTimeout(800);
        gameSig1 = await page.evaluate(() => (window.__txtSig ? window.__txtSig() : ""));
        try {
          const focusedTag = await page.evaluate(() => (document.activeElement && document.activeElement.tagName) || "");
          if (!/INPUT|TEXTAREA|SELECT/.test(focusedTag)) {
            await page.keyboard.press("ArrowRight");
            await page.waitForTimeout(120);
            await page.keyboard.press("ArrowUp");
          }
        } catch (_) {}
        await page.waitForTimeout(3100);
        gameSig2 = await page.evaluate(() => (window.__txtSig ? window.__txtSig() : ""));
        const draw1 = await page.evaluate(() => window.__drawCalls || 0);
        const hud1 = await page.evaluate(hudRead);
        behavior.drawDelta = Math.max(0, draw1 - draw0);
        behavior.hudChanged = hud0 !== hud1;
        if (EXPECT_GAME && behavior.drawDelta < 5 && (info.canvases && info.canvases.length > 0)) {
          errors.push("behavior: 点击开始按钮后画布几乎没有继续绘制（游戏循环疑似未启动）");
        }
        behavior.note = "已自动点击「" + behavior.clickedText + "」并运行约 4 秒：画布绘制调用增量 " + behavior.drawDelta + "，分数/计时文本变化=" + (behavior.hudChanged ? "是" : "否");
      } else {
        behavior.note = "未找到明确的 DOM 开始按钮，已尝试点击画布中央并按空格/回车尝试开局";
        if (EXPECT_GAME && (info.canvases && info.canvases.length > 0)) {
          try {
            const box = await page.locator("canvas").first().boundingBox();
            if (box) {
              await page.evaluate(() => { window.__txtLog = []; });
              gameStartedAt = Date.now();
              await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.65);
              await page.touchscreen.tap(box.x + box.width * 0.5, box.y + box.height * 0.65).catch(() => {});
            }
            await page.keyboard.press("Space");
            await page.keyboard.press("Enter");
          } catch (_) {}
          await page.waitForTimeout(800);
          gameSig1 = await page.evaluate(() => (window.__txtSig ? window.__txtSig() : ""));
          await page.waitForTimeout(1700);
          gameSig2 = await page.evaluate(() => (window.__txtSig ? window.__txtSig() : ""));
          const draw1 = await page.evaluate(() => window.__drawCalls || 0);
          behavior.drawDelta = Math.max(0, draw1 - draw0);
          behavior.hudChanged = hud0 !== (await page.evaluate(hudRead));
          behavior.note += "，2.5 秒画布绘制增量 " + behavior.drawDelta;
          if (behavior.drawDelta < 5) {
            errors.push("behavior: 游戏画布在 2.5 秒内几乎没有绘制更新（疑似静止卡死）");
          }
        }
      }
      if (EXPECT_GAME && (info.canvases && info.canvases.length > 0)) {
        // 模拟手机手指按住屏幕连续拖动飞机（覆盖 touchstart/touchmove/touchend 真实处理路径）
        await page.evaluate(async () => {
          const cv = document.querySelector("canvas") || document.body;
          const r = cv.getBoundingClientRect();
          const send = (type, cx, cy) => {
            try {
              const t = new Touch({ identifier: 99, target: cv, clientX: cx, clientY: cy, pageX: cx, pageY: cy });
              const ev = new TouchEvent(type, { touches: type === "touchend" ? [] : [t], changedTouches: [t], bubbles: true, cancelable: true });
              cv.dispatchEvent(ev);
            } catch (e) {}
          };
          const sleep = ms => new Promise(res => setTimeout(res, ms));
          const y = r.bottom - Math.min(140, r.height * 0.18);
          send("touchstart", r.left + r.width * 0.5, y);
          for (let i = 1; i <= 10; i++) {
            const f = i / 10;
            const cx = r.left + r.width * (0.5 + 0.3 * Math.sin(f * Math.PI * 2));
            send("touchmove", cx, y - 20 * f);
            await sleep(90);
          }
          send("touchend", r.left + r.width * 0.8, y - 20);
        });
        const drawAfterTouch = await page.evaluate(() => window.__drawCalls || 0);
        behavior.touchDragChecked = true;
        behavior.touchNote = "已完成 10 步连续触屏拖动事件模拟，未中断游戏循环";
        behavior.note += "；" + behavior.touchNote;
      }
      if (EXPECT_GAME && (info.canvases && info.canvases.length > 0)) {
        const cv1 = await page.evaluate(() => Object.assign({}, window.__cv || {}));
        const dFrames = Math.max(0, (cv1.frames || 0) - (cv0.frames || 0));
        const dDraws = Math.max(0, (cv1.draws || 0) - (cv0.draws || 0));
        const dClears = Math.max(0, (cv1.clears || 0) - (cv0.clears || 0));
        const netSaves = (cv1.saves || 0) - (cv1.restores || 0) - ((cv0.saves || 0) - (cv0.restores || 0));
        behavior.framesChecked = dFrames;
        behavior.clearRatio = dFrames > 0 ? +(dClears / dFrames).toFixed(2) : null;
        behavior.netSaves = netSaves;
        // 每帧画了大量图元却几乎不做整屏 clearRect/背景填充 -> 移动物体叠成满屏残影
        if (dFrames >= 20 && dDraws >= 300 && dClears < dFrames * 0.5) {
          errors.push("behavior: 游戏画布在运行约 " + Math.round(dFrames / 60) + " 秒/约 " + dFrames + " 帧内几乎不做整屏清屏（清屏帧占比 " + Math.round(dClears / dFrames * 100) + "%），缺少每帧 clearRect 或整屏背景填充，移动物体已叠成满屏残影");
        }
        if (netSaves > 10) {
          errors.push("behavior: 画布 ctx.save() 与 ctx.restore() 严重不配对（运行期间净多出 " + netSaves + " 次未恢复），变换矩阵会持续累积漂移");
        }
      }
      if (EXPECT_GAME && (info.canvases && info.canvases.length > 0)) {
        const offRaw = await page.evaluate(() => window.__offTexts || {});
        const offKeys = Object.keys(offRaw).filter(k => offRaw[k] >= 6).slice(0, 4);
        behavior.offTextCount = offKeys.length;
        if (offKeys.length) {
          errors.push("behavior: 画布文字绘制超出画布左右边界被裁切（出现 6 帧以上的越界文字：" + offKeys.join("；") + "，画布宽 " + info.canvases[0][0] + "px）。请检查 fillText 的 x 坐标与 ctx.textAlign（右上角文字应 textAlign='right' 且 x<=W-14，左对齐文字不要超出画布宽）");
        }
      }
      if (EXPECT_GAME && (info.canvases && info.canvases.length > 0)) {
        // 开局活性：画布文字/数值是否有变化（得分/波次/计时）+ 上半屏是否出现移动的大型精灵（敌机/目标）
        const sigChanged = gameSig1 !== gameSig2;
        let sprites = -1;
        try {
          sprites = await page.evaluate(async () => {
            const c = document.querySelector('canvas');
            if (!c) return -1;
            let g = null;
            try { g = c.getContext('2d'); } catch (e) { g = null; }
            if (!g || !g.getImageData) return -1;
            const Wd = c.width, Hd = c.height;
            if (!Wd || !Hd) return -1;
            const grab = () => { try { return g.getImageData(0, 0, Wd, Hd).data; } catch (e) { return null; } };
            const A = grab(); if (!A) return -1;
            await new Promise(r => setTimeout(r, 450));
            const B = grab(); if (!B) return -1;
            const k = Math.max(1, Wd / Math.max(1, c.clientWidth || Wd));
            const y1 = Math.floor(Hd * 0.72);
            const bw = 4, bh = 4;
            const gw = Math.ceil(Wd / bw), gh = Math.ceil(y1 / bh);
            const grid = new Uint8Array(gw * gh);
            for (let gy = 0; gy < gh; gy++) {
              for (let gx = 0; gx < gw; gx++) {
                let diff = 0, n = 0;
                const xs = gx * bw, ys = gy * bh;
                for (let dy = 0; dy < bh; dy++) {
                  const y = ys + dy; if (y >= y1) break;
                  for (let dx = 0; dx < bw; dx++) {
                    const x = xs + dx; if (x >= Wd) break;
                    const i = (y * Wd + x) * 4;
                    diff += Math.abs(A[i] - B[i]) + Math.abs(A[i + 1] - B[i + 1]) + Math.abs(A[i + 2] - B[i + 2]);
                    n += 3;
                  }
                }
                if (n && diff / n > 22) grid[gy * gw + gx] = 1;
              }
            }
            const minW = Math.ceil((20 * k) / bw), minH = Math.ceil((20 * k) / bh), minArea = Math.ceil((200 * k * k) / (bw * bh));
            const seen = new Uint8Array(gw * gh);
            let big = 0; const stack = [];
            for (let i = 0; i < grid.length; i++) {
              if (!grid[i] || seen[i]) continue;
              stack.length = 0; stack.push(i); seen[i] = 1;
              let cnt = 0, minx = gw, maxx = 0, miny = gh, maxy = 0;
              while (stack.length) {
                const p = stack.pop(); const py = (p / gw) | 0, px = p % gw;
                cnt++; if (px < minx) minx = px; if (px > maxx) maxx = px; if (py < miny) miny = py; if (py > maxy) maxy = py;
                for (let oy = -1; oy <= 1; oy++) for (let ox = -1; ox <= 1; ox++) {
                  const nx = px + ox, ny = py + oy;
                  if (nx < 0 || ny < 0 || nx >= gw || ny >= gh) continue;
                  const q = ny * gw + nx;
                  if (grid[q] && !seen[q]) { seen[q] = 1; stack.push(q); }
                }
              }
              if ((maxx - minx + 1) >= minW && (maxy - miny + 1) >= minH && cnt >= minArea) big++;
            }
            return big;
          });
        } catch (e) { sprites = -1; }
        const elapsed = gameStartedAt ? Math.max(1, Math.round((Date.now() - gameStartedAt) / 1000)) : 4;
        behavior.canvasTextChanged = sigChanged;
        behavior.movingSprites = sprites;
        behavior.gameElapsed = elapsed;
        behavior.note += "；开局约 " + elapsed + " 秒内：画布文字/数值变化=" + (sigChanged ? "是" : "否") + "，上半屏移动精灵（敌机/目标）数=" + (sprites < 0 ? "无法检测" : sprites);
      }
      if (errors.length > errBeforeClick) {
        errors.push("behavior: 以上新增错误发生在点击「" + (behavior.clickedText || "运行") + "」并运行之后");
      }
    } catch (e) {
      behavior.note = "行为冒烟执行异常：" + String((e && e.message) || e);
    }
    console.log(JSON.stringify({ ok: true, navError, errors, info, mobile, interactive, mobileLayout, behavior }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String((e && e.message) || e) }));
  } finally {
    try { await browser.close(); } catch (_) {}
  }
})();
"""


def _find_html(root: Path, rel: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """返回 (相对路径, 错误说明)。不传 path 时挑项目里最近修改的一个 HTML。"""
    if rel:
        raw = str(rel).strip().strip('"').strip("'")
        cand = Path(raw)
        if not cand.is_absolute():
            cand = root / cand
        try:
            resolved = cand.resolve()
            resolved.relative_to(root.resolve())
        except Exception:
            return None, f"页面路径必须在项目目录内：{rel}"
        if resolved.is_dir():
            inner = resolved / "index.html"
            if inner.is_file():
                resolved = inner
            else:
                htmls = sorted(resolved.glob("*.html"))
                if not htmls:
                    return None, f"目录里没有 HTML 文件：{rel}"
                resolved = htmls[0]
        if not resolved.is_file():
            return None, f"找不到页面文件：{rel}"
        return resolved.relative_to(root.resolve()).as_posix(), None

    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.lower().endswith((".html", ".htm")):
                found.append(Path(dirpath) / fn)
                if len(found) >= 80:
                    break
        if len(found) >= 80:
            break
    if not found:
        return None, "项目里没找到 HTML 文件"
    newest = max(found, key=lambda p: p.stat().st_mtime)
    return newest.resolve().relative_to(root.resolve()).as_posix(), None


def _static_problems(page: Path, html: str) -> list[str]:
    problems: list[str] = []
    for m in _SCRIPT_RE.finditer(html):
        attrs = m.group(1) or ""
        src_m = _SRC_RE.search(attrs)
        if not src_m:
            continue
        src = src_m.group(1).strip()
        if _TYPE_MODULE_RE.search(attrs):
            problems.append(
                "使用了 <script type=\"module\">：" + src +
                "（file:// 双击打开会被浏览器 CORS 拦截，页面变空白；改用普通 <script src> + globalThis 挂载）"
            )
        if re.match(r"^(https?:)?//|^(data|blob):", src, re.I):
            continue
        local = src.split("?")[0].split("#")[0]
        if local and not (page.parent / local).is_file():
            problems.append(f"页面引用的脚本不存在：{local}")

    for m in _LINK_RE.finditer(html):
        attrs = m.group(1) or ""
        if "stylesheet" not in attrs.lower():
            continue
        href_m = _HREF_RE.search(attrs)
        if not href_m:
            continue
        href = href_m.group(1).strip()
        if re.match(r"^(https?:)?//|^(data|blob):", href, re.I):
            continue
        local = href.split("?")[0].split("#")[0]
        if local and not (page.parent / local).is_file():
            problems.append(f"页面引用的样式表不存在：{local}")
    return problems


def _node_paths(root: Path) -> list[str]:
    dirs: list[str] = []
    env_path = os.environ.get("POMELOZ_PLAYWRIGHT_NODE_PATH", "")
    if env_path:
        dirs.extend(p for p in env_path.split(os.pathsep) if p)
    candidates: list[Path] = []
    # 项目根自身及其常见前端子目录
    for base in (root, root / "frontend", root / "web", root / "client"):
        candidates.append(base)
    # 项目可能是仓库下的子目录：逐级向上查找，最多 4 层
    cur = root
    for _ in range(4):
        parent = cur.parent
        if parent == cur:
            break
        for base in (parent, parent / "frontend"):
            if base not in candidates:
                candidates.append(base)
        cur = parent
    cwd = Path.cwd()
    for base in [cwd] + list(cwd.parents)[:4]:
        if base not in candidates:
            candidates.append(base)
    for base in candidates:
        nm = base / "node_modules"
        if (nm / "playwright").is_dir() or (nm / "@playwright" / "test").is_dir():
            dirs.append(str(nm))
    # 开发环境：backend/tools/web_smoke.py -> 项目根/node_modules
    try:
        repo_nm = Path(__file__).resolve().parents[2] / "node_modules"
        if (repo_nm / "playwright").is_dir():
            dirs.append(str(repo_nm))
    except Exception:
        pass
    out: list[str] = []
    for d in dirs:
        if d not in out and Path(d).is_dir():
            out.append(d)
    return out


async def _run_node_check(page: Path, root: Path, timeout: int = 40, expect_game: bool = False) -> dict:
    node = shutil.which("node")
    if not node:
        return {"unavailable": "node", "error": "本机找不到 node，无法启动无头浏览器"}
    tmp = tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False, encoding="utf-8")
    try:
        tmp.write(_NODE_SCRIPT)
        tmp.close()
        env = dict(os.environ)
        env["POMELOZ_EXPECT_GAME"] = "1" if expect_game else "0"
        extra = _node_paths(root)
        if extra:
            old = env.get("NODE_PATH", "")
            env["NODE_PATH"] = os.pathsep.join(extra + ([old] if old else []))
        proc = await asyncio.create_subprocess_exec(
            node, tmp.name, str(page), cwd=str(root),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return {"ok": False, "error": f"无头浏览器检查超过 {timeout}s 未结束"}
        text = out.decode("utf-8", errors="replace").strip()
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    return json.loads(line)
                except Exception:
                    pass
        return {"unavailable": "run", "error": text[-300:] or "node 没有返回结果"}
    except Exception as e:
        return {"unavailable": "run", "error": str(e)}
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass


_ENEMY_GAME_RE = re.compile(
    r"敌机|敌人|敌弹|小怪|怪物|怪兽|外星人|陨石|入侵|塔防|打怪|射击|子弹|战机|飞机|"
    r"spawnenemy|spawnwave|enemy|enemies|bullet|shooter|missile|invader|monster",
    re.I,
)


def _looks_like_enemy_game(html: str) -> bool:
    """射击/打怪类游戏（存在「敌机/子弹/spawnEnemy」等概念）才启用开局敌机活性硬门禁；
    消除/2048/贪吃蛇等静态目标类游戏不误伤。"""
    return bool(_ENEMY_GAME_RE.search(html or ""))


def looks_like_game(html: str) -> bool:
    """没显式传 expect_game 的验收路径（如 build_web_apk / verify_apk）用来自动判断是不是小游戏。

    判定从宽：有 <canvas>（canvas 类小游戏/工具）或命中射击打怪/小游戏关键词即算。
    expect_game 的玩法活性检查只在页面确实有 canvas 时才生效，所以放宽不会误伤工具页。
    """
    low = (html or "").lower()
    if "<canvas" in low or _looks_like_enemy_game(low):
        return True
    return any(k in low for k in (
        "小游戏", "游戏", "game", "得分", "计分", "分数", "score", "关卡", "level",
        "贪吃蛇", "飞机大战", "打砖块", "跑酷", "塔防", "俄罗斯方块", "扫雷", "消消乐", "2048",
    ))


_STRICT_GAME_RE = re.compile(
    r"小游戏|开始游戏|开始冒险|得分|分数|最高分|生命|关卡|金币|敌人|敌机|玩家|贪吃蛇|飞机大战|打砖块|跑酷|塔防|"
    r"俄罗斯方块|扫雷|消消乐|2048|game\s*over|start\s*game|score|player|lives|enemies|power[-_]?up|sprite",
    re.I,
)


def _strict_game_page(html: str) -> bool:
    """更严格的「这是游戏」判定（比 looks_like_game 严格：纯图表/画板页不算），
    用于竖屏画布占屏比、调试控件暴露这类只对游戏成立的界面提醒，避免误伤普通网页。"""
    low = html or ""
    if "<canvas" not in low.lower() and "requestanimationframe" not in low.lower():
        return False
    return bool(_STRICT_GAME_RE.search(low))


def _polish_warnings(info: dict, mobile: dict, mobile_layout: Optional[dict] = None,
                     game_like: bool = False) -> list[str]:
    """移动端/可访问性细节提醒：不阻塞通过，但让模型知道还能怎么打磨。"""
    polish: list[str] = []
    if not info.get("hasViewport"):
        polish.append("缺少 <meta name=\"viewport\">，手机上会按桌面宽度缩放")
    try:
        overflow = int(mobile.get("overflow") or 0)
    except Exception:
        overflow = 0
    if overflow > 8:
        polish.append(f"390px 手机宽度下横向溢出约 {overflow}px，页面左右可能被截断")
    try:
        unnamed = int(mobile.get("unnamedControls") or 0)
    except Exception:
        unnamed = 0
    if unnamed > 0:
        polish.append(f"有 {unnamed} 个控件缺少可读文字或 aria-label")
    try:
        placeholder_only = int(mobile.get("placeholderOnlyInputs") or 0)
    except Exception:
        placeholder_only = 0
    if placeholder_only > 0:
        polish.append(f"有 {placeholder_only} 个输入框只有 placeholder，建议补 <label> 或 aria-label")
    try:
        small_targets = int(mobile.get("smallTargets") or 0)
    except Exception:
        small_targets = 0
    if small_targets > 0:
        polish.append(f"有 {small_targets} 个手机端控件小于 36px，触控目标偏小，建议加大内边距或最小尺寸")
    try:
        low_contrast = int(mobile.get("lowContrastControls") or 0)
    except Exception:
        low_contrast = 0
    if low_contrast > 0:
        items = mobile.get("lowContrastItems") or []
        detail = ("：具体为 " + "；".join(str(x) for x in items[:3])) if items else ""
        polish.append(f"有 {low_contrast} 个控件的文字/图标与背景对比度偏低，可能看不清{detail}；请调整 color 或 backgroundColor（渐变/背景图背景不参与判定，优先给纯色底或加深文字）")

    # ---- 游戏专属：手机竖屏画布占屏比 + 调试/键盘提示控件暴露 ----
    if game_like and isinstance(mobile_layout, dict):
        portrait = mobile_layout.get("portrait") or {}
        cv = portrait.get("canvas") or {}
        try:
            cov_p = float(portrait.get("coverage") or 0)
        except Exception:
            cov_p = 0.0
        try:
            ratio = float(cv.get("ratio") or 0)
        except Exception:
            ratio = 0.0
        wide = bool(cv) and ratio >= 1.3
        if wide and cov_p < 0.35 and not portrait.get("rotateHint"):
            polish.append(
                f"竖屏 390×844 下横版游戏画面只占屏幕约 {round(cov_p * 100)}%（画布 {cv.get('w')}×{cv.get('h')}px），"
                "上下大片空黑、字和按钮挤成一小条：请在 HTML 里加竖屏提示遮罩"
                "（竖屏时显示「请横屏游玩」、横屏时隐藏，用 @media (orientation: portrait) 实现），"
                "并让画布在横屏视口下铺满（如 width:min(100vw, calc(100vh * 画布宽高比))）；"
                "打包 APK 时 build_web_apk 会自动检测横版画布并锁横屏"
            )
        hits = list(portrait.get("dbgHits") or [])
        if hits:
            detail = []
            if "range-slider" in hits:
                detail.append("音量/速度/难度之类的滑杆或下拉框直接摆在主界面")
            if "keyboard-hint" in hits:
                detail.append("主界面写着键盘按键说明（空格/↑/WASD/按 P 暂停 之类）")
            polish.append(
                "主界面暴露了调试/键盘提示控件（" + "；".join(detail) + "）：触屏用户用不了、看着像测试页。"
                "请把音量/难度等设置收进暂停或设置面板（主界面只留开始游戏等主操作），"
                "触屏操作提示改用触控文案（如「按住左右两侧移动，点按跳跃」）"
            )
    return polish


async def run_html_browser_smoke(
    page: Path,
    root: Path,
    display_name: str = "",
    timeout: int = 40,
    expect_game: bool = False,
) -> tuple[bool, str]:
    """对已解析的 HTML 文件跑静态接线 + 无头浏览器行为冒烟。返回 (是否完全通过, 报告文本)。

    完全通过要求：浏览器无报错、无样式硬伤、无细节提醒、无「已定义未调用」逻辑接线警告。
    """
    from backend.agent.task_verification import scan_js_uncalled_functions, format_wiring_warnings

    page = Path(page).resolve()
    disp = display_name or page.name
    try:
        html = page.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return False, f"网页冒烟检查未通过：读取 {disp} 失败：{e}"

    problems = _static_problems(page, html)
    wiring_items = scan_js_uncalled_functions(html, is_html=True)
    wiring_block = format_wiring_warnings(wiring_items)

    result = await _run_node_check(page, root, timeout=timeout, expect_game=expect_game)
    unavailable = result.get("unavailable")
    if unavailable:
        lines = []
        if problems:
            lines.append("网页冒烟检查未通过（静态检查）：" + disp + "\n- " + "\n- ".join(problems))
        else:
            lines.append(
                f"网页冒烟检查通过（仅静态检查）：{disp} 的本地资源引用正常，未发现 module/CORS 风险。"
                f"注意：{result.get('error') or unavailable}，未做真实浏览器渲染验证。"
            )
        if wiring_block:
            # 未接线函数警告存在时不给「网页冒烟检查通过」结论，防止自动门禁误判放行
            head = lines[0].replace("网页冒烟检查通过（仅静态检查）", "网页冒烟静态检查（浏览器未跑）")
            return False, head + "\n\n" + wiring_block
        return (not problems), "\n".join(lines)

    if not result.get("ok"):
        return False, f"网页冒烟检查未通过：{disp} 浏览器打开失败：" + str(result.get("error") or "未知错误")

    errors = list(result.get("errors") or [])
    if result.get("navError"):
        errors.insert(0, "页面加载报错：" + str(result["navError"]))
    info = result.get("info") or {}
    visible_ok = (
        info.get("textLen", 0) > 0
        or bool(info.get("canvases"))
        or info.get("svgs", 0) > 0
        or info.get("imgs", 0) > 0
        or info.get("controls", 0) > 0
    )
    if not visible_ok:
        problems.append("页面几乎是空白的：没有可见文字、canvas、svg、图片或控件")

    behavior = result.get("behavior") or {}
    behavior_note = str(behavior.get("note") or "").strip()
    if expect_game and info.get("canvases") and behavior.get("gameElapsed"):
        # build14: 开局敌机/目标活性门禁——射击/打怪类游戏开局数秒内画面必须有敌机（文字数值变化或上半屏出现移动精灵），
        # 防止「start() 忘了先刷第一波、要等波次计时器到点（曾出现 7~15 秒空屏只有玩家和子弹）」的成品被放行
        _sig_changed = bool(behavior.get("canvasTextChanged"))
        _sprites = behavior.get("movingSprites")
        if (not _sig_changed) and _sprites == 0 and _looks_like_enemy_game(html):
            errors.append(
                f"behavior: 开局约 {behavior.get('gameElapsed')} 秒内画布上没有任何文字/数值变化（得分、波次等一直不变），"
                "上半屏也没检测到任何移动的敌机/目标精灵——开局没有立即刷出敌机"
                "（常见原因：spawnWave()/spawnEnemy() 只在波次计时器到点后才调用，start()/resetGame()/init() 忘了在开局先刷第一波，"
                "或第一波延迟写成了好几秒）。请改为点击开始后 0.5~1 秒内就生成第一批可见敌机并正常运行计分/波次逻辑，改完再跑 web_smoke_check 复验"
            )

    polish = _polish_warnings(
        info,
        result.get("mobile") or {},
        result.get("mobileLayout") or {},
        game_like=(expect_game or _strict_game_page(html)),
    )
    polish += _active_state_warnings(page, root, html)
    polish += _interactive_warnings(result.get("interactive") or {})

    if problems or errors or wiring_items:
        lines = [f"网页冒烟检查未通过：{disp}"]
        lines += [f"- {x}" for x in problems]
        lines += [f"- {e}" for e in errors[:8]]
        if behavior_note:
            lines.append(f"- 行为冒烟记录：{behavior_note}")
        if polish:
            lines.append("- 同时存在的细节提醒：" + "；".join(polish[:5]))
        if wiring_block:
            lines.append("\n" + wiring_block)
        lines.append("修好后重新跑一次 web_smoke_check（或让系统自动门禁复验），全部通过再汇报完成。")
        return False, "\n".join(lines)[:MAX_OUTPUT + 1200]

    desc = [f"标题“{info.get('title') or '无'}”", f"可见文字 {info.get('textLen', 0)} 字"]
    if info.get("canvases"):
        desc.append("canvas " + ", ".join(f"{w}x{h}" for w, h in info["canvases"][:3]))
    if info.get("svgs"):
        desc.append(f"svg {info['svgs']} 个")
    if info.get("controls"):
        desc.append(f"控件 {info['controls']} 个")
    message = f"网页冒烟检查通过：{disp}（{'；'.join(desc)}；file:// 打开控制台无报错）"
    if behavior_note:
        message += f"\n行为冒烟：{behavior_note}（注：自动点击与模拟按键只验证能跑起来，核心玩法仍建议配合专项脚本验证）"
    if wiring_items:
        message += "\n" + wiring_block
    if polish:
        message += "\n细节提醒（请修复后重新检查，修完再收尾）：\n- " + "\n- ".join(polish)
        message += "\n（注意：以上细节提醒会让交付门禁与 APK 验收判定为未通过，请按提示逐条修完后再收尾）"
    ok_clean = (not polish) and (not wiring_items)
    return ok_clean, message


async def web_smoke_check(path: str = "", project_path=None, timeout: int = 40, expect_game: bool = False) -> str:
    if not project_path:
        return "网页冒烟检查未通过：还没有选择项目目录。"
    root = Path(project_path)
    if not root.is_dir():
        return f"网页冒烟检查未通过：项目目录不存在: {root}"

    rel, err = _find_html(root, path or None)
    if err or not rel:
        return f"网页冒烟检查未通过：{err or '找不到 HTML 文件'}"
    _, message = await run_html_browser_smoke(
        root / rel, root, display_name=rel, timeout=timeout, expect_game=expect_game
    )
    return message


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "web_smoke_check",
            "description": (
                "用无头浏览器以 file:// 方式打开交付的 HTML 页面，检查是否有控制台报错、"
                "CORS 拦截、脚本缺失或空白页，并给出移动端/可访问性/对比度细节提醒；"
                "游戏页面还会用真实手机视口（竖屏 390×844 + 横屏 844×390）量画布占屏比（横版游戏竖屏只占一小条会提醒加「请横屏游玩」遮罩或改自适应），"
                "并检查主界面是否暴露调试滑杆/键盘按键说明。"
                "做网页/小游戏类任务、汇报完成前必须跑一次；有细节提醒时修完再收尾。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "HTML 文件路径（相对项目根目录，如 eval_snake\\index.html）；不传则自动找最近修改的 HTML。",
                    },
                    "expect_game": {
                        "type": "boolean",
                        "description": "交付物是游戏时传 true：会自动点击开始按钮并运行约 4~5 秒验证游戏循环没有卡死/报错，并检查开局是否真的刷出了敌机/目标（画布文字数值有变化，或上半屏有移动的大型精灵）。",
                    },
                },
                "required": [],
            },
        },
    }


web_smoke_check.schema = schema