"""
安全层 - 目录白名单底层拦截
所有文件系统操作必须经过白名单检查，不依赖 Prompt
"""
from pathlib import Path
from typing import Optional

from backend.config.settings import settings


class SafetyManager:
    """安全管理器"""

    def __init__(self):
        self.allowed_dirs: list[Path] = []
        self.project_roots: list[Path] = []
        self._load_allowed_dirs()

    def _load_allowed_dirs(self):
        """加载允许的目录列表与项目根目录白名单"""
        # 默认允许项目目录 + 用户主目录（个人电脑，自己的文件都能读写）
        self.allowed_dirs = [
            settings.projects_dir,
            Path.home().resolve(),
        ]
        extra_roots: list[Path] = []

        # 从配置文件加载
        config_file = settings.config_dir / "safety.yaml"
        if config_file.exists():
            try:
                import yaml
                with open(config_file, "r", encoding="utf-8") as f:
                    config = yaml.safe_load(f) or {}
                for d in config.get("allowed_dirs", []):
                    self.allowed_dirs.append(Path(d).expanduser().resolve())
                for d in config.get("project_roots", []):
                    extra_roots.append(Path(d).expanduser().resolve())
            except Exception:
                pass

        # 项目目录白名单：默认允许用户主目录和应用项目目录；再加上显式配置的根目录。
        # 这能挡住把 C:\Windows、C:\Program Files 等系统目录误加为项目；
        # 想用其他盘（如 D:\code）就在 safety.yaml 的 project_roots 或设置接口里加。
        roots = [Path.home().resolve(), settings.projects_dir]
        roots.extend(extra_roots)
        roots.extend(self.allowed_dirs)
        self.project_roots = self._dedupe_paths(roots)
        self.allowed_dirs = self._dedupe_paths(self.allowed_dirs)

    @staticmethod
    def _dedupe_paths(paths: list[Path]) -> list[Path]:
        seen = set()
        unique = []
        for d in paths:
            key = str(d).lower()
            if key not in seen:
                seen.add(key)
                unique.append(d)
        return unique

    def is_path_allowed(self, path: str | Path, project_path: Optional[Path] = None) -> bool:
        """检查路径是否在允许的目录内"""
        p = Path(path).expanduser().resolve()

        # 如果指定了项目路径，只允许项目路径内
        if project_path:
            project_resolved = project_path.resolve()
            try:
                p.relative_to(project_resolved)
                return True
            except ValueError:
                return False

        # 否则检查白名单
        for allowed in self.allowed_dirs:
            try:
                p.relative_to(allowed)
                return True
            except ValueError:
                continue

        return False

    def assert_path_allowed(self, path: str | Path, project_path: Optional[Path] = None):
        """断言路径允许，否则抛出异常"""
        if not self.is_path_allowed(path, project_path):
            raise PermissionError(
                f"路径 {path} 不在允许的目录内。"
                f"请在设置中添加允许的目录，或指定项目路径。"
            )

    def add_allowed_dir(self, path: str | Path):
        """添加允许的目录"""
        p = Path(path).expanduser().resolve()
        if p not in self.allowed_dirs:
            self.allowed_dirs.append(p)
            self._save_config()

    def remove_allowed_dir(self, path: str | Path):
        """移除允许的目录"""
        p = Path(path).expanduser().resolve()
        self.allowed_dirs = [d for d in self.allowed_dirs if d != p]
        self._save_config()

    def _save_config(self):
        """保存配置（同时保留自定义项目根目录）"""
        import yaml
        config_file = settings.config_dir / "safety.yaml"
        config_file.parent.mkdir(parents=True, exist_ok=True)
        # 不把默认的 home/projects_dir 写进 project_roots，避免以后用户目录变了还被旧路径绑住
        defaults = {str(Path.home().resolve()).lower(), str(Path(settings.projects_dir).resolve()).lower()}
        custom_roots = [str(d) for d in self.project_roots if str(d).lower() not in defaults]
        config = {
            "allowed_dirs": [str(d) for d in self.allowed_dirs],
            "project_roots": custom_roots,
        }
        with open(config_file, "w", encoding="utf-8") as f:
            yaml.dump(config, f, allow_unicode=True)

    def get_allowed_dirs(self) -> list[str]:
        """获取所有允许的目录"""
        return [str(d) for d in self.allowed_dirs]

    def is_project_root_allowed(self, path: str | Path) -> bool:
        """目录是否位于允许的项目根目录内。"""
        try:
            p = Path(path).expanduser().resolve()
        except Exception:
            return False
        if not p.is_absolute():
            return False
        for root in self.project_roots:
            if p == root or root in p.parents:
                return True
        return False

    def add_project_root(self, path: str | Path):
        p = Path(path).expanduser().resolve()
        if p not in self.project_roots:
            self.project_roots.append(p)
            self._save_config()

    def remove_project_root(self, path: str | Path):
        p = Path(path).expanduser().resolve()
        self.project_roots = [d for d in self.project_roots if d != p]
        self._save_config()

    def get_project_roots(self) -> list[str]:
        return [str(d) for d in self.project_roots]


# 全局单例
safety_manager = SafetyManager()
