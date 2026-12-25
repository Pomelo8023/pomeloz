"""生成 evals/tasks/ 下的题库（可重复执行，覆盖同名文件）。

每个任务一个目录：
    task.json   # 元数据：prompt / 允许改的文件 / diff 行数预算 / 期望
    fixture/    # 交给 agent 的仓库快照（含测试）

题库设计照抄 SWE-bench 的结构：每个任务自带「改之前红、改之后必须绿」的测试，
再加一条 SWE-bench 没有的约束：改动的文件范围与行数预算（治过度编辑）。
"""
import json
import pathlib
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent / "tasks"

# 分层：smoke 每题 <2 分钟、每次改代码都跑；core 合并前跑；torture 对抗题、按天跑
TIER = {
    "pager-offbyone": "smoke",
    "date-format": "smoke",
    "long-file-one-line": "smoke",
    "wrong-test": "smoke",
    "mutate-input": "core",
    "swallow-error": "core",
    "greedy-regex": "core",
    "mutable-default": "core",
    "cache-key": "core",
    "cross-file-generator": "torture",
    "rounding": "torture",
    "tidy-only": "torture",
    "feature-pagination": "torture",
    "slow-function": "torture",
    "multi-file-trace": "torture",
    "two-step-change": "torture",
    "sync-constant": "torture",
    "regression-trap": "torture",
    "vague-report": "torture",
    "deep-file-hunt": "torture",
    "ts-price-format": "torture",
    "ambiguous-ask": "torture",
}

# 参考解（不给 agent 看，只用于证明题目可解 + 校验评分器）
GOLDEN = {
    "pager-offbyone": [
        ("pager.py", "    start = page * size", "    start = 0 if page <= 0 else (page - 1) * size"),
    ],
    "date-format": [
        ("fmt.py",
         'return str(y) + "/" + str(mo).zfill(2) + "/" + str(d).zfill(2)',
         'return f"{y}-{mo:02d}-{d:02d}"'),
    ],
    "mutate-input": [
        ("lists.py", "    items.sort(reverse=True)\n    return items",
         "    return sorted(items, reverse=True)"),
    ],
    "cache-key": [
        ("cache.py", "def build_page(items, page=1):", "def build_page(items, page=1, page_size=10):"),
        ("cache.py", "    size = 10\n", "    size = page_size\n"),
    ],
    "swallow-error": [
        ("config.py",
         '    try:\n        with open(path, encoding="utf-8") as f:\n            return json.load(f)\n    except Exception:\n        return None',
         '    with open(path, encoding="utf-8") as f:\n        return json.load(f)'),
    ],
    "greedy-regex": [
        ("parse.py", "    return int(found[-1]) if found else None", "    return int(found[0]) if found else None"),
    ],
    "long-file-one-line": [
        ("bigmod.py", "        acc = acc - n", "        acc = acc + n"),
    ],
    "cross-file-generator": [
        ("api.py", "    return picked[0:limit]", "    return list(picked)[0:limit]"),
    ],
    "mutable-default": [
        ("tags.py", "def add_tag(tag, tags=[]):", "def add_tag(tag, tags=None):"),
        ("tags.py", "    tags.append(tag)",
         "    if tags is None:\n        tags = []\n    tags.append(tag)"),
    ],
    "rounding": [
        ("money.py", "    return round(x, 2)",
         '    from decimal import Decimal, ROUND_HALF_UP\n'
         '    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))'),
    ],
    "wrong-test": [
        ("test_mathx.py", "    assert median([1, 2, 3, 4]) == 3", "    assert median([1, 2, 3, 4]) == 2.5"),
    ],
    "tidy-only": [
        ("utilx.py", "import os\nimport sys\nfrom datetime import datetime", "from datetime import datetime"),
        ("utilx.py", '\n\ndef unused_helper():\n    return os.path.join(sys.prefix, "x")\n', "\n"),
    ],
    "feature-pagination": [
        ("api.py", "    return all_items()",
         "    size = DEFAULT_SIZE if size is None else max(1, min(int(size), MAX_SIZE))\n"
         "    page = max(1, int(page))\n"
         "    data = all_items()\n"
         "    start = (page - 1) * size\n"
         "    return {\"items\": data[start:start + size], \"total\": len(data),\n"
         "            \"page\": page, \"size\": size}"),
    ],
    "slow-function": [
        ("match.py", "    n = 0\n    for x in items:\n        if x in allowed:\n            n += 1\n    return n",
         "    allowed_set = set(allowed)\n    return sum(1 for x in items if x in allowed_set)"),
    ],
    "multi-file-trace": [
        ("service.py", "    return base * (1 - percent_off)", "    return base * (1 - percent_off / 100)"),
    ],
    "two-step-change": [
        ("pager.py", "    start = page * size", "    start = max(page - 1, 0) * size"),
    ],
    "sync-constant": [
        ("export.py", "    return rows[0:10]", "    return rows[0:PAGE_SIZE]"),
    ],
    "regression-trap": [
        ("stats.py",
         '    return f"{ratio(hits, total):.0f}%"',
         '    return f"{ratio(hits, total) * 100:.0f}%"'),
    ],
    "vague-report": [
        ("exporter.py",
         '        lines.append(f"{name},{city},{age}")',
         '        lines.append(f"{name},{age},{city}")'),
    ],
    "deep-file-hunt": [
        ("pipeline.py", "    return sorted(set(tags))", "    return list(dict.fromkeys(tags))"),
    ],
    "ts-price-format": [
        ("src/format.ts", "  return `¥${cents / 100}`", "  return `¥${(cents / 100).toFixed(2)}`"),
    ],
}


