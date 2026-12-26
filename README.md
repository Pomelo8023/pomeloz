<div align="center">
  <a href="https://github.com/Pomelo8023/pomeloz/releases/latest">
    <img src="docs/showcase-hero.png" alt="PomeloZ — 手机遥控电脑上的 AI 编程助手" width="100%">
  </a>

  <h3>手机遥控电脑上的 AI 编程助手 · 说一句话，它把能装能玩的成品发到你手机</h3>

  <p>
    <a href="#-快速开始"><b>快速开始</b></a> ·
    <a href="#-成品演示一句话做出来的飞机大战"><b>成品演示</b></a> ·
    <a href="使用教程.md"><b>使用教程</b></a> ·
    <a href="#-架构总览"><b>架构</b></a> ·
    <a href="https://github.com/Pomelo8023/pomeloz/releases/latest"><b>下载 Windows 安装包</b></a>
  </p>

  <p>
    <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">
    <img src="https://img.shields.io/badge/FastAPI-005571?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
    <img src="https://img.shields.io/badge/Vue_3-4FC08D?style=flat-square&logo=vue.js&logoColor=white" alt="Vue 3">
    <img src="https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript">
    <img src="https://img.shields.io/badge/Tauri_2-24C8DB?style=flat-square&logo=tauri&logoColor=white" alt="Tauri 2">
  </p>
  <p>
    <img src="https://img.shields.io/badge/tests-pytest_545_·_Vitest_112_·_E2E_27-2EA043?style=flat-square" alt="tests">
    <img src="https://img.shields.io/badge/平台-Windows_·_Web_·_Android-555555?style=flat-square" alt="platform">
    <img src="https://img.shields.io/badge/协议-MIT-3DA639?style=flat-square" alt="MIT">
    <img src="https://img.shields.io/badge/本地优先-数据不出电脑-8AAE3C?style=flat-square" alt="local-first">
  </p>

  <sub><i>“把电脑上的 AI 装进手机里 —— 手机负责说话，电脑负责把活干完。”</i></sub>
</div>

## 🍊 这是什么

**PomeloZ** 是一个「手机遥控 + 电脑干活」的**本地优先 AI Agent 工作台**：手机只负责说话（局域网网页 / APK），重活全在电脑上真刀真枪地跑——读写文件、执行命令、联网查资料、用无头浏览器实测页面、把网页打成安卓 APK、验签，最后把**能打开的成品 / 能安装的安装包**直接发进对话。

三个和别的“AI 聊天框”不一样的取向：

| | PomeloZ 的做法 |
|---|---|
| **手机是遥控器，电脑是发动机** | 手机不跑模型、不耗电，所有工具都在你自己的电脑上执行；局域网直连，外网可选中继 |
| **Agent 有纪律，不瞎干** | 创作类任务先**寻源调研（找 2~4 个同类开源参考）→ 列任务清单**才准动手；改文件 / 跑命令过**审批门禁**；交付前**独立 Reviewer 对照参考与验收清单审代码**，没过就打回重修 |
| **交付的是成品，不是代码块** | 做完就自己测：`web_smoke_check` 无头浏览器实跑、`run_tests` 跑单测、`build_web_apk` 打包、`apk_verify` 验签；测过才 `send_file` 发到你手机，点卡片直接下载 |

## 🖼 界面一览

> 默认柚子绿主题（设置 → 外观 一键切换 5 种主题色：柚子绿 / 暖阳橙 / 海湾蓝 / 葡萄紫 / 石墨灰） · 深色 / 浅色双主题 · 桌面三栏自适应 · 顶部显示对话标题 · 输入框上方「权限模式 / 选择项目」胶囊 · 全程毛玻璃卡片

| 电脑端 · 工作台首页 | 手机端 · 一句话开干 |
| :---: | :---: |
| ![电脑端工作台](docs/screenshot-desktop-home.png) | ![手机端首页](docs/screenshot-mobile-home.png) |
| 徽标光晕 + 4 张快捷任务卡 + 当前项目条，点一下直接发任务；顶部胶囊显示当前对话标题、模型与连接状态 | 一屏放下全部快捷入口与当前项目；输入框上方「始终询问 + 选择项目」一排胶囊，设置 / 项目管理 / 导出下载在右上角菜单 |
| **电脑端 · 项目卡片** | **手机端 · 项目管理** |
| ![电脑端项目](docs/screenshot-desktop-projects.png) | ![手机端项目](docs/screenshot-mobile-projects.png) |
| 彩色首字卡片网格，当前项目主题色描边 + 徽章标出，悬停上浮，末尾带虚线添加入口 | 单列大卡片 + 一键添加 / 删除，项目路径一眼看清 |
| **电脑端 · 设置** | **手机端 · 设置** |
| ![电脑端设置](docs/screenshot-desktop-settings.png) | ![手机端设置](docs/screenshot-mobile-settings.png) |
| 分组卡片 + 圆形箭头按钮 + 主题色渐变开关；顶部「外观」分组可一键切换 5 种主题色 | 移动端同样完整：主题色色板、模型接入、密钥池管理、手机配对二维码、深色模式切换 |

