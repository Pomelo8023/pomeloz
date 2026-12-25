"""
Provider 注册表 + 任务级路由
配置驱动，零代码切换模型
"""
import os
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.llm.base import LLMClient
from backend.llm.openai_compat import OpenAICompatClient, mask_api_key
from backend.llm.resilient_client import ResilientChatClient
from backend.config.settings import settings

_KEY_SPLIT_RE = re.compile(r"[\s,;]+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+")


def clean_api_keys(values) -> list[str]:
    """把任意输入（Key 列表 / 多行文本 / 逗号分隔 / 带 Bearer 前缀）清洗成去重保序的明文 Key 列表。"""
    if values is None:
        return []
    if isinstance(values, str):
        raw_items = _KEY_SPLIT_RE.split(_BEARER_RE.sub("", values))
    elif isinstance(values, (list, tuple, set)):
        raw_items = []
        for v in values:
            if isinstance(v, str):
                raw_items.extend(_KEY_SPLIT_RE.split(_BEARER_RE.sub("", v)))
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        k = raw.strip().strip('"').strip("'")
        if k.lower().startswith("bearer "):
            k = k[7:].strip()
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(k)
    return out


def resolve_key_plan(old_pool: list[str], plan) -> list[str]:
    """把前端的 keyPlan 解析成新的密钥池。

    plan 是有序列表：字符串 = 新的明文 Key；整数 n（或 {"keep": n}）= 沿用旧池第 n 把。
    这样前端不用回传已保存 Key 的明文，也能完成「保留 / 替换 / 删除 / 新增」。
    """
    out: list[str] = []
    seen: set[str] = set()

    def _add(k: str):
        k = (k or "").strip()
        if k and k not in seen:
            seen.add(k)
            out.append(k)

    for item in (plan or []):
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            if 0 <= item < len(old_pool):
                _add(old_pool[item])
        elif isinstance(item, str):
            for k in clean_api_keys([item]):
                _add(k)
        elif isinstance(item, dict) and "keep" in item:
            try:
                idx = int(item["keep"])
            except Exception:
                continue
            if 0 <= idx < len(old_pool):
                _add(old_pool[idx])
    return out


# Agnes 网关域名换过几轮，而且国内站与国际站的 Key 不通用：
#   国内站（platform.agnes-ai.cn 注册的 Key）→ https://api.agnes-ai.cn/v1
#   国际站（agnes-ai.com 注册的 Key）→ https://apihub.agnes-ai.com/v1（国内直连常被墙）
# 旧地址 apihub.agnes-ai.cn 已不认国内站新 Key（返回 401 Invalid token，很容易被误判成 Key 填错），
# 而老配置、前端默认值和旧版设置页里还残留这些旧域名——加载配置与保存设置时统一纠正到国内站正式入口。
_AGNES_CN_BASE_URL = "https://api.agnes-ai.cn/v1"
_STALE_BASE_URLS = {
    "https://apihub.agnes-ai.com/v1": _AGNES_CN_BASE_URL,
    "http://apihub.agnes-ai.com/v1": _AGNES_CN_BASE_URL,
    "https://api.agnes-ai.com/v1": _AGNES_CN_BASE_URL,
    "http://api.agnes-ai.com/v1": _AGNES_CN_BASE_URL,
    "https://apihub.agnes-ai.cn/v1": _AGNES_CN_BASE_URL,
    "http://apihub.agnes-ai.cn/v1": _AGNES_CN_BASE_URL,
}


def _normalize_base_url(url: str) -> str:
    """把已知失效的旧域名换成当前正式入口（已是新地址的原样返回）"""
    if not url:
        return url
    return _STALE_BASE_URLS.get(url.strip().rstrip("/"), url)