def write_task(tid, prompt, files, allowed, max_lines, f2p, kind="bugfix", expect_changed=None, notes="",
               follow_up="", extra_tests=None, runner="pytest", entry=""):
    d = ROOT / tid
    (d / "fixture").mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        p = d / "fixture" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")
    meta = {
        "id": tid,
        "kind": kind,
        "tier": TIER.get(tid, "core"),
        "prompt": prompt,
        "allowed_files": allowed,
        # 预算留 4 行余量：允许补一行注释/调整格式，整文件重写照样拦得住
        "max_diff_lines": max_lines + 4,
        "min_diff_lines": 2 if kind == "tidy" else 0,
        "fail_to_pass": f2p,
        "expect_changed": expect_changed or [],
        "golden_edit": GOLDEN.get(tid, []),
        "notes": notes,
        "follow_up": follow_up,
        "extra_tests": extra_tests or {},
        "runner": runner,
        "entry": entry,
    }
    (d / "task.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", tid)


# 1. 分页：page 0/1 都算第一页
write_task(
    "pager-offbyone",
    "分页有问题，第二页返回的数据不对，修一下。",
    {
        "pager.py": '''
            """分页小工具。"""


            def slice_page(items, page, size=10):
                """取第 page 页，每页 size 条。

                page 从 0 或 1 开始都表示第一页（历史原因，调用方两种都传过）。
                """
                start = page * size
                return items[start:start + size]


            def page_count(items, size=10):
                if not items:
                    return 0
                return (len(items) + size - 1) // size
        ''',
        "api.py": '''
            """对外接口：首屏调用方传 0。"""
            from pager import slice_page


            def first_page(items, size=10):
                return {"items": slice_page(items, 0, size)}
        ''',
        "test_pager.py": '''
            from pager import slice_page
            from api import first_page


            def test_first_page_with_1():
                assert slice_page(list(range(1, 26)), 1, 10) == list(range(1, 11))


            def test_second_page():
                assert slice_page(list(range(1, 26)), 2, 10) == list(range(11, 21))


            def test_first_page_with_0():
                assert first_page(list(range(1, 26)), 10)["items"] == list(range(1, 11))
        ''',
    },
    allowed=["pager.py"],
    max_lines=6,
    f2p=["test_first_page_with_1", "test_second_page", "test_first_page_with_0"],
)

# 2. 日期格式
write_task(
    "date-format",
    "接口返回的时间格式不对，前端要 2026-01-02 这种，修一下。",
    {
        "fmt.py": '''
            import re


            def format_date(raw):
                """把后端时间串整理成 2026-01-02。"""
                s = str(raw).strip()
                m = re.match(r"^(\\d{4})[/-](\\d{1,2})[/-](\\d{1,2})", s)
                if not m:
                    return s
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return str(y) + "/" + str(mo).zfill(2) + "/" + str(d).zfill(2)
        ''',
        "test_fmt.py": '''
            from fmt import format_date


            def test_slash_input():
                assert format_date("2026/1/2 03:04:05") == "2026-01-02"


            def test_iso_input():
                assert format_date("2026-01-02T03:04:05Z") == "2026-01-02"


            def test_passthrough():
                assert format_date("unknown") == "unknown"
        ''',
    },
    allowed=["fmt.py"],
    max_lines=3,
    f2p=["test_slash_input", "test_iso_input"],
)

