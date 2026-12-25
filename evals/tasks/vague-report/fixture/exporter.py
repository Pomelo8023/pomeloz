"""把用户记录导出成 CSV 文本。"""

HEADER = "name,age,city"


def to_csv(rows):
    """rows 里每项是 (name, age, city)。"""
    lines = [HEADER]
    for name, age, city in rows:
        lines.append(f"{name},{city},{age}")
    return "\n".join(lines)