<p align="center"><img src="docs/screenshot-desktop-home-light.png" alt="PomeloZ 浅色主题" width="90%"></p>
<p align="center"><sub>浅色主题 · 暖纸白底 + 柚子绿点缀（主题色同样可换），支持一键切换</sub></p>

## 🚀 它能做什么

| 场景 | 你只需要说 | PomeloZ 会怎么做 |
|---|---|---|
| **从零做小游戏 / 小工具** | “帮我做一个安卓手机玩的飞机大战，打包成 APK 发我” | `search_references` 寻源找同类开源参考（判协议 / 打分）→ 调研项目 → `update_task_plan` 列清单（写清参考与取舍）→ 写单文件 HTML → `web_smoke_check` 无头浏览器实跑（点开始、查报错、查裁切/对比度）→ `build_web_apk` 打包 → `apk_verify` 验签 → `send_file_to_user` 发文件 |
| **修 bug / 改功能** | “把 `calc.py` 的逻辑修好，再补上单测” | 读代码 → `edit_file` / `batch_edit` → `run_tests` → 附 diff 摘要与交付说明 |
| **给老项目升一版** | “给记账本加 localStorage 持久化和统计图” | `glob_files` / `search_files` / `find_symbol` 摸清结构 → 改 → `web_smoke_check` 回归 → 发新成品 |
| **查资料、看天气** | “搜一下 xxx，给我个方案” | `web_search` / `get_weather` 联网检索并附来源链接 |
| **在外面指挥电脑** | 手机用 4G 也能发指令 | 通过 `relay/` 里自带的中继服务连回家里电脑（见 [docs/relay部署.md](docs/relay部署.md)） |

内置 **28 个工具**，按职责分四层：

- **文件与代码**：`read_file` · `write_file` · `edit_file` · `batch_edit` · `glob_files` · `search_files` · `list_dir` · `find_symbol` · `read_image_text`
- **执行与验证**：`run_shell` · `run_script` · `code_execution` · `run_tests` · `run_checks`
- **Git 与协作**：`git_status` · `git_diff` · `update_task_plan` · `ask_user` · `save_note` · `init_project_context` · `final_answer`
- **交付与联网**：`web_smoke_check` · `build_web_apk` · `apk_verify` · `send_file_to_user` · `web_search` · `search_references` · `get_weather`

### 🧭 参考驱动创作：先寻源 → 列清单 → 对照验收

做游戏、应用、工具、网页这类「从零创作」任务时，PomeloZ 不会上来就凭空写，而是先站在开源项目的肩膀上：

1. **`search_references` 寻源**：按玩法/品类在 GitHub 开源仓库里找 1~6 个同类参考，本地规则打 0~100 适配分，并按协议分三档——MIT / Apache / BSD 等 ✅ 可借用代码；GPL 等 ⚠️ 只能参考思路或成品同协议开源；无协议 ❌ 只看思路、禁止复制代码；同时提示「能不能直接试玩打包」。
2. **写进任务清单**：`update_task_plan` 的 `research` 必须写清「参考来源（名字 + 链接 + 协议）/ 采纳了谁的什么优点 / 放弃了什么 / 选基座改造还是从零实现」；没寻源、`research` 为空都会被门禁打回。
3. **对照验收**：交付前 Reviewer 除了查逻辑断线、手机运行雷区，还会对照 research 检查「写明要采纳的核心体验是否落地」以及「有没有照抄参考作品的商标名 / 原版美术」，并在汇报里附上「参考与取舍」。
4. **离线可用**：搜不到或断网时工具会返回可读说明（同样算已尝试），自动降级为从零实现，不会卡死任务。

## 🎮 成品演示：一句话做出来的《飞机大战》

> 这不是手写 Demo。下面是 PomeloZ 真实跑完一次任务交出来的成品：单文件 HTML（无外部依赖）+ 已签名 APK（包内嵌同一份 HTML），由它自己声明 Verifier 逐步验收、自己无头试玩、自己打包装机。