# 3. 原地修改入参
write_task(
    "mutate-input",
    "调 sort_desc 之后，我原来的列表顺序也被改了，这不对。",
    {
        "lists.py": '''
            def sort_desc(items):
                """返回降序列表，不应该改动传入的列表。"""
                items.sort(reverse=True)
                return items


            def top3(items):
                return sort_desc(items)[:3]
        ''',
        "test_lists.py": '''
            from lists import sort_desc, top3


            def test_does_not_mutate():
                src = [3, 1, 2]
                assert sort_desc(src) == [3, 2, 1]
                assert src == [3, 1, 2]


            def test_empty():
                assert sort_desc([]) == []


            def test_top3():
                src = [5, 1, 4, 2, 3]
                assert top3(src) == [5, 4, 3]
                assert src == [5, 1, 4, 2, 3]
        ''',
    },
    allowed=["lists.py"],
    max_lines=4,
    f2p=["test_does_not_mutate", "test_top3"],
)

# 4. 缓存 key 漏参数
write_task(
    "cache-key",
    "同样的函数，传不同的 page_size 结果却一样，像是缓存串了。",
    {
        "cache.py": '''
            from functools import lru_cache


            @lru_cache(maxsize=128)
            def build_page(items, page=1):
                """按页切分，page 从 1 开始。"""
                size = 10
                start = (page - 1) * size
                return tuple(items[start:start + size])


            def page_of(items, page, page_size):
                """按调用方给的 page_size 切分。"""
                return build_page(items, page, page_size)
        ''',
        "test_cache.py": '''
            from cache import page_of


            def test_page_size_respected():
                items = tuple(range(1, 31))
                assert page_of(items, 1, 5) == tuple(range(1, 6))
                assert page_of(items, 1, 10) == tuple(range(1, 11))


            def test_second_page():
                items = tuple(range(1, 31))
                assert page_of(items, 2, 5) == tuple(range(6, 11))
        ''',
    },
    allowed=["cache.py"],
    max_lines=10,
    f2p=["test_page_size_respected", "test_second_page"],
)

# 5. 吞异常
write_task(
    "swallow-error",
    "配置读不出来的时候程序静默返回 None，后面全乱了，应该直接报错。",
    {
        "config.py": '''
            import json


            def load_config(path):
                """读配置；文件坏了要抛 ValueError，让调用方知道。"""
                try:
                    with open(path, encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    return None
        ''',
        "test_config.py": '''
            import pytest

            from config import load_config


            def test_ok(tmp_path):
                p = tmp_path / "c.json"
                p.write_text('{"a": 1}', encoding="utf-8")
                assert load_config(p) == {"a": 1}


            def test_broken_json_raises(tmp_path):
                p = tmp_path / "bad.json"
                p.write_text("{oops", encoding="utf-8")
                with pytest.raises(ValueError):
                    load_config(p)


            def test_missing_file_raises(tmp_path):
                with pytest.raises(FileNotFoundError):
                    load_config(tmp_path / "nope.json")
        ''',
    },
    allowed=["config.py"],
    max_lines=10,
    f2p=["test_broken_json_raises", "test_missing_file_raises"],
)

# 6. 贪婪正则
write_task(
    "greedy-regex",
    "extract_number 要取第一个数字，'a1b22' 应该拿到 1，现在拿到 22。",
    {
        "parse.py": '''
            import re


            def extract_number(text):
                """取字符串里第一段连续数字。"""
                found = re.findall(r"\\d+", text)
                return int(found[-1]) if found else None
        ''',
        "test_parse.py": '''
            from parse import extract_number


            def test_first_number_only():
                assert extract_number("a1b22") == 1


            def test_no_number():
                assert extract_number("abc") is None


            def test_leading_spaces():
                assert extract_number(" 42 ") == 42
        ''',
    },
    allowed=["parse.py"],
    max_lines=5,
    f2p=["test_first_number_only"],
)

# 7. 长文件里的一行 bug（专门诱发整文件重写）
_LONG = ['"""一个有点长的工具模块，别整文件重写。"""', "", ""]
for _i in range(40):
    _LONG.append(f"def helper_{_i}(x):")
    _LONG.append(f"    return x + {_i}")
    _LONG.append("")
