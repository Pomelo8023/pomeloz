"""Web search - Sogou + 360, works in China"""
import asyncio
import httpx
import re
import time
import logging
from typing import Optional
from pathlib import Path

logger = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

_cache: dict = {}
_CACHE_TTL = 300


async def _search_sogou(query: str) -> list:
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
            r = await c.get("https://www.sogou.com/web", params={"query": query},
                headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        titles = re.findall(r'<h3[^>]*>(.*?)</h3>', r.text, re.DOTALL)
        snippets = re.findall(r'class="[^"]*(?:str-text-info|fz-mid|space-txt)[^"]*"[^>]*>(.*?)</div>', r.text, re.DOTALL)
        out = []
        for i in range(min(len(titles), 20)):
            t = re.sub(r'<[^>]+>', '', titles[i]).strip()
            s = re.sub(r'<[^>]+>', '', snippets[i]).strip() if i < len(snippets) else ""
            for ent, ch in [('&amp;','&'),('&lt;','<'),('&gt;','>'),('&nbsp;',' '),('&#39;',"'"),('&quot;','"')]:
                s = s.replace(ent, ch); t = t.replace(ent, ch)
            if t: out.append(f"【{t}】\n{s[:300] if s else '(无摘要)'}")
        return out
    except: return []


async def _search_360(query: str) -> list:
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
            r = await c.get("https://www.so.com/s", params={"q": query},
                headers={"User-Agent": _UA})
        text = re.sub(r'<script[^>]*>.*?</script>', '', r.text, flags=re.DOTALL)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
        blocks = re.findall(r'<li[^>]*class="[^"]*res[^"]*"[^>]*>(.*?)</li>', text, re.DOTALL)
        if not blocks:
            text2 = re.sub(r'<[^>]+>', '\n', text)
            lines = [l.strip() for l in text2.split('\n') if len(l.strip()) > 40]
            return [f"(360) {l[:300]}" for l in lines[:5]]
        out = []
        for b in blocks[:15]:
            clean = re.sub(r'<[^>]+>', ' ', b).strip()
            clean = re.sub(r'\s+', ' ', clean)
            if len(clean) > 30:
                out.append(f"(360) {clean[:300]}")
        return out
    except: return []


async def web_search(query: str, project_path: Optional[Path] = None) -> str:
    """搜狗+360双引擎搜索，带缓存"""
    now = time.time()
    if query in _cache:
        ts, cached = _cache[query]
        if now - ts < _CACHE_TTL:
            return cached

    sogou_results, so_results = await asyncio.gather(_search_sogou(query), _search_360(query))
    all_results = sogou_results + so_results
    if not all_results:
        return f"搜索 '{query}' 未获得结果。建议换个关键词试试。"
    out = "\n\n".join(all_results[:30])
    _cache[query] = (now, out)
    if len(_cache) > 50:
        oldest = min(_cache.keys(), key=lambda k: _cache[k][0])
        del _cache[oldest]
    return out


web_search.schema = lambda: {"type": "function", "function": {
    "name": "web_search",
    "description": "搜索互联网获取实时信息（报错解法、技术文档、最新资讯）。用中文关键词，2-4个词组合。",
    "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词，2-4个中文词组合"}}, "required": ["query"]}}}
