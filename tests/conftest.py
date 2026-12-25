"""
pytest 配置文件：默认把后端数据/配置目录隔离到临时目录，
避免测试或 E2E 读写真实的 ~/.pomeloz/config/providers.yaml、settings.json、tasks。
"""
import os
import sys
import tempfile
from pathlib import Path

# 必须在任何 backend 模块 import 之前设置（settings 在 import 时读取环境变量）
if os.environ.get("POMELOZ_TEST_ISOLATE", "1") != "0":
    _base = Path(tempfile.mkdtemp(prefix="pomeloz_pytest_"))
    for key, sub in (
        ("POMELOZ_APP_DIR", "app"),
        ("POMELOZ_DATA_DIR", "data"),
        ("POMELOZ_PROJECTS_DIR", "projects"),
        ("POMELOZ_CONFIG_DIR", "config"),
    ):
        p = _base / sub
        p.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(p)

# 确保项目根目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))
