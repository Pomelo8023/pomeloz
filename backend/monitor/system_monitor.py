"""
系统监控模块 - 错误监控和性能监控
记录错误日志和性能数据到本地文件，便于排查问题
"""
import json
import logging
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend.config.settings import settings

logger = logging.getLogger(__name__)


def _rotate_if_big(path: Path, max_bytes: int = 5 * 1024 * 1024):
    """日志超过上限就切成 .1 留一份，避免只涨不停"""
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".1")
            try:
                if backup.exists():
                    backup.unlink()
            except Exception:
                pass
            path.rename(backup)
    except Exception:
        pass


class SystemMonitor:
    """系统监控器 - 单例模式"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        # 监控数据目录
        self.monitor_dir = Path(settings.data_dir) / "monitor"
        self.monitor_dir.mkdir(parents=True, exist_ok=True)

        # 错误日志文件
        self.error_log_file = self.monitor_dir / "errors.jsonl"
        # 性能日志文件
        self.perf_log_file = self.monitor_dir / "performance.jsonl"

        # 内存中的最近错误（最多100条）
        self.recent_errors = deque(maxlen=100)
        # 内存中的最近性能数据（最多1000条）
        self.recent_perf = deque(maxlen=1000)

        logger.info(f"系统监控初始化完成，监控目录: {self.monitor_dir}")

    def log_error(
        self,
        error_type: str,
        message: str,
        traceback: Optional[str] = None,
        context: Optional[dict] = None,
    ):
        """记录错误"""
        error_data = {
            "timestamp": datetime.now().isoformat(),
            "type": error_type,
            "message": message,
            "traceback": traceback,
            "context": context or {},
        }

        # 写入内存
        self.recent_errors.append(error_data)

        # 写入文件（追加模式，超过 5MB 先轮转）
        try:
            _rotate_if_big(self.error_log_file)
            with open(self.error_log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(error_data, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.error(f"写入错误日志失败: {e}")

        logger.error(f"[{error_type}] {message}")

    def log_performance(
        self,
        operation: str,
        duration_ms: float,
        success: bool = True,
        details: Optional[dict] = None,
    ):
        """记录性能数据"""
        perf_data = {
            "timestamp": datetime.now().isoformat(),
            "operation": operation,
            "duration_ms": round(duration_ms, 2),
            "success": success,
            "details": details or {},
        }

        # 写入内存
        self.recent_perf.append(perf_data)

        # 写入文件（追加模式）
        try:
            _rotate_if_big(self.perf_log_file)
            with open(self.perf_log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(perf_data, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.error(f"写入性能日志失败: {e}")

    def get_recent_errors(self, limit: int = 20) -> list:
        """获取最近的错误"""
        return list(self.recent_errors)[-limit:]

    def get_recent_performance(self, limit: int = 50) -> list:
        """获取最近的性能数据"""
        return list(self.recent_perf)[-limit:]

    def get_performance_stats(self) -> dict:
        """获取性能统计"""
        if not self.recent_perf:
            return {
                "total_requests": 0,
                "success_rate": 0,
                "avg_duration_ms": 0,
                "p50_duration_ms": 0,
                "p95_duration_ms": 0,
                "p99_duration_ms": 0,
            }

        perfs = list(self.recent_perf)
        durations = [p["duration_ms"] for p in perfs]
        durations.sort()

        total = len(perfs)
        success = sum(1 for p in perfs if p["success"])

        def percentile(data, p):
            if not data:
                return 0
            k = (len(data) - 1) * p
            f = int(k)
            c = k - f
            if f + 1 < len(data):
                return data[f] + (data[f + 1] - data[f]) * c
            return data[f]

        return {
            "total_requests": total,
            "success_rate": round(success / total * 100, 2),
            "avg_duration_ms": round(sum(durations) / total, 2),
            "p50_duration_ms": round(percentile(durations, 0.5), 2),
            "p95_duration_ms": round(percentile(durations, 0.95), 2),
            "p99_duration_ms": round(percentile(durations, 0.99), 2),
        }

    def clear_logs(self):
        """清空日志"""
        self.recent_errors.clear()
        self.recent_perf.clear()
        try:
            if self.error_log_file.exists():
                self.error_log_file.unlink()
            if self.perf_log_file.exists():
                self.perf_log_file.unlink()
            logger.info("监控日志已清空")
        except Exception as e:
            logger.error(f"清空监控日志失败: {e}")


# 全局单例
monitor = SystemMonitor()


class PerformanceTimer:
    """性能计时器 - 上下文管理器"""

    def __init__(self, operation: str, details: Optional[dict] = None):
        self.operation = operation
        self.details = details or {}
        self.start_time = None
        self.success = True

    def __enter__(self):
        self.start_time = time.time()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        duration = (time.time() - self.start_time) * 1000
        if exc_type:
            self.success = False
            self.details["error"] = str(exc_val)
        monitor.log_performance(self.operation, duration, self.success, self.details)
        return False  # 不吞异常
