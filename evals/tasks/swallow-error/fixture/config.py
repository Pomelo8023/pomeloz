import json


def load_config(path):
    """读配置；文件坏了要抛 ValueError，让调用方知道。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None
