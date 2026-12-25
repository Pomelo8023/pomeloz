"""房子的通用规则：换模型也不该变的那部分，必须每个 harness 都有"""
from backend.agent.harness import HOUSE_RULES, HarnessRegistry, harness_registry

# 这些是「换了模型也成立」的硬规则，任何一个 harness 提示词里都必须出现
MUST_HAVE = [
    "中文",
    "edit_file",
    "batch_edit",
    "唯一匹配",
    "只改这次需求涉及的文件",
    "测试文件默认只读",
    "复现",
    "run_checks",
    "final_answer",
    "send_file_to_user",
]


def _tool_harnesses():
    return [h for h in harness_registry._harnesses.values() if h.available_tools]


def test_every_harness_contains_house_rules():
    for h in _tool_harnesses():
        prompt = h.system_prompt
        for phrase in MUST_HAVE:
            assert phrase in prompt, f"{h.name} 的提示词缺了「{phrase}」"


def test_unknown_model_gets_full_house_rules():
    reg = HarnessRegistry()
    h = reg.auto_select("some-brand-new-model-2027")
    assert h.name == "universal"
    assert "唯一匹配" in h.system_prompt


def test_known_models_share_the_same_core():
    reg = HarnessRegistry()
    for model in ("deepseek-chat", "glm-4", "agnes-pro", "qwen2.5-coder:3b"):
        h = reg.auto_select(model)
        assert "只改这次需求涉及的文件" in h.system_prompt, model


def test_model_notes_are_short_patches_only():
    """model_notes 只允许写几句「这个族特有的毛病」，不许把通用规则再抄一遍。"""
    for h in _tool_harnesses():
        notes = h.model_notes or ""
        assert len(notes) <= 200, f"{h.name} 的 model_notes 太长了，应该在 HOUSE_RULES 里写"
        assert "你是 PomeloZ" not in notes


def test_minimal_harness_has_no_tools():
    h = harness_registry.get("minimal")
    assert h.available_tools == []
    assert h.max_iterations == 1


def test_house_rules_cover_the_four_guardrails():
    """四道闸门：最小改动 / 定点替换 / 先复现 / 完成前验证。"""
    assert "只改" in HOUSE_RULES
    assert "edit_file" in HOUSE_RULES
    assert "复现" in HOUSE_RULES
    assert "run_checks" in HOUSE_RULES


def test_house_rules_stay_short():
    """规则太长模型抓不住重点：控制在 150 行以内，细节下沉到文档。"""
    assert len(HOUSE_RULES.splitlines()) <= 150


def test_house_rules_have_numbered_flow():
    """按失败类别组织：动手前 → 改法 → 边界 → 验证 → 汇报。"""
    for section in ("【① ", "【② ", "【③ ", "【④ ", "【⑤ "):
        assert section in HOUSE_RULES


def test_house_rules_include_default_frontend_tokens():
    """默认设计规范要给出可直接照抄的颜色和尺寸，减少模型试错轮次。"""
    assert "默认前端设计规范" in HOUSE_RULES
    for token in ("#1d4ed8", "#182230", "#475467", "#f5f7fb", "44px", "14px", "24px"):
        assert token in HOUSE_RULES, token
    assert "对比" in HOUSE_RULES
    assert "placeholder" in HOUSE_RULES
    assert "选中态" in HOUSE_RULES
    assert "aria-pressed" in HOUSE_RULES


def test_house_rules_cover_interaction_and_reporting_gaps():
    """真实评测暴露的坑：动作按钮混进筛选 class、CSV 引号/口径、编号需求汇报漏项。"""
    assert "只汇报最后改的一项" in HOUSE_RULES
    assert "动作按钮" in HOUSE_RULES and "独立 class" in HOUSE_RULES
    assert "一开始就要有选中态" in HOUSE_RULES
    assert "引号必须成对" in HOUSE_RULES and "当前筛选结果" in HOUSE_RULES
    assert "汇总口径" in HOUSE_RULES and "示例数字" in HOUSE_RULES
    assert "临时验证脚本" in HOUSE_RULES


def test_house_rules_push_parallel_calls_and_first_time_right():
    """省请求：放开一轮并行多工具 + 一次成型，不再有「一次只调一个工具」的自我限制。"""
    assert "并行调用" in HOUSE_RULES
    assert "一次成型" in HOUSE_RULES
    for h in _tool_harnesses():
        assert "一次只调一个工具" not in (h.model_notes or ""), h.name