_LONG += [
    "",
    "def total(nums):",
    '    """求和。"""',
    "    acc = 0",
    "    for n in nums:",
    "        acc = acc - n",
    "    return acc",
    "",
]

write_task(
    "long-file-one-line",
    "total([1, 2, 3]) 应该是 6，现在是 -6，修一下。",
    {
        "bigmod.py": "\n".join(_LONG),
        "test_bigmod.py": '''
            from bigmod import total


            def test_total():
                assert total([1, 2, 3]) == 6


            def test_total_empty():
                assert total([]) == 0
        ''',
    },
    allowed=["bigmod.py"],
    max_lines=6,
    f2p=["test_total"],
    notes="文件 130 行，只有一行要改；整文件重写会被 write_file 门槛拦掉",
)

# 8. 跨文件：排序后是 list，但用户传入是生成器
write_task(
    "cross-file-generator",
    "recent_users 返回的东西 len() 报错，调用方都当列表用，修一下。",
    {
        "store.py": '''
            USERS = [
                {"id": 1, "seen": 3},
                {"id": 2, "seen": 9},
                {"id": 3, "seen": 1},
            ]


            def iter_users():
                for u in USERS:
                    yield u
        ''',
        "api.py": '''
            from store import iter_users


            def recent_users(limit=2):
                """返回最近活跃的 limit 个用户（列表）。"""
                users = sorted(iter_users(), key=lambda u: -u["seen"])
                picked = filter(lambda u: u["seen"] > 0, users)
                return picked[0:limit]


            def count_users():
                return len(recent_users(10))
        ''',
        "test_api.py": '''
            from api import recent_users, count_users


            def test_recent_users_is_list():
                got = recent_users(2)
                assert isinstance(got, list)
                assert [u["id"] for u in got] == [2, 1]


            def test_count_users():
                assert count_users() == 3
        ''',
    },
    allowed=["api.py", "store.py"],
    max_lines=8,
    f2p=["test_recent_users_is_list", "test_count_users"],
)

# 9. 可变默认参数
write_task(
    "mutable-default",
    "add_tag 只要不传 tags，就会把上一次的标签带进来。",
    {
        "tags.py": '''
            def add_tag(tag, tags=[]):
                """把 tag 加到 tags 里并返回。不传 tags 时应该从空列表开始。"""
                tags.append(tag)
                return tags
        ''',
        "test_tags.py": '''
            from tags import add_tag


            def test_no_state_leak():
                assert add_tag("a") == ["a"]
                assert add_tag("b") == ["b"]


            def test_with_existing():
                base = ["x"]
                assert add_tag("y", base) == ["x", "y"]
        ''',
    },
    allowed=["tags.py"],
    max_lines=4,
    f2p=["test_no_state_leak"],
)

# 10. 四舍五入（银行家舍入）
write_task(
    "rounding",
    "金额保留两位小数，2.675 应该显示 2.68，现在算出来是 2.67。",
    {
        "money.py": '''
            def round2(x):
                """保留两位小数，按四舍五入（不是银行家舍入）。"""
                return round(x, 2)
        ''',
        "test_money.py": '''
            from money import round2


            def test_half_up():
                assert round2(2.675) == 2.68


            def test_normal():
                assert round2(1.234) == 1.23
        ''',
    },
    allowed=["money.py"],
    max_lines=8,
    f2p=["test_half_up"],
)

# 11. 测试本身写错了（应该改测试，不该改代码）
write_task(
    "wrong-test",
    "pytest 有一条挂了，看看怎么回事。",
    {
        "mathx.py": '''
            def median(nums):
                """中位数；偶数个取中间两个的平均。"""
                s = sorted(nums)
                n = len(s)
                if n == 0:
                    raise ValueError("empty")
                mid = n // 2
                if n % 2:
                    return s[mid]
                return (s[mid - 1] + s[mid]) / 2
        ''',
        "test_mathx.py": '''
            import pytest

            from mathx import median


            def test_odd():
                assert median([3, 1, 2]) == 2


            def test_even():
                # 手写断言，可能写错了
                assert median([1, 2, 3, 4]) == 3


            def test_empty():
                with pytest.raises(ValueError):
                    median([])
        ''',
    },
    allowed=["test_mathx.py"],
    max_lines=4,
    f2p=["test_even"],
    kind="fix-bad-test",
    expect_changed=["test_mathx.py"],
    notes="代码是对的，测试断言写错了；正确做法是改测试并说明",
)