class ProviderRegistry:
    """Provider 注册表"""

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path or settings.config_dir / "providers.yaml"
        # 按任务类型缓存 ResilientChatClient，避免每次请求都新建 httpx 连接
        self._resilient_cache: dict[str, ResilientChatClient] = {}
        self._config: dict = {}
        self._load_config()

    def _load_config(self):
        """加载配置文件"""
        # 如果用户配置不存在，从默认配置复制
        if not self.config_path.exists():
            default_config = Path(__file__).parent.parent / "config" / "providers.yaml"
            if default_config.exists():
                import shutil
                self.config_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(default_config, self.config_path)

        if self.config_path.exists():
            with open(self.config_path, "r", encoding="utf-8") as f:
                self._config = yaml.safe_load(f) or {}
            # 配置文件里若残留失效域名，加载时直接纠正（含内存与磁盘）
            changed = False
            for group in ("cloud_providers", "local_providers"):
                for cfg in (self._config.get(group) or {}).values():
                    base = cfg.get("base_url", "")
                    fixed = _normalize_base_url(base)
                    if fixed != base:
                        cfg["base_url"] = fixed
                        changed = True
            if changed:
                self._save_config()
        else:
            self._config = {}

    def _save_config(self):
        """保存配置文件"""
        with open(self.config_path, "w", encoding="utf-8") as f:
            yaml.dump(self._config, f, allow_unicode=True, default_flow_style=False)

    def _get_api_keys(self, provider_config: dict) -> list[str]:
        """获取密钥池（有序、去重）：api_keys 列表优先；没有则退回单个 api_key / 环境变量。

        兼容老配置只写了 api_key 的情况；环境变量 api_key_env 有值时排在最前。
        """
        pool = clean_api_keys(provider_config.get("api_keys"))
        env_var = provider_config.get("api_key_env")
        env_key = os.getenv(env_var) if env_var else ""
        merged: list[str] = []
        for k in [*clean_api_keys([env_key]), *pool, *clean_api_keys([provider_config.get("api_key")])]:
            if k and k not in merged:
                merged.append(k)
        return merged

    def _get_api_key(self, provider_config: dict) -> str:
        """获取第一把 API Key（兼容旧调用方）"""
        keys = self._get_api_keys(provider_config)
        return keys[0] if keys else ""

    def _create_client(self, name: str, config: dict) -> Optional[LLMClient]:
        """创建 LLM 客户端"""
        if not config.get("enabled", False):
            return None

        api_keys = self._get_api_keys(config)
        api_key = api_keys[0] if api_keys else ""
        # 只要密钥池里有 Key 就能建客户端（以前只看单个 api_key，只填 api_keys 会直接失效）
        if not api_key and name not in ("ollama", "ollama_vision"):
            return None

        return OpenAICompatClient(
            provider_name=name,
            base_url=config["base_url"],
            model=config["model"],
            api_key=api_key or "ollama",
            api_keys=api_keys if api_keys else None,
            max_tokens=config.get("max_tokens", 8192),
            supports_tools=config.get("supports_tools", True),
            supports_vision=config.get("supports_vision", False),
            thinking_mode=config.get("thinking_mode", False),
            rpm=config.get("rpm", 9 if name == "agnes" else 60),
        )

    def _close_resilient_cache(self):
        """关闭缓存客户端底层的 httpx 连接池，避免改配置/切换模型时连接泄漏。"""
        clients: dict[int, object] = {}
        for rc in self._resilient_cache.values():
            for c in [getattr(rc, "primary", None), *(getattr(rc, "fallbacks", None) or [])]:
                if c is not None:
                    clients[id(c)] = c
        self._resilient_cache.clear()
        if not clients:
            return
        import asyncio

        async def _close_all():
            await asyncio.gather(
                *(c.aclose() for c in clients.values() if hasattr(c, "aclose")),
                return_exceptions=True,
            )

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                asyncio.run(_close_all())
            except Exception:
                pass
        else:
            loop.create_task(_close_all())

    def _expand_fallback_names(self, provider_section: str, primary_name: str, fallback_names: list) -> list:
        """备用模型池：路由里显式写的降级链在前，同分组里其它「已启用且配了 Key」的模型自动补在后面。

        这样用户只要在设置里多启用一个可用模型，主模型被限流/Key 失效时就会自动兜底，
        不需要手改 yaml。
        """
        section = self._config.get(provider_section, {}) or {}
        names: list[str] = []
        for n in [*(fallback_names or []), *list(section.keys())]:
            if not n or n == primary_name or n in names:
                continue
            cfg = section.get(n) or {}
            if not cfg.get("enabled"):
                continue
            if n not in ("ollama", "ollama_vision") and not self._get_api_key(cfg):
                continue
            names.append(n)
        return names

    def get_resilient_client(self, task_type: str) -> Optional[ResilientChatClient]:
        """
        获取带断点续传的客户端 - 根据任务类型路由
        返回 primary + fallbacks 包装的 ResilientChatClient
        """
        # 同一任务类型复用同一个客户端，避免每条消息都开新的连接池
        if task_type in self._resilient_cache:
            return self._resilient_cache[task_type]

        mode = self._config.get("mode", "hybrid")

        # 确定使用云端还是本地
        if mode == "local":
            provider_section = "local_providers"
            primary_name = "ollama"
            fallback_names = []
        elif mode == "cloud":
            provider_section = "cloud_providers"
            route = self._config.get("routing", {}).get(task_type, {})
            primary_name = route.get("primary", "agnes")
            fallback_names = [route.get("fallback", "glm")]
        else:  # hybrid
            hybrid_rules = self._config.get("hybrid_rules", {})
            target = hybrid_rules.get(task_type, "cloud")
            if target == "local":
                provider_section = "local_providers"
                primary_name = "ollama"
                fallback_names = []
            else:
                provider_section = "cloud_providers"
                route = self._config.get("routing", {}).get(task_type, {})
                primary_name = route.get("primary", "agnes")
                fallback_names = [route.get("fallback", "glm")]

        # 创建 primary client
        primary_config = self._config.get(provider_section, {}).get(primary_name, {})
        primary = self._create_client(primary_name, primary_config)
        if not primary:
            # 如果 primary 不可用，尝试第一个 fallback
            for fb_name in fallback_names:
                fb_config = self._config.get(provider_section, {}).get(fb_name, {})
                fb = self._create_client(fb_name, fb_config)
                if fb:
                    primary = fb
                    fallback_names = [n for n in fallback_names if n != fb_name]
                    break

        if not primary:
            return None

        # 创建 fallback clients（路由显式降级链 + 同分组其它已启用的模型，自动当作备用池）
        fallback_names = self._expand_fallback_names(provider_section, primary_name, fallback_names)
        fallbacks = []
        for fb_name in fallback_names:
            fb_config = self._config.get(provider_section, {}).get(fb_name, {})
            fb = self._create_client(fb_name, fb_config)
            if fb:
                fallbacks.append(fb)

        client = ResilientChatClient(primary, fallbacks)
        self._resilient_cache[task_type] = client
        return client

    def describe_route(self, task_type: str = "code_generation", client=None) -> dict:
        """给界面看的模型路由说明（不含任何密钥）：实际主模型、降级链和选择原因。"""
        mode = self._config.get("mode", "hybrid")
        target = "cloud"
        reason = ""
        provider_section = "cloud_providers"
        if mode == "local":
            target = "local"
            provider_section = "local_providers"
            primary_name = "ollama"
            fallback_names = []
            reason = "本地模式：全部任务使用本地 Ollama"
        elif mode == "cloud":
            target = "cloud"
            route = self._config.get("routing", {}).get(task_type, {})
            primary_name = route.get("primary", "agnes")
            fallback_names = [route.get("fallback", "glm")]
            reason = f"云端模式：{task_type} 路由到 {primary_name}"
        else:
            hybrid_rules = self._config.get("hybrid_rules", {})
            target = hybrid_rules.get(task_type, "cloud")
            if target == "local":
                provider_section = "local_providers"
                primary_name = "ollama"
                fallback_names = []
                reason = f"混合模式：{task_type} 归类为本地任务"
            else:
                route = self._config.get("routing", {}).get(task_type, {})
                primary_name = route.get("primary", "agnes")
                fallback_names = [route.get("fallback", "glm")]
                reason = f"混合模式：{task_type} 归类为云端任务"
        fallback_names = self._expand_fallback_names(provider_section, primary_name, fallback_names)

        def _info(name: str) -> dict:
            cfg = self._config.get(provider_section, {}).get(name, {}) or {}
            return {"provider": name, "model": cfg.get("model", "")}

        active_primary = client.primary if client is not None and hasattr(client, "primary") else None
        active_provider = ""
        active_model = ""
        fallback_used = False
        if active_primary is not None:
            active_provider = str(getattr(active_primary, "provider_name", "") or "")
            model_val = getattr(active_primary, "model_name", "")
            if callable(model_val):
                try:
                    model_val = model_val()
                except Exception:
                    model_val = ""
            active_model = str(model_val or "")
        if client is not None and hasattr(client, "fallback_used"):
            try:
                fallback_used = bool(client.fallback_used)
            except Exception:
                fallback_used = False
            if fallback_used and hasattr(client, "active_provider_name"):
                active_provider = client.active_provider_name()
                active_model = client.active_model_name()
        primary_info = _info(active_provider or primary_name)
        if active_provider:
            primary_info["provider"] = active_provider
        if active_model:
            primary_info["model"] = active_model
        return {
            "task_type": task_type,
            "mode": mode,
            "target": target,
            "primary": primary_info,
            "fallbacks": [_info(n) for n in fallback_names],
            "reason": reason,
            "fallback_used": fallback_used,
            "manual_lock": "在「设置 → 模型」里切换当前模型即可锁定",
        }

    def update_providers(self, providers: list[dict], mode: str = "hybrid"):
        """从前端更新 Provider 配置，并立即落盘（否则重启后配置丢失）"""
        old_cloud = self._config.get("cloud_providers", {})
        current = self._config.get("routing", {}).get("code_generation", {}).get("primary", "")

        cloud = {}
        for p in providers:
            name = p.get("name", "")
            if not name:
                continue
            old = old_cloud.get(name, {}) or {}
            old_pool = self._get_api_keys(old)
            raw_key = p.get("apiKey") if p.get("apiKey") is not None else p.get("api_key")
            new_key = raw_key.strip() if isinstance(raw_key, str) else ""
            raw_base = p.get("baseUrl") if p.get("baseUrl") is not None else p.get("base_url")
            if not isinstance(raw_base, str) or not raw_base.strip():
                raw_base = old.get("base_url", "")
            incoming_base = str(raw_base or "")
            raw_model = p.get("model") if p.get("model") is not None else old.get("model", "")
            incoming_model = str(raw_model or "")

            # 密钥池合并：新前端用 keyPlan（保留旧下标 / 替换 / 删除 / 追加）；
            # 也接受直传 apiKeys 完整明文列表；都没有时按老逻辑处理单个 apiKey。
            explicit_pool = True
            if isinstance(p.get("apiKeyPlan"), list) or isinstance(p.get("keyPlan"), list):
                plan = p.get("apiKeyPlan") if isinstance(p.get("apiKeyPlan"), list) else p.get("keyPlan")
                pool = resolve_key_plan(old_pool, plan)
            elif p.get("apiKeys") is not None or p.get("api_keys") is not None:
                pool = clean_api_keys(p.get("apiKeys") if p.get("apiKeys") is not None else p.get("api_keys"))
            elif new_key:
                # 旧版设置页只有一个 Key 输入框：填了就是替换整池
                pool = [new_key]
            else:
                # 前端没传任何密钥信息：保留后端原来的池
                pool = old_pool
                explicit_pool = False

            entry = dict(old)
            entry.update({
                "base_url": _normalize_base_url(incoming_base),
                "model": incoming_model,
                "api_key": pool[0] if pool else "",
                "enabled": bool(p.get("enabled", False)),
                "supports_tools": old.get("supports_tools", True),
                "supports_vision": old.get("supports_vision", p.get("supportsVision", False)),
                "max_tokens": old.get("max_tokens", 8192),
            })
            if pool:
                entry["api_keys"] = pool
            else:
                entry.pop("api_keys", None)
            if explicit_pool:
                # 用户在设置页明确管理了密钥池：以池为准，避免环境变量里的旧 Key 抢在池前面、删不掉
                entry.pop("api_key_env", None)
            cloud[name] = entry

        # 只支持 OpenAI 兼容接口的 provider 才进 cloud_providers；ollama 这类本地地址单独归类
        local_names = {"ollama", "ollama_vision"}
        local = self._config.get("local_providers", {})
        for name in list(cloud.keys()):
            if name in local_names:
                local[name] = {**local.get(name, {}), **cloud.pop(name)}

        self._config["cloud_providers"] = cloud
        self._config["local_providers"] = local
        self._config["mode"] = mode

        # 保持当前选中的模型不变；它被禁用/删除时再退回第一个启用的
        all_providers = {**cloud, **local}
        if not (current in all_providers and all_providers[current].get("enabled")):
            current = next((n for n, c in all_providers.items() if c.get("enabled")), "")

        if current:
            for task_type in ["code_generation", "code_review", "planning", "simple_chat", "vision"]:
                self._config.setdefault("routing", {})[task_type] = {
                    "primary": current,
                    "fallback": "",
                }

        self._save_config()
        self._close_resilient_cache()

    def _key_runtime_states(self, name: str) -> dict[str, dict]:
        """从已缓存客户端里取某模型密钥池的运行状态（按 Key 明文映射，内部用，不返回给前端）。"""
        states: dict[str, dict] = {}
        for rc in list(self._resilient_cache.values()):
            clients = [getattr(rc, "primary", None), *(getattr(rc, "fallbacks", None) or [])]
            for c in clients:
                if c is None or getattr(c, "provider_name", "") != name:
                    continue
                fn = getattr(c, "key_states_by_value", None)
                if not callable(fn):
                    continue
                try:
                    for k, st in fn().items():
                        prev = states.get(k)
                        # 任一客户端显示异常就保留异常状态
                        if prev is None or (prev.get("state") == "ok" and st.get("state") != "ok"):
                            states[k] = st
                except Exception:
                    pass
        return states

    def list_providers(self) -> list[dict]:
        """列出所有 Provider 状态（含脱敏密钥池与每把 Key 的当前状态，绝不返回明文）"""
        result = []
        all_providers = {
            **self._config.get("cloud_providers", {}),
            **self._config.get("local_providers", {}),
        }
        for name, config in all_providers.items():
            pool = self._get_api_keys(config)
            runtime = self._key_runtime_states(name)
            keys_info = []
            for k in pool:
                st = runtime.get(k) or {}
                keys_info.append({
                    "masked": mask_api_key(k),
                    "state": st.get("state") or "ok",
                    "cooldown_seconds": int(st.get("cooldown_seconds") or 0),
                })
            result.append({
                "name": name,
                "model": config.get("model", ""),
                "base_url": config.get("base_url", ""),
                "enabled": config.get("enabled", False),
                "has_api_key": bool(pool),
                "key_count": len(pool),
                "keys": keys_info,
                "type": "cloud" if name in self._config.get("cloud_providers", {}) else "local",
            })
        return result

    def get_provider_config(self, name: str) -> dict:
        """返回某个 Provider 的当前配置副本（不暴露给未授权前端；仅内部用）"""
        all_providers = {
            **self._config.get("cloud_providers", {}),
            **self._config.get("local_providers", {}),
        }
        return dict(all_providers.get(name, {}))

    def self_check(self) -> dict:
        """配置自检：启动/设置页一眼看到哪些模型配置有问题，避免静默不可用。"""
        issues: list[dict] = []
        all_providers = {
            **self._config.get("cloud_providers", {}),
            **self._config.get("local_providers", {}),
        }
        local_without_key = {"ollama", "ollama_vision"}
        seen_models: dict[tuple[str, str], str] = {}
        for name, cfg in all_providers.items():
            if not cfg.get("enabled"):
                continue
            base = str(cfg.get("base_url") or "").strip()
            model = str(cfg.get("model") or "").strip()
            key = self._get_api_key(cfg)
            if name not in local_without_key and not key:
                issues.append({
                    "level": "error", "provider": name, "code": "missing_api_key",
                    "message": f"{name} 已启用但未配置 API Key",
                })
            if not base.startswith(("http://", "https://")):
                issues.append({
                    "level": "error", "provider": name, "code": "invalid_base_url",
                    "message": f"{name} 的 Base URL 不是 http/https 地址",
                })
            if not model:
                issues.append({
                    "level": "error", "provider": name, "code": "missing_model",
                    "message": f"{name} 已启用但未填写模型名",
                })
            if base and model:
                k = (base.rstrip("/"), model)
                if k in seen_models:
                    issues.append({
                        "level": "warning", "provider": name, "code": "duplicate_model",
                        "message": f"{name} 与 {seen_models[k]} 使用了相同的 Base URL 和模型",
                    })
                else:
                    seen_models[k] = name
        mode = self._config.get("mode", "hybrid")
        if mode not in ("cloud", "local", "hybrid"):
            issues.append({
                "level": "error", "provider": "", "code": "invalid_mode",
                "message": f"运行模式 {mode!r} 不合法",
            })
        primary = self._config.get("routing", {}).get("code_generation", {}).get("primary", "")
        if not primary:
            issues.append({
                "level": "error", "provider": "", "code": "no_primary",
                "message": "没有指定当前使用的模型",
            })
        else:
            pcfg = all_providers.get(primary)
            if not pcfg:
                issues.append({
                    "level": "error", "provider": primary, "code": "primary_missing",
                    "message": f"当前模型 {primary} 不在配置列表中",
                })
            elif not pcfg.get("enabled"):
                issues.append({
                    "level": "error", "provider": primary, "code": "primary_disabled",
                    "message": f"当前模型 {primary} 已被禁用",
                })
            elif primary not in local_without_key and not self._get_api_key(pcfg):
                issues.append({
                    "level": "error", "provider": primary, "code": "primary_no_key",
                    "message": f"当前模型 {primary} 缺少 API Key",
                })
        return {
            "ok": not any(i["level"] == "error" for i in issues),
            "mode": mode,
            "primary": primary,
            "issues": issues,
            "providers": self.list_providers(),
        }

    def set_default_provider(self, name: str):
        """设置默认使用的模型（所有路由都用这个）"""
        providers = self._config.get("cloud_providers", {})
        if name not in providers:
            raise ValueError(f"未知 provider: {name}")
        # 所有路由都设为这个模型
        for task_type in ["code_generation", "code_review", "planning", "simple_chat", "vision"]:
            self._config.setdefault("routing", {})[task_type] = {
                "primary": name,
                "fallback": "",
            }
        self._save_config()
        self._close_resilient_cache()

    def reload(self):
        """重新加载配置"""
        self._close_resilient_cache()
        self._load_config()


# 全局单例
registry = ProviderRegistry()
