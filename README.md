# EnergyPlus AutoResearch Agent

本目录用于开发面向 EnergyPlus 实验的研究 Agent。当前已有终端多轮对话、历史会话和模型切换，研究循环可离线测试。论文使用桃源与荔园研究热韧性，并观察全年能耗、供热负荷和供冷负荷。研究能力将在基础 Agent 完成后以工具或技能接入。

| 文档 | 用途 |
|---|---|
| 本页 | 查开发入口、文件落点、运行命令和产物位置 |
| [项目架构](ARCHITECTURE.md) | 模块职责、依赖方向、命名和兼容规范 |
| [开发 SOP](DEVELOPMENT_SOP.md) | 每次改动的开发流程、验收要求和研究阶段交付物 |

论文研究问题、案例验收及对照实验原则见原项目的 `docs/研究总纲.md`。方案背景、框架选型和文献调研见 `docs/Agent实验框架.md`。文档中的 `models/`、`scripts/`、`Experiment/` 和 `docs/` 路径相对原项目工作区，既有仿真和历史产物通过原项目访问。[原项目仓库](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)

## 从三个仓库借鉴的目录边界

| 仓库 | 实际目录组织 | 采用到本项目的做法 |
|---|---|---|
| Pi | `packages/ai`、`agent`、`coding-agent`、`durable`、`tui` 各自成包。CLI 的核心和运行模式放在 `coding-agent/src/core` 和 `modes` | 维持模型适配、循环和界面的清楚边界，给读者一条可运行的离线示例。 [Pi 包目录](https://github.com/earendil-works/pi/tree/941d420ad29d9f14af3741735d6f776fe6986a65/packages) |
| DeepSeek Harness | `packages/core` 下分 `agent-loop`、`session`、`tools` 等，`jobs`、`plan` 等能力另列。文档分总体架构、子系统和编写指南 | 按能力分工，写清增加一个模型适配、改造操作或评价指标应改哪个模块。 [DSH 模块目录](https://github.com/deepseek-ai/deepseek-harness/tree/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages) · [架构说明](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/docs/architecture.md) |
| Codex | `codex-rs` 同时包含 `core`、`tui`、`app-server`、`app-server-protocol` 及执行模块，仓库另设 `sdk/` | CLI/TUI 共用一个 Python 应用入口，通过结构化事件展示同一批次。接口先在本机进程内使用。 [Codex Rust 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/codex-rs) · [SDK 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/sdk) |

三个项目都把循环、外部能力、用户入口和持久状态分开。Pi 主要按可复用的库分包，DSH 按可组合能力分包，Codex 进一步把产品客户端与运行协议分开。我们在一个 Python 工程内采用这些职责边界，并随着实现分期新增目录。

## 文件结构

源码目录负责定义 Agent 和可复用能力。下节的实验工作区保存模型版本和每次实验的实际文件。下面是源码的实际目录，标记为待开发的能力按 SOP 接入。

```text
TRA/
├── README.md、ARCHITECTURE.md、DEVELOPMENT_SOP.md
├── pyproject.toml、requirements.txt、.gitignore
├── __init__.py、__main__.py           Python 包与 python -m agent 入口
├── ui/                              终端入口和展示
│   ├── cli.py、tui.py                命令分派与全屏聊天
│   └── terminal.py                   终端绘制及选择菜单
├── sessions/                        会话服务与本地存储
│   ├── service.py                    续聊与提交已完成对话轮
│   ├── store.py                      会话查找、分组、加锁和保存
│   ├── transcript.py                 JSONL 读写
│   └── legacy.py                     只读兼容旧 SQLite 检查点
├── runtime/
│   └── chat.py                       模型请求、工具执行和结果回传
├── llm/
│   ├── config.py                     API 配置与模型列表
│   ├── client.py                     两种 API 的选择及调用
│   └── stream.py                     流式文本及工具请求解析
├── events.py                         运行、模型与界面共用的事件类型
├── research/                        离线研究循环
│   └── loop.py、graph.py             规划、试验、观察及 LangGraph 路由
├── tools/                           可调用工具的声明与入口
│   ├── registry.py                  工具注册与分派
│   ├── current_time.py              当前时间查询
│   └── current_weather.py           当前天气查询
├── prompts/
│   └── chat.md                      当前聊天的 System Prompt
├── skills/                          按能力放 <skill_id>/SKILL.md，待接入
├── energyplus/                      模型登记、改模与仿真，待开发
├── metrics/                         结果读取、计算与比较，待开发
├── configs/
│   ├── examples/                    演示用例，待添加
│   └── cases/                       案例配置，待添加
└── tests/
    ├── test_chat_agent.py           模型协议、工具调用与流式输出测试
    ├── test_chat_commands.py        TUI 命令和会话切换测试
    ├── test_chat_transcript.py      会话存储和迁移测试
    ├── test_graph.py                研究循环测试
    ├── test_weather_tool.py         天气工具测试
    └── integration/                 真实仿真和跨模型验收，待开发
```

TUI 通过会话服务启动聊天。会话服务分别调用运行模块和会话存储。运行模块从工具注册表取得允许调用的工具，再把工具声明传给模型客户端。`ask` 直接使用同一模型客户端完成单次请求。[模块与接口](ARCHITECTURE.md)

共享任务类型拟放 `contracts.py`，研究应用入口、规划和账本拟放 `research/`。新工具的参数定义和对 Agent 的入口放 `tools/`，物理操作放 `energyplus/`，指标计算放 `metrics/`。研究用 System Prompt 计划放 `prompts/research.md`，案例配置模板放 `configs/cases/`，实际模型输入按下节登记。[开发顺序](DEVELOPMENT_SOP.md)

## 开发入口

定位改动时先查上面的文件结构。模块依赖和命名以 [Architecture](ARCHITECTURE.md#依赖边界) 为准，提交前按 [SOP](DEVELOPMENT_SOP.md#开发与验收流程) 验收。新增、移动或改名后，同步更新 import、测试和受影响的文档入口。

| 要改什么 | 从哪里开始 |
|---|---|
| 改终端交互或菜单 | `ui/`。界面通过已有服务读取会话、切换模型和发送消息 |
| 改续聊、导入或历史文件 | `sessions/`。服务、存储、JSONL 和旧格式兼容各有对应文件 |
| 改对话的工具调用顺序或进度 | `runtime/chat.py`。共用事件类型定义在 `events.py` |
| 接模型或改 API 协议 | `llm/`。`tui` 和 `ask` 共用模型配置与客户端 |
| 加工具、Prompt 或 Skill | 工具放 `tools/<能力>.py` 并在 `registry.py` 注册。系统 Prompt 放 `prompts/`。Skill 目录使用 `skills/<skill_id>/SKILL.md` |
| 改实验编排、建模、评价或案例模板 | 分别在 `research/`、`energyplus/`、`metrics/`、`configs/cases/` 开发 |

从仓库根目录运行日常离线回归。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

本机凭证使用 `.env`，聊天记录使用 `.sessions/`。配置模板只填写公开参数和模型版本引用，实验产物按下节放到实验工作区。

## 实验工作区与版本

研究者选择一个实验工作区，路径由配置指定，可放在仓库旁边，也可放在仓库内被 Git 忽略的目录。下面是拟采用的产物布局。Agent 首次接入现有 Dissertation 的模型与历史产物时，登记来源及指纹，正式运行前固定完整输入快照。

```text
<workspace>/
├── models/<model_id>/<revision>/
│   ├── manifest.json                固定版本、入口、依赖与文件指纹
│   └── inputs/                      基准 OSM/OSW 或 IDF/epJSON、参数、EPW、Measures 等
├── knowledge/                       可选的文献、参数来源和措施说明
└── experiments/<study_id>/
    ├── contract.json                 固定基准版本、情景、指标、允许措施及预算
    ├── graph.sqlite3、ledger.sqlite3 检查点与领域账本
    ├── rounds/<round_id>/            实际模型请求、工具调用、反馈及结果引用
    ├── candidates/<candidate_id>/
    │   ├── candidate.json           引用基准、父候选、构建器与模型产物
    │   ├── patch.json                相对固定基准解析后的完整改造操作集
    │   ├── actual_diff.json          回读核对出的实际变化
    │   └── model/                    构建后的候选 OSM 或原生 IDF/epJSON
    ├── runs/<job_id>/<attempt_id>/
    │   ├── run.json                  候选、情景、实际输入与运行状态
    │   ├── workflow.osw、out.osw   OpenStudio 的运行输入与终态文件，按实际产物登记
    │   └── simulation/              最终求解输入、SQL、ERR、日志等
    ├── evaluations/<evaluation_id>/  指标结果、评价版本和来源引用
    └── reports/                      对照表、指标趋势及结论引用
```

Git 管理代码、Prompt、Skill、配置模板和算法版本。模型版本由清单、文件指纹及可回读的固定输入管理。候选按基准和补丁定义，模型升版、重跑仿真与重算指标各有独立记录。大体积模型与运行文件留在可备份的工作区，账本通过 ID、路径和哈希关联。[版本与证据规则](ARCHITECTURE.md)

一个作业覆盖一个候选在契约规定情景下的整套实验。每个 `attempt_id` 对应其中一个情景的一次实际启动，重试创建新的尝试。基准也以空补丁候选执行相同情景并评价。目录层级用于归档，候选、作业和评价的关联以账本中的明确引用为准。

## 使用入口

在仓库根目录安装项目，随后使用 `python -m agent`。`__main__.py` 将命令交给 `ui/cli.py`，两个子命令共用 API 配置和模型选项。

| 子命令 | 用途 |
|---|---|
| `tui` | 打开全屏聊天，每次从新会话开始 |
| `ask` | 使用所选 API 配置发送一条消息并打印回复 |

首次使用时创建 Python 3.12 环境并安装项目。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
```

```bash
.venv/bin/python -m agent tui
.venv/bin/python -m agent ask '只回复 PONG'
```

全屏界面用 `/sessions` 打开已保存的会话。两个子命令都支持 `--profile secondary` 和 `--model`。在全屏界面按 `Enter` 发送，`Ctrl+J` 换行，`Page Up` 或 `Page Down` 浏览历史，`Esc` 退出。

在全屏聊天的输入框里输入命令并按 `Enter`。这些命令在本地执行。

| 命令 | 用途 |
|---|---|
| `/new` | 开启新对话，自动生成会话 ID，在窗口顶部显示 |
| `/sessions` | 查看已保存的历史会话，按 `↑`／`↓` 选择，按 `Enter` 进入 |
| `/model` | 从本地配置选择模型，也可用 `/model <模型ID>` 指定当前 API 配置下的模型 |
| `/help` | 查看命令 |

历史会话按最近活动排序，标题取自首条用户消息，列表可读取不同 API 配置下已有的本地历史。当前模型和 API 配置显示在窗口顶部，切换模型后在当前 TUI 内继续生效，下一条消息会带上当前会话历史。模型菜单从本机环境变量或 `.env` 读取各 API 配置的默认模型。若同一配置可用多个模型，可用逗号分隔写入 `LLM_MODELS`，备用配置可写入 `LLM_SECONDARY_MODELS`。

聊天历史保存在 `.sessions/chat/`，每个会话一个 UTF-8 JSONL 文件。文件名使用会话 ID 的 SHA-256，首行记录原会话 ID 和格式版本，其后每行记录一轮用户消息和助手回复。其他 API 配置的历史位于 `.sessions/profiles/<profile>/chat/`。历史 SQLite 文件可供读取和导入，续聊时会将旧记录和新消息写入 JSONL。

在 TUI 输入「现在纽约几点？」可以触发 `get_current_time`。工具读取运行机器的时钟，按请求的 IANA 时区返回日期时间，默认使用 `Asia/Shanghai`。TUI 显示模型调用的参数、工具执行和实际结果，并把这些事件与 API 公开的推理文本保存在已完成对话的 `activity` 字段。

输入「深圳现在天气怎么样？」可以触发 `get_current_weather`。工具先匹配城市和地区，再查当地时间对应的天气、气温、体感温度、湿度、降水和风速。同名城市存在歧义时，工具返回候选地区供确认。数据来自 [Open-Meteo](https://open-meteo.com/en/docs) 的当前天气接口，降水量的统计时段以返回的 `interval_seconds` 为准。

TUI 默认使用 Chat Completions。回答正文会随 API 分段返回实时显示，完成后整轮写入 JSONL。接口提供推理文本或摘要时，界面也会实时显示。支持 Responses API 的接入地址可将对应配置的 `LLM_API_FORMAT` 或 `LLM_SECONDARY_API_FORMAT` 设为 `responses`，由客户端请求推理摘要。

Python `while` 和 LangGraph 循环的行为对照由 `tests/test_graph.py` 离线验证。

当前开发顺序见[开发 SOP](DEVELOPMENT_SOP.md)。

基准模型、历史断电批次和原始输出留在原目录，配置以版本和指纹引用。每次新运行写入独立产物目录，按候选、作业和实际尝试关联。模型凭证沿用本机配置，产物与配置示例仅记录模型标识和公开运行参数。