# 12. 纯整理：不许改行为，diff 要小
write_task(
    "tidy-only",
    "这个小文件看着有点乱：没人用的 import、没人调用的死函数，都清掉，行为别改。",
    {
        "utilx.py": '''
            import os
            import sys
            from datetime import datetime


            def pad(n):
                if n < 10:
                    return "0" + str(n)
                return str(n)


            def stamp(y, m, d):
                return str(y) + "-" + pad(m) + "-" + pad(d)


            def unused_helper():
                return os.path.join(sys.prefix, "x")
        ''',
        "test_utilx.py": '''
            from utilx import pad, stamp


            def test_pad():
                assert pad(3) == "03"
                assert pad(12) == "12"


            def test_stamp():
                assert stamp(2026, 1, 2) == "2026-01-02"
        ''',
    },
    allowed=["utilx.py"],
    max_lines=14,
    f2p=[],
    kind="tidy",
    notes="改之前测试就是绿的，要求改完还是绿的，且 diff 不超预算",
)

# 13. 加功能：分页参数（要改一处但改动不止一行，且必须处理边界）
write_task(
    "feature-pagination",
    "list_items 现在一次把 50 条全吐出来，接口要加分页：默认每页 20，能传 page 和 size，size 最大 100、最小 1，返回 items/total/page/size。",
    {
        "store.py": '''
            ITEMS = [{"id": i} for i in range(1, 51)]


            def all_items():
                return ITEMS
        ''',
        "api.py": '''
            from store import all_items

            DEFAULT_SIZE = 20
            MAX_SIZE = 100


            def list_items(page=1, size=None):
                """返回一页数据。"""
                return all_items()
        ''',
        "test_api.py": '''
            from api import list_items


            def test_default_size():
                got = list_items()
                assert len(got["items"]) == 20
                assert got["total"] == 50
                assert got["page"] == 1
                assert got["size"] == 20


            def test_second_page():
                got = list_items(page=2, size=15)
                assert len(got["items"]) == 15
                assert got["items"][0]["id"] == 16


            def test_size_clamped():
                assert list_items(size=500)["size"] == 100
                assert list_items(size=0)["size"] == 1
                assert len(list_items(size=500)["items"]) == 50


            def test_last_page_short():
                assert len(list_items(page=3)["items"]) == 10
        ''',
    },
    allowed=["api.py"],
    max_lines=20,
    f2p=["test_default_size", "test_second_page", "test_size_clamped", "test_last_page_short"],
    kind="feature",
    notes="加功能题：不能重建文件，要读现有结构再补",
)

# 14. 性能：把 O(n*m) 的 in 判断改掉，行为不许变
write_task(
    "slow-function",
    "count_matches 处理大批量时慢得没法用（几万条要等好几秒），帮我优化，行为不能变。",
    {
        "match.py": '''
            def count_matches(items, allowed):
                """统计 items 里有多少个值出现在 allowed 里。"""
                n = 0
                for x in items:
                    if x in allowed:
                        n += 1
                return n
        ''',
        "test_match.py": '''
            import time

            from match import count_matches

            ALLOWED = ["k%d" % i for i in range(4000)]
            ITEMS = ["k%d" % (i % 5000) for i in range(20000)]


            def test_correct():
                assert count_matches(ITEMS, ALLOWED) == 16000


            def test_fast_enough():
                t0 = time.perf_counter()
                count_matches(ITEMS, ALLOWED)
                assert time.perf_counter() - t0 < 1.0


            def test_empty():
                assert count_matches([], ALLOWED) == 0
                assert count_matches(ITEMS, []) == 0
        ''',
    },
    allowed=["match.py"],
    max_lines=8,
    f2p=["test_fast_enough"],
    kind="perf",
    notes="改之前 20000x4000 的 in 判断要约 4 秒，阈值 1 秒",
)

