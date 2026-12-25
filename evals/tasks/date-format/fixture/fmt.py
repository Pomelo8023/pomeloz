import re


def format_date(raw):
    """把后端时间串整理成 2026-01-02。"""
    s = str(raw).strip()
    m = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})", s)
    if not m:
        return s
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return str(y) + "/" + str(mo).zfill(2) + "/" + str(d).zfill(2)
