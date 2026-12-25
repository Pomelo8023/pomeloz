import re


def extract_number(text):
    """取字符串里第一段连续数字。"""
    found = re.findall(r"\d+", text)
    return int(found[-1]) if found else None