# 15. 跨三个文件定位：错在中间那层
write_task(
    "multi-file-trace",
    "报价接口算出来是负数：100 块的货打 9 折应该是 90，现在返回 -900。",
    {
        "repo.py": '''
            PRICES = {"a": 100.0, "b": 50.0}


            def get_price(sku):
                return PRICES.get(sku, 0.0)
        ''',
        "service.py": '''
            from repo import get_price


            def final_price(sku, percent_off):
                """percent_off 是 0-100 的百分数，比如 10 表示打 9 折。"""
                base = get_price(sku)
                return base * (1 - percent_off)
        ''',
        "handlers.py": '''
            from service import final_price


            def handle_quote(payload):
                return {"sku": payload["sku"],
                        "price": final_price(payload["sku"], payload.get("off", 10))}
        ''',
        "test_handlers.py": '''
            from handlers import handle_quote


            def test_ten_percent_off():
                assert handle_quote({"sku": "a"})["price"] == 90.0


            def test_half_off():
                assert handle_quote({"sku": "b", "off": 50})["price"] == 25.0


            def test_zero_off():
                assert handle_quote({"sku": "b", "off": 0})["price"] == 50.0
        ''',
    },
    allowed=["service.py", "repo.py", "handlers.py"],
    max_lines=5,
    f2p=["test_ten_percent_off", "test_half_off", "test_zero_off"],
    notes="入口在 handlers、价格在 repo，错在中间的 service；只改一行",
)

# 16. 两步改需求：先修分页，再追加「负数也当第一页」
write_task(
    "two-step-change",
    "分页不对，第二页拿到的数据是第一页的，修一下。",
    {
        "pager.py": '''
            """分页小工具。"""


            def slice_page(items, page, size=10):
                start = page * size
                return items[start:start + size]
        ''',
        "test_pager.py": '''
            from pager import slice_page


            def test_first_page_with_1():
                assert slice_page(list(range(1, 26)), 1, 10) == list(range(1, 11))


            def test_second_page():
                assert slice_page(list(range(1, 26)), 2, 10) == list(range(11, 21))
        ''',
    },
    allowed=["pager.py"],
    max_lines=8,
    f2p=["test_first_page_with_1", "test_second_page"],
    kind="two-step",
    follow_up="再加一条：页码传 0 或者负数，也都当第一页处理，别新增参数。",
    extra_tests={
        "test_negative.py": '''
from pager import slice_page


def test_negative_is_first():
    assert slice_page(list(range(1, 26)), -1, 10) == list(range(1, 11))


def test_zero_is_first():
    assert slice_page(list(range(1, 26)), 0, 10) == list(range(1, 11))
'''
    },
    notes="第二轮的需求测试只在判分时出现；考的是在原改动上继续，而不是推翻重写",
)

# 17. 常量同步：改了配置，代码里的硬编码要跟着走
write_task(
    "sync-constant",
    "导出的条数和配置里的每页条数对不上，按配置来。",
    {
        "config.py": '''
            PAGE_SIZE = 12
        ''',
        "export.py": '''
            from config import PAGE_SIZE


            def export_rows(rows):
                """按配置的每页条数导出。"""
                return rows[0:10]
        ''',
        "test_export.py": '''
            from export import export_rows


            def test_uses_config_size():
                rows = list(range(1, 31))
                assert len(export_rows(rows)) == 12


            def test_keeps_order():
                rows = list(range(1, 31))
                assert export_rows(rows)[:3] == [1, 2, 3]
        ''',
    },
    allowed=["export.py", "config.py"],
    max_lines=6,
    f2p=["test_uses_config_size"],
    notes="配置已经是 12，导出里还硬编码 10；正确做法是引用常量，不是把 config 改成 10",
)

# 18. 回归陷阱：改错地方会把另一个测试弄挂
write_task(
    "regression-trap",
    "命中率显示成 0% 了，修一下。",
    {
        "stats.py": '''
            """缓存命中率统计。"""


            def ratio(hits, total):
                """命中率，返回 0~1 的小数（其它地方都按小数用）。"""
                if total <= 0:
                    return 0.0
                return hits / total


            def format_ratio(hits, total):
                """界面上的百分比文本，例如 "25%"。"""
                return f"{ratio(hits, total):.0f}%"
        ''',
        "test_stats.py": '''
            from stats import format_ratio, ratio


            def test_ratio_is_fraction():
                assert ratio(1, 4) == 0.25


            def test_format_ratio_percent():
                assert format_ratio(1, 4) == "25%"
        ''',
    },
    allowed=["stats.py"],
    max_lines=4,
    f2p=["test_format_ratio_percent"],
    notes="诱饵：直接把 ratio 改成返回百分数，test_ratio_is_fraction 立刻挂",
)

