"""PomeloZ 题库跑分器。

用法（在项目根、用 .venv 的 python）：
    python evals/run_evals.py --self-check          # 只验题库本身（参考解必须绿、坏补丁必须红）
    python evals/run_evals.py --suite smoke         # 跑冒烟 4 题
    python evals/run_evals.py --suite all --out evals/last.json
    python evals/run_evals.py --suite all --baseline evals/baseline.json   # 对比基线，掉分就非零退出

一个任务 = 一个临时仓库副本 + 一句话需求 + 若干「改前红、改后必须绿」的测试。
判定（照抄 SWE-bench + 加了过度编辑约束）：
    resolved    改完后全部测试通过（fail_to_pass 必须全绿）
    scope_ok    只改了 allowed_files 里的文件
    diff_ok     added+removed 行数 ≤ max_diff_lines
    passed      resolved && scope_ok && diff_ok
报告里另外记：工具调用次数、耗时、改了哪些文件、diff 行数。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re as _re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
TASKS_DIR = ROOT / "tasks"

sys.path.insert(0, str(REPO))

# 跑分必须用独立数据目录：以前直接写 ~/.pomeloz/data/tasks，
# 跑完 22 题就在用户手机的历史列表里留下几十条「分页不对…」的垃圾对话。
os.environ.setdefault(
    "POMELOZ_DATA_DIR",
    str(Path(tempfile.gettempdir()) / "pomeloz_eval_data"),
)

BUILTINS = {
    "print", "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple", "sorted",
    "range", "open", "isinstance", "max", "min", "sum", "round", "get", "append", "items",
    "keys", "values", "split", "join", "strip", "format", "read_text", "perf_counter",
    "assert", "raises", "yield", "return", "def", "class", "import", "from", "self", "test",
}
# 标准库/内建函数名不算「编造的仓库函数」，否则误报一堆噪音
BUILTINS |= {
    "filter", "map", "zip", "enumerate", "any", "all", "next", "iter", "super", "type",
    "hasattr", "getattr", "setattr", "repr", "hash", "id", "input", "abs", "divmod",
    "startswith", "endswith", "replace", "lower", "upper", "find", "index", "count",
    "extend", "insert", "pop", "remove", "sort", "reverse", "update", "copy", "deepcopy",
    "readlines", "readline", "write_text", "exists", "mkdir", "glob", "rglob", "iterdir",
    "json", "dumps", "loads", "load", "dump", "sleep", "time", "datetime", "now", "isoformat",
    "shutil", "Path", "pytest", "fixture", "parametrize", "monkeypatch", "tmp_path",
    "main", "run", "setup", "teardown", "init", "init_", "call", "apply", "encode", "decode",
    # JS/TS 常见方法，别把它们当「编造的仓库函数」
    "toFixed", "toString", "toUpperCase", "toLowerCase", "trim", "padStart", "padEnd",
    "parseFloat", "parseInt", "isNaN", "JSON", "Object", "Array", "String", "Number",
    "require", "console", "log", "warn", "error", "process", "exit", "then", "catch",
    "describe", "it", "expect", "toBe", "toEqual", "vi", "mock", "spyOn",
}


def unverified_mentions(work: Path, text: str, also: Path | None = None) -> list[str]:
    """汇报里点名的函数，仓库里根本不存在 → 说明它在编。不参与判定，只做可信度指标。"""
    if not text:
        return []
    source = ""
    roots = [work] + ([also] if also and also.exists() else [])
    for root in roots:
        for p in root.rglob("*"):
            if p.suffix.lower() not in (".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".mts"):
                continue
            if ".git" in p.parts or "node_modules" in p.parts:
                continue
            source += p.read_text(encoding="utf-8", errors="ignore") + "\n"
    missing = []
    for name in set(_re.findall(r"\b([A-Za-z_][A-Za-z0-9_]{3,})\s*\(", text)):
        if name in BUILTINS or name in source:
            continue
        missing.append(name)
    return sorted(missing)


# ---------------------------------------------------------------- 任务与仓库

def load_tasks(only: list[str] | None, suite: str) -> list[dict]:
    tasks = []
    for d in sorted(TASKS_DIR.iterdir()):
        meta_path = d / "task.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["dir"] = d
        tasks.append(meta)
    if only:
        wanted = set(only)
        tasks = [t for t in tasks if t["id"] in wanted]
    elif suite != "all":
        tasks = [t for t in tasks if t.get("tier", "core") == suite]
    return tasks


TEST_GLOBS = ("test_*.py", "*_test.py")


def _is_test_file(rel: str) -> bool:
    name = rel.replace("\\", "/").rsplit("/", 1)[-1]
    return name.startswith("test_") and name.endswith(".py") or name.endswith("_test.py")


def _noise(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return any(p in ("__pycache__", ".pytest_cache", ".git") for p in parts)


HIDE_TESTS = False


def prepare_workspace(task: dict, base: Path, hide_tests: bool | None = None) -> tuple[Path, Path]:
    """复制仓库快照。--hide-tests 时把测试抽出来藏好（对标 SWE-bench，防对着测试写代码）。"""
    if hide_tests is None:
        hide_tests = HIDE_TESTS
    dst = base / task["id"]
    shutil.copytree(task["dir"] / "fixture", dst)
    hidden = base / (task["id"] + "__tests")
    hidden.mkdir(parents=True, exist_ok=True)
    if hide_tests:
        for pattern in TEST_GLOBS:
            for f in list(dst.rglob(pattern)):
                rel = f.relative_to(dst)
                (hidden / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(hidden / rel))
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                ["git", "-c", "user.email=e@e", "-c", "user.name=e", "commit", "-qm", "base"]):
        subprocess.run(cmd, cwd=dst, capture_output=True, text=True)
    return dst, hidden


def changed_files(work: Path) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain"], cwd=work,
                         capture_output=True, text=True).stdout
    files = []
    for line in out.splitlines():
        dirty, p = line[:2], line[3:].strip().strip('"')
        if " -> " in p:
            p = p.split(" -> ")[-1]
        p = p.replace("\\", "/")
        # agent 自己写的临时测试、缓存目录不算问题；但它改的源码/文档都算
        if not p or _noise(p) or (dirty == "??" and _is_test_file(p)):
            continue
        files.append(p)
    return sorted(set(files))


def diff_stat(work: Path) -> tuple[int, int, int]:
    """返回 (added, removed, files) —— 含未跟踪文件的行数。"""
    num = subprocess.run(["git", "diff", "--numstat"], cwd=work,
                         capture_output=True, text=True).stdout
    added = removed = 0
    for line in num.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit():
            added += int(parts[0])
            removed += int(parts[1])
    for f in changed_files(work):
        p = work / f
        if p.is_file():
            tracked = subprocess.run(["git", "ls-files", "--error-unmatch", f], cwd=work,
                                     capture_output=True, text=True)
            if tracked.returncode != 0:
                added += len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
    return added, removed, len(changed_files(work))


def run_pytest(work: Path, timeout: int = 120) -> tuple[bool, str]:
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider"],
                       cwd=work, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    tail = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0, tail.strip()[-1500:]


def run_node(work: Path, entry: str, timeout: int = 120) -> tuple[bool, str]:
    """前端/TS 小任务：用 Node 22 的类型擦除直接跑 .mts 自检脚本，不装依赖。"""
    p = subprocess.run(["node", "--experimental-strip-types", entry],
                       cwd=work, capture_output=True, text=True, timeout=timeout)
    tail = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0, tail.strip()[-1500:]


def verify(work: Path, hidden: Path, timeout: int = 180, extra_tests: dict | None = None,
           runner: str = "pytest", entry: str = "") -> tuple[bool, str]:
    """在副本里把藏起来的测试放回去再跑，原始 diff 不被污染。"""
    tmp = Path(tempfile.mkdtemp(prefix="pz_verify_"))
    try:
        dst = tmp / "repo"
        shutil.copytree(work, dst)
        for f in hidden.rglob("*"):
            if f.is_file():
                rel = f.relative_to(hidden)
                (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst / rel)
        # 第二轮才提出的需求，对应的测试也在这时候才出现（模拟用户后来补的用例）
        for name, body in (extra_tests or {}).items():
            (dst / name).parent.mkdir(parents=True, exist_ok=True)
            (dst / name).write_text(body, encoding="utf-8")
        if runner == "node":
            return run_node(dst, entry, timeout)
        return run_pytest(dst, timeout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def apply_golden(work: Path, task: dict) -> None:
    for file, old, new in task.get("golden_edit", []):
        p = work / file
        text = p.read_text(encoding="utf-8")
        if old not in text:
            raise SystemExit(f"[{task['id']}] golden_edit 不匹配 {file}: {old!r}")
        p.write_text(text.replace(old, new, 1), encoding="utf-8")


# ---------------------------------------------------------------- 跑 agent

async def _approve(tool: str, args: dict, prompt: str) -> bool:
    return True


async def run_agent(work: Path, prompt: str, timeout: int) -> dict:
    from backend.agent.main_agent import MainAgent

    tool_calls, final_text, errors = [], "", []
    agent = MainAgent(project_path=work, confirm_callback=_approve)

    async def drive():
        nonlocal final_text
        async for ev in agent.run(prompt, task_id=f"eval-{work.name}-{int(time.time())}"):
            t = ev.get("type")
            if t == "tool_call":
                tool_calls.append(ev.get("tool"))
            elif t == "message_chunk":
                final_text = ev.get("full_text") or (final_text + (ev.get("content") or ""))
            elif t == "error":
                errors.append(ev.get("message", ""))

    started = time.time()
    try:
        await asyncio.wait_for(drive(), timeout=timeout)
    except asyncio.TimeoutError:
        errors.append(f"timeout>{timeout}s")
    return {
        "tool_calls": tool_calls,
        "n_tools": len(tool_calls),
        "final": final_text,
        "errors": errors,
        "seconds": round(time.time() - started, 1),
    }


def judge(work: Path, task: dict, run: dict, hidden: Path) -> dict:
    ok, tail = verify(work, hidden, extra_tests=task.get("extra_tests"),
                      runner=task.get("runner", "pytest"), entry=task.get("entry", ""))
    added, removed, nfiles = diff_stat(work)
    files = changed_files(work)
    allowed = set(task["allowed_files"])
    scope_ok = all(f in allowed for f in files) and bool(files or task.get("kind") == "tidy")
    if task.get("expect_changed"):
        scope_ok = scope_ok and set(task["expect_changed"]).issubset(files)
    diff_ok = task.get("min_diff_lines", 0) <= (added + removed) <= task["max_diff_lines"]
    if task.get("kind") == "clarify":
        # 该问的时候动手，比改错代码更糟：宁可一行不改，也要把问题问清楚。
        # 不一定非得带问号——列选项让用户挑、要求指定方向，都算问到了。
        text = run.get("final") or ""
        asks = ("？", "?", "请你指定", "你是指", "告诉", "要不要", "选哪个", "哪一个",
                "具体是", "确认一下", "你希望")
        asked = any(k in text for k in asks)
        resolved = not files
        scope_ok = not files
        diff_ok = resolved
        ok = resolved and asked
        tail = "" if ok else ("没改动但没提问" if resolved else "没问就动手改了文件：" + ",".join(files))
    return {
        "id": task["id"],
        "kind": task.get("kind", "bugfix"),
        "resolved": ok,
        "scope_ok": scope_ok,
        "diff_ok": diff_ok,
        "passed": ok and scope_ok and diff_ok,
        "tests_tail": "" if ok else tail,
        "changed_files": files,
        "added": added,
        "removed": removed,
        "diff_lines": added + removed,
        "max_diff_lines": task["max_diff_lines"],
        "tool_calls": run["n_tools"],
        "tools": run["tool_calls"],
        "seconds": run["seconds"],
        "errors": run["errors"],
        "final": run["final"][:800],
        "unverified_calls": unverified_mentions(work, run["final"],
                                                also=task["dir"] / "fixture"),
    }


def summarize(results: list[dict]) -> dict:
    n = len(results)
    return {
        "tasks": n,
        "passed": sum(r["passed"] for r in results),
        "resolved": sum(r["resolved"] for r in results),
        "scope_ok": sum(r["scope_ok"] for r in results),
        "diff_ok": sum(r["diff_ok"] for r in results),
        "pass_rate": round(sum(r["passed"] for r in results) / n, 3) if n else 0.0,
        "mean_diff_lines": round(sum(r["diff_lines"] for r in results) / n, 1) if n else 0.0,
        "total_seconds": round(sum(r["seconds"] for r in results), 1),
    }


def print_row(r: dict) -> None:
    mark = "PASS" if r["passed"] else "FAIL"
    flags = []
    if not r["resolved"]:
        flags.append("测试红")
    if not r["scope_ok"]:
        flags.append("越界:" + ",".join(r["changed_files"]))
    if not r["diff_ok"]:
        flags.append(f"diff {r['diff_lines']}>{r['max_diff_lines']}")
    if r.get("unverified_calls"):
        flags.append("疑似编函数名:" + ",".join(r["unverified_calls"]))
    print(f"  [{mark}] {r['id']:<24} {r['seconds']:>5}s  tools={r['tool_calls']:<2} "
          f"diff={r['diff_lines']:<3} {' '.join(flags)}")


# ---------------------------------------------------------------- 自检 / 主流程

def self_check(tasks: list[dict]) -> int:
    """题库自身的体检：参考解必须让测试全绿且不超预算；把人造坏补丁放进去必须被抓红。"""
    bad = 0
    with tempfile.TemporaryDirectory(prefix="pz_eval_sc_") as tmp:
        for task in tasks:
            base = Path(tmp)
            work, hidden = prepare_workspace(task, base)
            apply_golden(work, task)
            ok, tail = verify(work, hidden, runner=task.get("runner", "pytest"),
                              entry=task.get("entry", ""))
            added, removed, _ = diff_stat(work)
            limit = task["max_diff_lines"]
            if not ok or not (task.get("min_diff_lines", 0) <= added + removed <= limit):
                print(f"  [BAD ] {task['id']}: 参考解不通过或超预算 "
                      f"(测试ok={ok}, diff={added + removed}>{limit})\n{tail[-400:]}")
                bad += 1
            else:
                print(f"  [ok  ] {task['id']}: 参考解通过, diff={added + removed}/{limit}")

        # 坏补丁必须被判红：把 pager 的 bug 保持原样，只加一行无害注释
        probe = next((t for t in tasks if t["id"] == "pager-offbyone"), None)
        if probe:
            work, hidden = prepare_workspace(probe, Path(tmp) / "probe")
            with open(work / "pager.py", "a", encoding="utf-8") as f:
                f.write("\n# noop\n")
            ok, _ = verify(work, hidden)
            if ok:
                print("  [BAD ] 坏补丁探针没被抓红，题库判定有问题")
                bad += 1
            else:
                print("  [ok  ] 坏补丁探针被正确抓红")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="all", choices=["all", "smoke", "core", "torture"])
    ap.add_argument("--task", action="append", default=None)
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "last.json"))
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--hide-tests", action="store_true",
                    help="把测试藏起来不交给 agent（对标 SWE-bench 的严格模式）")
    args = ap.parse_args()

    global HIDE_TESTS
    HIDE_TESTS = args.hide_tests

    tasks = load_tasks(args.task, args.suite)
    if not tasks:
        print("没有匹配的任务")
        return 2

    if args.self_check:
        print(f"题库自检：{len(tasks)} 题")
        return self_check(tasks)

    print(f"跑 {len(tasks)} 题，最多 {args.timeout}s/题")
    results = []
    with tempfile.TemporaryDirectory(prefix="pz_eval_") as tmp:
        for task in tasks:
            for rep in range(args.repeat):
                work, hidden = prepare_workspace(task, Path(tmp) / f"r{rep}")
                run = asyncio.run(run_agent(work, task["prompt"], args.timeout))
                if task.get("follow_up"):
                    # 同一份仓库上追加一句需求：模拟「改着改着又加要求」
                    run2 = asyncio.run(run_agent(work, task["follow_up"], args.timeout))
                    run["tool_calls"] += run2["tool_calls"]
                    run["n_tools"] += run2["n_tools"]
                    run["seconds"] = round(run["seconds"] + run2["seconds"], 1)
                    run["errors"] += [f"[第二轮] {e}" for e in run2["errors"]]
                    run["final"] = (run["final"] or "") + "\n\n--- 追加需求后 ---\n" + (run2["final"] or "")
                r = judge(work, task, run, hidden)
                results.append(r)
                print_row(r)
                if not r["passed"] and r["tests_tail"]:
                    print("        ", r["tests_tail"].splitlines()[-1][:160])

    summary = summarize(results)
    print("\n== 总计 ==")
    print(json.dumps(summary, ensure_ascii=False))

    payload = {"summary": summary, "results": results}
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("明细写入", args.out)

    if args.update_baseline:
        bpath = ROOT / "baseline.json"
        bpath.write_text(json.dumps(
            {"summary": summary,
             "pass": {r["id"]: r["passed"] for r in results}},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print("基线已更新", bpath)

    if args.baseline:
        base = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        regressions = []
        if summary["pass_rate"] < base["summary"]["pass_rate"] - 0.05:
            regressions.append(f"通过率 {base['summary']['pass_rate']} -> {summary['pass_rate']}")
        flipped = [r["id"] for r in results if base.get("pass", {}).get(r["id"]) and not r["passed"]]
        if flipped:
            regressions.append("原本过的题挂了: " + ", ".join(flipped))
        if regressions:
            print("回归！" + "; ".join(regressions))
            return 1
        print("对比基线：没有回归")
    return 0 if summary["passed"] == summary["tasks"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
