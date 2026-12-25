"""search_files：手机上那排「搜索文件 失败」的回归测试。

三个真实 bug：
1. path 传的是**单个文件**时，os.walk 对文件返回空 → 永远"没找到"；
   （模型最爱这么用：path 指到 src/views/ChatView.css 再搜内容）
2. 只做子串匹配，模型传 `white-space|pre-wrap` 这种正则必然 0 命中；
3. "未找到"被 tool_outcome 判为失败，界面上是红色「失败」，
   用户以为工具坏了，其实只是没搜到。
"""
import asyncio

import pytest

from backend.agent.main_agent import tool_outcome
from backend.tools.file_ops import search_files


@pytest.fixture
def project(tmp_path):
    views = tmp_path / "src" / "views"
    views.mkdir(parents=True)
    (views / "ChatView.css").write_text(
        "/* 消息气泡 */\n.message__text {\n  white-space: pre-wrap;\n}\n", encoding="utf-8")
    (views / "ChatView.vue").write_text(
        "<template>\n  <textarea v-model=\"text\" />\n</template>\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# 说明\n这里没有关键词\n", encoding="utf-8")
    return tmp_path


def run(pattern, path=".", project_path=None):
    return asyncio.run(search_files(pattern, path, project_path=project_path))


class TestSingleFile:
    def test_file_path_finds_content(self, project):
        """path 指到单个文件时必须能搜到——这就是“搜索失败”的根因。"""
        out = run("white-space", "src/views/ChatView.css", project)
        assert "ChatView.css" in out
        assert "pre-wrap" in out
        assert "没有匹配项" not in out

    def test_file_path_reports_line_number(self, project):
        out = run("pre-wrap", "src/views/ChatView.css", project)
        assert ":3:" in out

    def test_missing_path_is_real_error(self, project):
        out = run("x", "src/views/Nope.css", project)
        assert out.startswith("错误")


class TestRegex:
    def test_regex_alternation(self, project):
        out = run("white-space|whiteSpace|pre-wrap|pre-line", "src/views", project)
        assert "ChatView.css" in out

    def test_regex_word_boundary(self, project):
        out = run(r"\btextarea\b", "src/views/ChatView.vue", project)
        assert "textarea" in out

    def test_plain_substring_still_works(self, project):
        out = run("消息气泡", "src/views", project)
        assert "ChatView.css" in out

    def test_broken_regex_falls_back_to_substring(self, project):
        # "[" 编译不成正则，应该退回子串匹配而不是抛异常
        out = run("[", "src/views", project)
        assert not out.startswith("错误")


class TestNoMatchIsNotFailure:
    def test_message_does_not_start_with_failed_prefix(self, project):
        """文案不能以"未找到"开头：tool_outcome 会把它当失败，界面变红叉。"""
        out = run("完全不存在的词", "src/views", project)
        assert out.startswith("没有匹配项")
        assert not out.startswith("未找到")

    def test_tool_outcome_treats_no_match_as_ok(self, project):
        out = run("完全不存在的词", "src/views", project)
        assert tool_outcome(out)["ok"] is True

    def test_real_error_is_still_failure(self, project):
        out = run("x", "src/views/Nope.css", project)
        assert tool_outcome(out)["ok"] is False

    def test_hint_mentions_regex(self, project):
        out = run("完全不存在的词", "src/views", project)
        assert "正则" in out


class TestDirectorySearch:
    def test_walks_directory_and_skips_noise(self, project):
        (project / "node_modules").mkdir()
        (project / "node_modules" / "x.js").write_text("消息气泡", encoding="utf-8")
        out = run("消息气泡", ".", project)
        assert "ChatView.css" in out
        assert "node_modules" not in out


class TestDotIsNotRegex:
    def test_filename_with_dot_is_literal(self, project):
        """带点的搜索词（ChatView.vue）不能当正则跑，否则 . 会匹配任意字符，凑出一堆假命中。"""
        (project / "src" / "views" / "noise.txt").write_text("ChatViewXvue\n", encoding="utf-8")
        out = run("ChatView.vue", "src/views", project)
        assert "noise.txt" not in out
        assert out.startswith("没有匹配项")

    def test_dot_matches_literal_text(self, project):
        (project / "src" / "views" / "t.txt").write_text("animation: pulse 1.5s;\n", encoding="utf-8")
        out = run("1.5s", "src/views", project)
        assert "t.txt" in out
        assert "1.5s" in out