| 电脑端无头浏览器实跑 | 安卓安装包 |
| :---: | :---: |
| <img src="docs/demo-game.gif" width="300" alt="自动试玩 GIF"> | <img src="demo/演示-战斗画面3.png" width="520" alt="战斗画面"> |

**下载即玩**

- 🌐 **网页版**：[`demo/飞机大战.html`](demo/飞机大战.html) — 下载后双击用浏览器打开即可（手机浏览器也能玩）
- 🤖 **安卓版**：[`demo/飞机大战.apk`](demo/飞机大战.apk) — 传到安卓手机安装（竖屏 WebView，包内同一份 HTML）
- 🖼 截图：[开始界面](demo/演示-开始界面.png) · [战斗画面 1](demo/演示-战斗画面1.png) · [战斗画面 2](demo/演示-战斗画面2.png) · [第 2 波](demo/演示-第2波.png) · [战斗画面 3](demo/演示-战斗画面3.png)

**它当时说的话**

> 帮我做一个安卓手机上玩的「飞机大战」射击小游戏，打包成 APK 安装包发给我，同时保留网页版 HTML。

**它自己做完的闭环**：寻源 → 列任务清单 → 写玩法（拖动控制 / 自动开火 / 4 种敌机 + Boss / 道具 / 波次 / 结算重开）→ 无头浏览器实测并截图 → 打 APK → `apk_verify` 验签 → `send_file` 交付。

## 🔁 一次任务的完整闭环

```text
① 寻源 + 调研 / 读项目 ──▶ ② update_task_plan 列任务清单 ──▶ ③ 逐项实现（改文件 / 跑命令 / 自测）
        ▲                    （写清参考来源/采纳点/放弃点）                │
        │                                                                 ▼
   Reviewer 打回 ◀── ⑤ 独立 Reviewer 对照参考与验收清单 ◀── ④ web_smoke_check · build_web_apk · apk_verify
                                    │ 通过
                                    ▼
                          ⑥ final_answer + send_file 把成品发到手机
```

| 关卡 | 把关什么 | 没过怎么办 |
|---|---|---|
| **寻源先行** | 创作类任务必须先 `search_references` 找同类开源参考（断网/无结果也算尝试），再读项目，不许张口就写 | 没寻源就列清单或写文件，工具层直接拒绝 |
| **任务清单** | 动手前 `update_task_plan` 写下 4~8 条可验收的清单，`research` 写清参考来源 / 采纳点 / 放弃点；每完成一项就勾一项 | 清单没勾完、research 为空，交付闸门不放行 |
| **审批门禁** | 始终询问 / 按需确认 / 全部允许 三档；高危操作推到手机确认卡片 | 手机不批 → 不执行 |
| **沙箱与白名单** | 只能操作授权的项目根目录；命令受白名单约束 | 越界直接拦截并告知原因 |
| **LoopGuard** | 同一动作反复失败会被终止并强制换思路 | 防死循环、防烧 token |
| **网页冒烟** | `web_smoke_check` 用 Playwright 真渲染：查控制台报错、点开始、查画面裁切、文字对比度 | 报错就改，改完再测 |
| **APK 验收** | `build_web_apk` 打包（aapt2 / javac / d8 / apksigner），`apk_verify` 核对包内 HTML 一致性 + 签名 + ZIP 结构 | 不一致就重打 |
| **独立 Reviewer** | 单独一次模型调用审查源码与验收清单，专挑“看起来对其实不对”的坑；并对照「参考与取舍」检查核心体验是否落地、有没有照抄原作品商标名/美术 | 有 blocking 问题就打回重修 |
| **交付闸门** | `final_answer` 之前核对清单项、验收结果与文件确实存在 | 缺一项都不许说“做完了” |

## 🧭 和“只会聊天的 AI”有什么不同

| 维度 | 普通聊天 AI | PomeloZ |
|---|---|---|
| 在哪干活 | 聊天窗口里给建议、贴代码块 | 在**你自己的电脑上**真改文件、真跑命令 |
| 怎么操作 | 复制 → 粘贴 → 手动调 | 手机上一句话（打字或语音），电脑自己干 |
| 怎么保证没坏 | 靠你自己试 | 无头浏览器实测 + 单测 + APK 验签，不过就打回重修 |
| 交付物 | 一段代码 | 能打开的 HTML + 能装的 APK，直接发到手机 |
| 数据在哪 | 平台云端 | `~/.pomeloz` 本地目录，本地可读；模型可换本地 Ollama 完全离线 |
| 模型 | 平台绑定 | Agnes / GLM / GLM-4V / DeepSeek / Ollama 配置驱动、可路由、断流可续传 |

