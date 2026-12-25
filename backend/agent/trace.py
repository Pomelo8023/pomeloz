"""任务 trace：把一次任务里每个工具调用记下来，任务结束后能回答
「它到底干了什么、慢在哪、哪一步失败了」。

落盘位置：`<data_dir>/traces/<task_id>.jsonl`，一行一次调用。
任务结束时再写一份聚合进 `<data_dir>/traces/<task_id>.summary.json`，
前端「运行详情」直接读这两份文件。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

from backend.config.settings import settings

TRACE_DIR = Path(settings.data_dir) / "traces"

# 参数里这些字段太长，trace 里只留前 160 字
_LONG_KEYS = ("content", "code", "new_string", "old_string", "diff")


def _brief(args: dict) -> dict:
    out = {}
    for k, v in (args or {}).items():
        if isinstance(v, str) and (k in _LONG_KEYS or len(v) > 160):
            out[k] = v[:160] + f"…(+{len(v) - 160})"
        else:
            out[k] = v
    return out


class TaskTrace:
    def __init__(self, task_id: str, task_title: str = ""):
        self.task_id = task_id
        self.task_title = task_title
        self.started_at = time.time()
        self.entries: list[dict] = []
        self._fh = None
        try:
            TRACE_DIR.mkdir(parents=True, exist_ok=True)
            self.path = TRACE_DIR / f"{task_id}.jsonl"
            self._fh = self.path.open("w", encoding="utf-8")
        except Exception:
            self.path = None

    # --- 记录 ---
    def record_outcome(self, outcome: Any):
        """ToolExecutor 的 tracer 回调。"""
        entry = {
            "ts": round(time.time() - self.started_at, 2),
            "tool": getattr(outcome, "name", "?"),
            "ok": bool(getattr(outcome, "ok", True)),
            "elapsed": getattr(outcome, "elapsed", 0),
            "error": getattr(outcome, "error_kind", "") or "",
            "cached": bool((getattr(outcome, "meta", None) or {}).get("cached")),
            "args": _brief(getattr(outcome, "args", {}) or {}),
            "result_head": (getattr(outcome, "result", "") or "")[:200],
        }
        self.entries.append(entry)
        if self._fh:
            try:
                self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                self._fh.flush()
            except Exception:
                pass

    def mark(self, label: str, detail: str = "", limit: int = 300):
        """记一个非工具节点（比如「开始思考」「产出最终答案」）。"""
        entry = {"ts": round(time.time() - self.started_at, 2), "mark": label, "detail": (detail or "")[:limit]}
        self.mark_entry(label, detail, entry=entry)

    def mark_entry(self, label: str, detail: str = "", entry: Optional[dict] = None):
        """记一个非工具节点，允许完整 detail（如路由 JSON）。"""
        entry = entry or {"ts": round(time.time() - self.started_at, 2), "mark": label, "detail": detail[:300]}
        self.entries.append(entry)
        if self._fh:
            try:
                self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                self._fh.flush()
            except Exception:
                pass

    def record_model(self, round_num: int, provider: str, model: str, elapsed: float,
                     ok: bool = True, error: str = "", usage: Optional[dict] = None,
                     fallback: bool = False, retry: int = 0):
        """记录一次模型调用：哪一轮、用哪个模型、多久、多少 token、是否降级/失败。"""
        u = usage if isinstance(usage, dict) else {}
        entry = {
            "ts": round(time.time() - self.started_at, 2),
            "model_call": {
                "round": round_num,
                "provider": provider or "",
                "model": model or "",
                "ok": bool(ok),
                "elapsed": round(float(elapsed or 0), 2),
                "error": (error or "")[:200],
                "retry": int(retry or 0),
                "fallback": bool(fallback),
                "prompt_tokens": int(u.get("prompt_tokens") or 0),
                "completion_tokens": int(u.get("completion_tokens") or 0),
                "total_tokens": int(u.get("total_tokens") or 0),
            },
        }
        self.entries.append(entry)
        if self._fh:
            try:
                self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                self._fh.flush()
            except Exception:
                pass

    # --- 汇总 ---
    def summary(self) -> dict:
        calls = [e for e in self.entries if "tool" in e]
        failed = [e for e in calls if not e.get("ok")]
        slowest = max(calls, key=lambda e: e.get("elapsed") or 0, default=None)
        per_tool: dict[str, int] = {}
        for c in calls:
            per_tool[c["tool"]] = per_tool.get(c["tool"], 0) + 1
        m_calls = [e.get("model_call") for e in self.entries if e.get("model_call")]
        m_failed = [m for m in m_calls if not m.get("ok")]
        per_model: dict[str, int] = {}
        for m in m_calls:
            key = f"{m.get('provider') or '?'}/{m.get('model') or '?'}"
            per_model[key] = per_model.get(key, 0) + 1
        return {
            "task_id": self.task_id,
            "tool_calls": len(calls),
            "failed": len(failed),
            "cached": sum(1 for c in calls if c.get("cached")),
            "tool_time": round(sum(c.get("elapsed") or 0 for c in calls), 1),
            "wall_time": round(time.time() - self.started_at, 1),
            "per_tool": per_tool,
            "slowest": ({"tool": slowest["tool"], "elapsed": slowest["elapsed"]} if slowest else None),
            "errors": [{"tool": e["tool"], "error": e.get("error")} for e in failed][:10],
            "model_calls": len(m_calls),
            "model_failed": len(m_failed),
            "model_time": round(sum(m.get("elapsed") or 0 for m in m_calls), 1),
            "model_fallbacks": sum(1 for m in m_calls if m.get("fallback")),
            "prompt_tokens": sum(m.get("prompt_tokens") or 0 for m in m_calls),
            "completion_tokens": sum(m.get("completion_tokens") or 0 for m in m_calls),
            "total_tokens": sum(m.get("total_tokens") or 0 for m in m_calls),
            "per_model": per_model,
            "model_errors": [{"round": m.get("round"), "provider": m.get("provider"),
                              "model": m.get("model"), "error": m.get("error")} for m in m_failed][:10],
        }

    def close(self) -> dict:
        summary = self.summary()
        try:
            if self._fh:
                self._fh.close()
                self._fh = None
            if self.path:
                (self.path.parent / f"{self.task_id}.summary.json").write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        except Exception:
            pass
        return summary


def load_trace(task_id: str) -> Optional[dict]:
    """给 API 用：返回 {summary, entries}，没有则 None。"""
    base = TRACE_DIR / task_id
    entries_path = base.with_suffix(".jsonl")
    summary_path = base.with_suffix(".summary.json")
    if not entries_path.exists() and not summary_path.exists():
        return None
    entries = []
    if entries_path.exists():
        try:
            for line in entries_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except Exception:
                        continue
        except Exception:
            pass
    summary = {}
    if summary_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            summary = {}
    if not summary:
        # 任务中途（还没收尾）也能看：现场算一份
        calls = [e for e in entries if "tool" in e]
        m_calls = [e.get("model_call") for e in entries if e.get("model_call")]
        summary = {
            "task_id": task_id,
            "tool_calls": len(calls),
            "failed": sum(1 for c in calls if not c.get("ok")),
            "tool_time": round(sum(c.get("elapsed") or 0 for c in calls), 1),
            "per_tool": {},
            "running": True,
            "model_calls": len(m_calls),
            "model_failed": sum(1 for m in m_calls if not m.get("ok")),
            "model_time": round(sum(m.get("elapsed") or 0 for m in m_calls), 1),
            "model_fallbacks": sum(1 for m in m_calls if m.get("fallback")),
            "prompt_tokens": sum(m.get("prompt_tokens") or 0 for m in m_calls),
            "completion_tokens": sum(m.get("completion_tokens") or 0 for m in m_calls),
            "total_tokens": sum(m.get("total_tokens") or 0 for m in m_calls),
            "per_model": {},
            "model_errors": [],
        }
    return {"summary": summary, "entries": entries[-200:]}
