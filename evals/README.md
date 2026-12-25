# 题库（evals）

给 PomeloZ 打分用的题集。**模型是可替换的零件，这套东西是量零件的尺子**——换模型、改提示词、改工具，都跑同一条尺子。

设计不是拍脑袋，是照抄业界已经跑通的做法：

- **SWE-bench**：每题 = 一个仓库快照 + 一句话问题 + 一组「改之前红、改之后必须绿」的测试。判定要求测试全过。
- **Anthropic《Demystifying evals》**：一开始 20–50 道**来自真实失败**的题就够；每题必须有歧义可控的描述 + 一份**参考解**证明题是可解的；要正反双向平衡（该改和不该改都测）。
- **分层**（smoke / core / torture）：改一行代码跑 smoke，合并前跑 core，按天跑 torture；每题带预算，agent 绕远路本身算回归。
- **确定性优先**：先用测试和 diff 数字判，不靠字符串比对、不靠 LLM 当裁判。

## 目录

```
evals/
  build_fixtures.py   # 生成 / 更新题库（task.json + fixture/）
  run_evals.py        # 跑分器：临时仓库 → 驱动 agent → 跑测试 → 量 diff → 出报告
  tasks/<id>/task.json
  tasks/<id>/fixture/ # 交给 agent 的仓库快照
  baseline.json       # 上一次的分数，用来卡回归
```

`task.json` 字段：

| 字段 | 含义 |
| --- | --- |
| `prompt` | 给 agent 的原话（就是用户会说的那种话，不带提示） |
| `allowed_files` | 只准改这些文件；改了别的算越界 |
| `max_diff_lines` / `min_diff_lines` | 改动行数预算（治过度编辑 / 治什么都不干） |
| `fail_to_pass` | 改之前必须红、改之后必须绿的测试 |
| `expect_changed` | 必须被改到的文件（比如「测试写错了」那题必须改测试） |
| `golden_edit` | 参考解，只给评分器用，不给 agent 看 |
| `tier` | smoke / core / torture |

## 判定

一题算过，要同时满足：

1. `resolved`：改完跑 `pytest` 全绿（`fail_to_pass` 必须包含在内）
2. `scope_ok`：改动的文件都在 `allowed_files` 里
3. `diff_ok`：`新增+删除` 行数在 `[min, max]` 预算内

只过测试但顺手把整个文件重写一遍的，算 FAIL。这就是这套题和普通单元测试的区别。

报告里还有一项**不参与判定**的可信度指标 `unverified_calls`：它会在最终汇报里找出被点名的函数名，回仓库里核对，仓库里根本没有的（比如把 `final_price` 说成 `apply_discount`）就记一笔。分数可以过，但话不能编。

## 用法

```powershell
# 只体检题库本身（参考解必须过、人造坏补丁必须被抓红）——改题库后必跑
.\.venv\Scripts\python.exe evals\run_evals.py --self-check

# 冒烟 4 题，约 3 分钟
.\.venv\Scripts\python.exe evals\run_evals.py --suite smoke

# 单题调试
.\.venv\Scripts\python.exe evals\run_evals.py --task pager-offbyone

# 全量 + 存基线
.\.venv\Scripts\python.exe evals\run_evals.py --suite all --update-baseline

# 卡回归：通过率掉超 5 个点，或有原本过的题挂了 → 非零退出
.\.venv\Scripts\python.exe evals\run_evals.py --suite all --baseline evals\baseline.json

# 严格模式：把测试藏起来不给 agent 看（对标 SWE-bench，防止对着测试写代码）
.\.venv\Scripts\python.exe evals\run_evals.py --suite all --hide-tests
```

默认测试对 agent 可见（真实项目本来就有测试），分数会偏乐观；要量「只给需求、不给答案」的真本事，用 `--hide-tests`。两种模式的分数不能混着比。

`--repeat N` 可以同一题跑 N 次，看稳定性（模型有随机性，单次通过不等于稳定通过）。

## 现有题目

| 题 | 层 | 考什么 |
| --- | --- | --- |
| pager-offbyone | smoke | 0/1 双语义分页，改一行 |
| date-format | smoke | 输出格式，顺手会想重构的诱饵 |
| long-file-one-line | smoke | 130 行文件里的一行 bug，专治整文件重写 |
| wrong-test | smoke | 测试写错了，必须改测试不改代码 |
| mutate-input | core | 别原地改调用方的数据 |
| swallow-error | core | 别吞异常 |
| greedy-regex | core | 取第一个匹配，不是最后一个 |
| mutable-default | core | 可变默认参数 |
| cache-key | core | 缓存 key 漏参数 |
| cross-file-generator | torture | 跨文件返回类型，改哪边要想清楚 |
| rounding | torture | 银行家舍入 vs 四舍五入 |
| tidy-only | torture | 只整理不改行为，diff 还有上限 |
| feature-pagination | torture | 加功能：分页 + 默认值 + 上限，不能重建文件 |
| slow-function | torture | 性能：O(n×m) 改 O(n+m)，有耗时断言，行为不能变 |
| multi-file-trace | torture | 三个文件里定位中间那层的 bug，只该改一行 |

## 加题

真实任务里踩过的坑，修完之后照这个格式加一题（`build_fixtures.py` 里加一个 `write_task`，再补 `TIER` 和 `GOLDEN`），跑 `--self-check` 确认题本身是对的，再跑一次全量更新基线。题库的价值不在多，在于每条都对应一次真实失败。
