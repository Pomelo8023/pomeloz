"""
记忆系统 - 四层记忆
参考 deer-flow 的可插拔记忆抽象层设计
working: 当前任务工作记忆
short_term: 当前会话短期记忆
long_term: 跨会话长期记忆（用户偏好、技术栈）
project: 项目级记忆（.pomeloz/memory.md）
"""
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, asdict

from backend.config.settings import settings


@dataclass
class MemoryItem:
    """记忆条目"""
    id: str
    memory_type: str  # working | short_term | long_term | project
    content: str
    metadata: dict
    created_at: float
    updated_at: float


class MemoryStore:
    """记忆存储 - SQLite + 文件（单连接复用）"""

    def __init__(self):
        self.db_path = settings.data_dir / "memory.db"
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """获取复用的 SQLite 连接"""
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        return self._conn

    def _init_db(self):
        """初始化数据库 + 轻量迁移"""
        conn = self._get_conn()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                memory_type TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata TEXT DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                task_id TEXT
            )
        """)
        # 老库可能缺列（也可能多列），统一按 PRAGMA 补齐
        cols = {row[1] for row in conn.execute("PRAGMA table_info(memories)").fetchall()}
        if "task_id" not in cols:
            conn.execute("ALTER TABLE memories ADD COLUMN task_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_type ON memories(memory_type)")
        conn.commit()

    def add(
        self,
        content: str,
        memory_type: str = "short_term",
        metadata: Optional[dict] = None,
    ) -> MemoryItem:
        """添加记忆（自动去重）"""
        # 去重：已存在相同内容就不重复存
        existing = self.get(memory_type, limit=100)
        for item in existing:
            if item.content.strip() == content.strip():
                # 更新时间戳
                conn = self._get_conn()
                conn.execute("UPDATE memories SET updated_at = ? WHERE id = ?", (time.time(), item.id))
                conn.commit()
                return item
        item = MemoryItem(
            id=str(uuid.uuid4()),
            memory_type=memory_type,
            content=content,
            metadata=metadata or {},
            created_at=time.time(),
            updated_at=time.time(),
        )
        conn = self._get_conn()
        # 必须写全列名：真实用户的库里可能多了 task_id 等列，
        # 用 INSERT INTO memories VALUES(6个值) 会直接报 "table memories has 7 columns"，
        # 导致添加记忆 100% 失败。
        conn.execute(
            "INSERT INTO memories (id, memory_type, content, metadata, created_at, updated_at, task_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                item.id, item.memory_type, item.content, json.dumps(item.metadata),
                item.created_at, item.updated_at, item.metadata.get("task_id"),
            ),
        )
        conn.commit()
        return item

    def get(self, memory_type: str, limit: int = 20) -> list[MemoryItem]:
        """获取指定类型的记忆"""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT * FROM memories WHERE memory_type = ? ORDER BY updated_at DESC LIMIT ?",
            (memory_type, limit),
        )
        items = []
        for row in cursor.fetchall():
            items.append(MemoryItem(
                id=row[0],
                memory_type=row[1],
                content=row[2],
                metadata=json.loads(row[3]),
                created_at=row[4],
                updated_at=row[5],
            ))
        return items

    def get_all_for_prompt(self, task_id: str = "") -> str:
        """获取当前对话的记忆，格式化为 prompt 上下文"""
        if not task_id:
            return ""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT content FROM memories WHERE memory_type = 'conversation' AND json_extract(metadata, '$.task_id') = ? ORDER BY updated_at DESC LIMIT 10",
            (task_id,),
        )
        items = [row[0] for row in cursor.fetchall()]
        if not items:
            return ""
        return "## 本对话记忆\n" + "\n".join(f"- {c[:100]}" for c in items)

    def clear(self, memory_type: Optional[str] = None):
        """清除记忆"""
        conn = self._get_conn()
        if memory_type:
            conn.execute("DELETE FROM memories WHERE memory_type = ?", (memory_type,))
        else:
            conn.execute("DELETE FROM memories")
        conn.commit()


# 全局单例
memory_store = MemoryStore()