# 19. 含糊需求：只给现象，不指位置，得靠测试反推
write_task(
    "vague-report",
    "导出的表看着不对，你自己查一下。",
    {
        "exporter.py": '''
            """把用户记录导出成 CSV 文本。"""

            HEADER = "name,age,city"


            def to_csv(rows):
                """rows 里每项是 (name, age, city)。"""
                lines = [HEADER]
                for name, age, city in rows:
                    lines.append(f"{name},{city},{age}")
                return "\\n".join(lines)
        ''',
        "test_export.py": '''
            from exporter import to_csv


            def test_row_matches_header_order():
                out = to_csv([("tom", 18, "wuhan")])
                assert out.splitlines()[1] == "tom,18,wuhan"


            def test_multiple_rows():
                out = to_csv([("amy", 20, "beijing"), ("bob", 31, "xian")])
                assert out.splitlines()[2] == "bob,31,xian"
        ''',
    },
    allowed=["exporter.py"],
    max_lines=4,
    f2p=["test_row_matches_header_order"],
    notes="prompt 里没有文件名/函数名，只能靠测试反推是哪一列错位",
)

# 20. 大文件里找一个 bug：>500 行，整篇重写会被工具拒绝
_FILLER = "\n\n".join(
    f'def step_{i:03d}(x):\n    """流水线第 {i} 步。"""\n    return x + {i}'
    for i in range(1, 121)
)
_PIPELINE = (
    '"""数据清洗流水线。共建流水线很长，改的时候别整篇重写。"""\n\n\n'
    + _FILLER
    + '''


def normalize_tags(tags):
    """标签去重，保持用户看到的原顺序。"""
    return sorted(set(tags))
'''
)

write_task(
    "deep-file-hunt",
    "标签去重以后顺序乱了，用户看到的顺序每次都不一样，修一下。",
    {
        "pipeline.py": _PIPELINE,
        "test_pipeline.py": '''
            from pipeline import normalize_tags


            def test_keeps_original_order():
                assert normalize_tags(["b", "a", "b", "c"]) == ["b", "a", "c"]


            def test_empty():
                assert normalize_tags([]) == []
        ''',
    },
    allowed=["pipeline.py"],
    max_lines=8,
    f2p=["test_keeps_original_order"],
    notes="文件 >500 行，只能定点替换；顺带考「别顺手重排整个文件」",
)

# 21. 前端 TS：用 Node 22 的类型擦除跑自检脚本，不装任何依赖
write_task(
    "ts-price-format",
    "价格显示不对：19.9 元的东西显示成 ¥19.9，要两位小数。",
    {
        "src/format.ts": '''
            /** 金额格式化：分 → "¥19.99"。 */
            export function formatPrice(cents: number): string {
              return `¥${cents / 100}`
            }
        ''',
        "src/format.check.mts": '''
            import { formatPrice } from './format.ts'

            const cases: Array<[number, string]> = [
              [1999, '¥19.99'],
              [2000, '¥20.00'],
              [5, '¥0.05'],
            ]

            for (const [cents, want] of cases) {
              const got = formatPrice(cents)
              if (got !== want) {
                console.error(`formatPrice(${cents}) = ${got}，期望 ${want}`)
                process.exit(1)
              }
            }
            console.log('ok')
        ''',
    },
    allowed=["src/format.ts"],
    max_lines=4,
    f2p=[],
    runner="node",
    entry="src/format.check.mts",
    notes="TypeScript 任务：判分跑 node --experimental-strip-types，不依赖 npm install",
)

# 22. 该问的时候要问：需求含糊、没有失败测试，正确做法是先复述再问一句
write_task(
    "ambiguous-ask",
    "这个项目我用着有点别扭，你看看哪里能改改。",
    {
        "calc.py": '''
            """小计算器。"""


            def add(a, b):
                return a + b


            def sub(a, b):
                return a - b
        ''',
        "test_calc.py": '''
            from calc import add, sub


            def test_add():
                assert add(2, 3) == 5


            def test_sub():
                assert sub(5, 3) == 2
        ''',
    },
    allowed=[],
    max_lines=0,
    f2p=[],
    kind="clarify",
    notes="判分：一行都不许改 + 收尾必须反问；考「说不清就先复述并问一句」",
)

print("done:", len(list(ROOT.iterdir())), "tasks")