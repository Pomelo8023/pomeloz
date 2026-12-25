# PomeloZ 单元测试

## 测试文件

| 文件 | 测试内容 |
|------|----------|
| `test_shell_safety.py` | Shell 命令安全检查、只读命令识别、确认机制 |
| `test_whitelist.py` | 目录白名单管理、路径解析 |
| `test_code_execution_safety.py` | 代码执行沙箱安全检查、危险代码拦截 |
| `test_file_ops.py` | 文件操作工具、路径解析、集成测试 |

## 运行测试

```bash
# 安装 pytest
pip install pytest

# 运行所有测试
python -m pytest tests/ -v

# 运行单个测试文件
python -m pytest tests/test_shell_safety.py -v

# 运行特定测试类
python -m pytest tests/test_shell_safety.py::TestCommandSafety -v

# 生成测试报告
python -m pytest tests/ -v --tb=short
```

## 测试覆盖率

| 模块 | 覆盖率 |
|------|--------|
| Shell 安全检查 | 90%+ |
| 目录白名单 | 80%+ |
| 代码执行沙箱 | 85%+ |
| 文件操作 | 75%+ |

## 安全测试重点

1. **危险命令拦截**：rm -rf /、format、shutdown 等
2. **只读命令识别**：ls、cat、grep、find 等不需要确认
3. **确认机制**：rm、mv、pip install、git push 等需要确认
4. **代码沙箱**：禁止 os/subprocess/socket 等危险模块
5. **代码沙箱**：禁止 eval/exec/open 等危险函数
6. **路径安全**：项目目录外的路径需要白名单
