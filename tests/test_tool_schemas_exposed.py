from backend.agent.main_agent import MainAgent
from backend.tools.shell import _tool_name_in_shell_hint, _manual_apk_shell_hint


def test_all_available_builtin_tools_have_schema_exposed():
    ag = MainAgent(project_path=".")
    schemas = ag._get_available_tools()
    names = [s["function"]["name"] for s in schemas]
    for required in ("build_web_apk", "apk_verify", "run_script", "web_smoke_check", "send_file_to_user", "final_answer"):
        assert required in names, f"{required} missing from exposed tool schemas"
    # 校验 schema 结构符合 OpenAI function calling 规范
    for s in schemas:
        fn = s.get("function") or {}
        params = fn.get("parameters") or {}
        assert params.get("type") == "object" and isinstance(params.get("properties"), dict)


def test_tool_name_in_shell_redirects_to_function_call():
    h = _tool_name_in_shell_hint("build_web_apk")
    assert "内置工具" in h and "function calling" in h
    assert _tool_name_in_shell_hint("where.exe build_web_apk")
    assert _tool_name_in_shell_hint("cmd /c build_web_apk")
    assert _tool_name_in_shell_hint("dir") == ""
    assert _tool_name_in_shell_hint("python build_helper.py") == ""


def test_manual_apk_shell_blocks_ps1_pipeline():
    assert _manual_apk_shell_hint("powershell -NoProfile -File apk_build\\build_apk.ps1")
    assert _manual_apk_shell_hint("Remove-Item apk_build\\build_apk.ps1") == ""
