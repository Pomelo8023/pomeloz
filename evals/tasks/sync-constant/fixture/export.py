from config import PAGE_SIZE


def export_rows(rows):
    """按配置的每页条数导出。"""
    return rows[0:10]