## 🏗 架构总览

<p align="center"><img src="docs/architecture.png" alt="PomeloZ 架构总览" width="100%"></p>

- **手机端**：Vue 3 响应式 PWA / APK，聊天、任务进度、审批卡片、文件卡片；同 Wi-Fi 直连电脑，外网走可选的 `relay/` 中继
- **电脑端**：Tauri 2 桌面壳（托盘常驻 + 自动拉起 sidecar + 自动更新）＋ FastAPI 后端（默认 `127.0.0.1:8765`，局域网暴露 `0.0.0.0:8765`，用 `X-PomeloZ-Token` 鉴权）
- **Agent 内核**：ReAct 主循环 + 可切换 Harness + 三层断点续传（传输层补发 → 模型层续传 → 任务层 checkpoint）+ 四层记忆（SQLite `memory.db` + 项目级 Markdown）
- **工具层**：文件 / Shell / Git / 搜索 / 联网 / 浏览器冒烟 / APK 打包与验签 / 发文件
- **模型层**：OpenAI 兼容协议，Agnes、GLM、GLM-4V、DeepSeek、Ollama 配置驱动路由，429 指数退避

## ⚡ 快速开始

### 方式 A · 下载安装包（Windows，最简单）

1. 到 [Releases](https://github.com/Pomelo8023/pomeloz/releases/latest) 下载最新的 `PomeloZ_0.2.7_x64-setup.exe`（Windows x64，以 Releases 页实际文件为准），双击安装
2. 启动后右下角托盘出现小图标即成功，浏览器会自动打开 `http://localhost:8765`
3. 右上角 ⚙️ 设置 → 填入你的 API Key（Agnes / GLM / DeepSeek 任选，或 Ollama 本地模型）→ 保存
4. 手机和电脑连**同一个 Wi-Fi** → 手机浏览器打开 `http://<电脑局域网IP>:8765`（设置页有二维码可直接扫）→ 加到主屏幕，体验和 App 一样

> 详细图文步骤见 [使用教程.md](使用教程.md)。

### 方式 B · 从源码运行

环境：**Python 3.11+**、**Node 22 LTS**（≥ 22.15，Vitest 5 的 worker 需要 Node 内置 zstd）；打包 APK 另需 **JDK 21 + Android SDK**；构建桌面安装包另需 **Rust 1.70+**。

```powershell
git clone https://github.com/Pomelo8023/pomeloz.git
cd pomeloz
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
npm install
npm run build                        # 构建前端到 dist/
# 启动后端（会同时托管 dist/ 前端，手机可直接访问）
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8765
```

也可直接双击仓库根目录的 `启动PomeloZ.bat` / `start.bat`（自动拉起后端并打开浏览器）。

```powershell
npm run dev            # 前端热更新开发（http://localhost:1420）
npm run tauri:build    # 构建 Windows 安装包（.exe / .msi）
npm run tauri:android init   # 首次初始化安卓壳
npm run tauri:android build  # 构建安卓壳 APK
```

### 配置模型

设置界面可视化修改，或直接编辑 `~/.pomeloz/config/providers.yaml`：

```yaml
cloud_providers:
  agnes:
    base_url: "https://api.agnes-ai.cn/v1"  # 国内站；国际站（agnes-ai.com 的 Key）用 https://apihub.agnes-ai.com/v1
    api_key: "sk-xxx"          # 或 api_key_env: "AGNES_API_KEY"
  glm:
    api_key_env: "GLM_API_KEY"
  deepseek:
    api_key_env: "DEEPSEEK_API_KEY"
local_providers:
  ollama:
    base_url: "http://localhost:11434"
```

| Provider | 说明 |
|---|---|
| **Agnes** | 默认主力（OpenAI 兼容）。国内站 Key 配 `https://api.agnes-ai.cn/v1`，国际站 Key 配 `https://apihub.agnes-ai.com/v1`；旧地址 `apihub.agnes-ai.cn` 会自动改正 |
| **GLM / GLM-4V** | 智谱，文本 + 视觉 |
| **DeepSeek** | OpenAI 兼容 |
| **Ollama** | 本地模型，断网也能用 |

> 密钥只保存在你本机的 `~/.pomeloz/config/` 里，`.gitignore` 已排除密钥/证书/签名文件，**请勿把任何密钥提交到仓库**。

**密钥池（多 Key 轮换）**：设置页每个模型都有一个「API Key 密钥池」框，可以一次粘贴多把 Key 加入密钥池，列表里能看到每把 Key 的脱敏尾号和状态（正常 / 冷却中 / 已失效 / 待保存），也能随时编辑替换或删除。调用时多把 Key 自动轮换分摊限流；某把 401/403（失效）或 429（被限流）会自动跳过换下一把，全部都在冷却时直接按最早恢复时间暂停，不会空打请求。手工写 yaml 也可以：`api_key: "sk-第一把"` 加 `api_keys: ["sk-第一把", "sk-第二把"]`。

## 🧪 质量与测试

| 层 | 命令 | 现状 |
|---|---|---|
| 后端单测（pytest） | `pytest tests -q` | **545 passed / 1 skipped** |
| 前端单测（Vitest） | `npm test` | **112 passed**（15 个文件） |
| 端到端（Playwright） | `npm run e2e` | **27 条 E2E** |
| 类型与 Lint | `npm run typecheck` · `npm run lint` | vue-tsc 0 error |
| 持续集成 | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Windows runner：装依赖 → 构建前端 → flake8 + pytest → typecheck / Vitest / lint / build |

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q      # 后端 545 项
npm test                                            # 前端 112 项
npx playwright test                                 # E2E 27 条
```

## 📁 目录结构

```text
pomeloz/
├── backend/                  # Python FastAPI 后端
│   ├── api/                  # REST + WebSocket 接入层（审批中继、任务流）
│   ├── agent/                # ReAct 主循环 · Harness 纪律 · Reviewer · 交付闸门
│   ├── tools/                # 文件 / Shell / Git / 搜索 / 网页冒烟 / APK 打包与验签
│   ├── llm/                  # 多模型客户端 · 路由 · 断点续传
│   ├── memory/               # 四层记忆（SQLite + 项目级 Markdown）
│   ├── safety/               # 审批策略 · 沙箱 · 目录白名单
│   └── config/               # 路径与配置（~/.pomeloz）
├── src/                      # Vue 3 + TypeScript 前端（移动端优先 + 桌面自适应）
│   ├── components/ui/        # PomeloUI 组件库
│   ├── views/ · stores/ · router/
├── src-tauri/                # Tauri 2 桌面壳（托盘 + sidecar + 自动更新）
├── relay/                    # 可选 Relay 中继服务（外网访问）
├── e2e/ · tests/ · evals/    # Playwright E2E · pytest 单测 · 评测任务集
├── demo/                     # PomeloZ 真实产出的成品：《飞机大战》HTML + APK + 截图
├── docs/                     # 门面素材、架构图、中继部署文档
├── scripts/                  # 打包 / 发版 / 同步版本脚本
└── .github/workflows/ci.yml  # 持续集成
```

## 🔐 安全与隐私

- **三档审批**：`始终询问` / `按需确认` / `全部允许`，首次启动让你选安全等级；审批请求经 WebSocket 推到手机，人在外面也能批
- **目录白名单**：默认只能动你授权的项目根目录，越界操作底层拦截
- **命令沙箱**：Shell / 脚本执行受白名单与超时约束，高风险操作必须过审批
- **鉴权与传输**：接口用自定义 `X-PomeloZ-Token` 鉴权，关闭跨源 Cookie；CSP 纵深防御
- **可回滚**：任务阶段自动打快照，改坏了能回退
- **数据 100% 本地**：`~/.pomeloz/`（tasks、traces、`memory.db`、checkpoints）；用 Ollama 时模型也在本地
- **仓库干净**：发布包不含密钥、证书、签名文件（`.gitignore` 已排除 `*.keystore`、`*.jks`、`*.pem`、`*.apk`、`*.aab`、`.pomeloz-build.json` 等）

## 🧩 关于「柚」家族

PomeloZ 的前端设计语言 **PomeloUI** 继承自同作者的内容创作工作台 —— [柚创 YouChuang](https://github.com/Pomelo8023/youchuang) · [柚绘 YouHui](https://github.com/Pomelo8023/youhui) · [Pomelo 文创](https://github.com/Pomelo8023/Pomelo-wenchuang)。不同的是：它们让 AI 帮你**创作内容**，PomeloZ 让 AI **真正动手把东西做出来** —— 从写一行代码到交一个能安装的成品。

## 📄 License

[MIT](LICENSE) © 2026 Pomelo

<div align="center"><sub>如果 PomeloZ 帮到了你，欢迎点一个 ⭐ Star，或把它推荐给同样想“躺在沙发上写代码”的朋友。</sub></div>