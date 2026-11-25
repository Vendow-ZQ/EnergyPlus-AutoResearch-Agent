# EnergyPlus AutoResearch Agent

本目录是面向 EnergyPlus 实验的研究工具开发入口。研究者通过终端实验台选择建筑模型、情景和指标，Agent 在约定范围内提出设计变量，工具执行改模、仿真和评价，结果驱动下一轮。论文使用桃源与荔园研究热韧性，并观察全年能耗、供热负荷和供冷负荷。其他经过适配的模型也可以使用同一循环开展能耗或负荷研究。

| 文档 | 用途 |
|---|---|
| 本页 | 查文件结构、代码入口、依赖和产物位置 |
| [项目架构](ARCHITECTURE.md) | 查四层职责、数据接口、循环、作业状态和执行边界 |
| [分期开发 SOP](DEVELOPMENT_SOP.md) | 查开发顺序、模块交付物、测试和验收条件 |

论文研究问题、案例验收及对照实验原则见原项目的 `docs/研究总纲.md`。方案背景、框架选型和文献调研见 `docs/Agent实验框架.md`。文档中的 `models/`、`scripts/`、`Experiment/` 和 `docs/` 路径相对原项目工作区，既有仿真和历史产物通过原项目访问。[原项目仓库](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)

## 从三个仓库借鉴的目录边界

| 仓库 | 实际目录组织 | 采用到本项目的做法 |
|---|---|---|
| Pi | `packages/ai`、`agent`、`coding-agent`、`durable`、`tui` 各自成包。CLI 的核心和运行模式放在 `coding-agent/src/core` 和 `modes` | 维持模型适配、循环和界面的清楚边界，给读者一条可运行的离线示例。 [Pi 包目录](https://github.com/earendil-works/pi/tree/941d420ad29d9f14af3741735d6f776fe6986a65/packages) |
| DeepSeek Harness | `packages/core` 下分 `agent-loop`、`session`、`tools` 等，`jobs`、`plan` 等能力另列。文档分总体架构、子系统和编写指南 | 按能力分工，写清增加一个模型适配、改造操作或评价指标应改哪个模块。 [DSH 模块目录](https://github.com/deepseek-ai/deepseek-harness/tree/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages) · [架构说明](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/docs/architecture.md) |
| Codex | `codex-rs` 同时包含 `core`、`tui`、`app-server`、`app-server-protocol` 及执行模块，仓库另设 `sdk/` | CLI/TUI 共用一个 Python 应用入口，通过结构化事件展示同一批次。接口先在本机进程内使用。 [Codex Rust 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/codex-rs) · [SDK 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/sdk) |

三个项目都把循环、外部能力、用户入口和持久状态分开。Pi 主要按可复用的库分包，DSH 按可组合能力分包，Codex 进一步把产品客户端与运行协议分开。我们在一个 Python 工程内采用这些职责边界，并随着实现分期新增目录。

## 文件结构

当前原型有 7 个 Python 文件直接位于仓库根目录。下面是分包后的目标结构。已有功能随对应阶段迁入，新增模块直接放进所属子包。根目录承载文档、入口和跨模块共享的数据契约。

```text
TRA/
├── README.md、ARCHITECTURE.md、DEVELOPMENT_SOP.md
├── pyproject.toml、requirements.txt、.gitignore
├── __init__.py                      Python 包入口
├── __main__.py                       计划中的统一入口 python -m agent
├── contracts.py                     各子包共享的模型清单、契约、动作和结果
├── ui/                              从终端发起任务和展示结果
│   ├── cli.py、tui.py                命令行与终端界面
│   └── chat_session.py、loop_demo.py 聊天会话及可运行示例
├── research/                        执行和管理一个研究批次
│   ├── application.py               CLI/TUI 共用的应用入口
│   ├── loop.py、graph.py             循环节点及 LangGraph 路由
│   ├── planner.py、context.py        规划策略、观察与证据摘要
│   ├── model_client.py               LLM 调用
│   └── tools.py、store.py            工具准入、账本、预算和事件
├── energyplus/                      模型适配与执行
│   ├── catalog.py                   登记、选择和核验建筑模型版本
│   ├── model_ops.py                 对象定位、ModelPatch、回读与差异
│   ├── openstudio.py、native.py     案例构建与原生 IDF/epJSON 适配
│   └── simulation.py                跑情景、核对作业及产物
├── metrics/                         结果读取、计算与比较
│   ├── outputs.py                   SQL 和输出元数据
│   ├── resilience.py、annual.py     韧性、年能耗及冷热负荷
│   └── compare.py                   同条件差值、约束、结果摘要
├── configs/                         可版本化的实验配置
│   ├── examples/                    模拟用例、通用年度任务模板
│   └── cases/                       桃源、荔园的论文任务配置
└── tests/
    ├── test_graph.py                循环测试
    └── integration/                 历史产物、真实仿真、跨模型验收
```

平时只需按四个问题找代码：改界面去 `ui/`，改 Agent 行为去 `research/`，改物理模型和求解过程去 `energyplus/`，改指标去 `metrics/`。迁移期间现有 CLI 命令继续通过兼容入口使用。等项目需要作为独立 Python 包安装和发布时，再评估引入 `src/` 安装布局。[Python Packaging 指南](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)

## 实验工作区与版本

研究者选择一个本地工作区。下面是运行时目录，路径与 Python 源码目录独立配置。现有项目的 `models/`、`scripts/modeling/` 和 `Experiment/Baseline/` 提供原始模型与复算入口，可以由登记清单按版本引用。

```text
<workspace>/
├── models/<model_id>/<revision>/manifest.json
│                                    模型、天气、外部依赖和能力的版本登记
├── knowledge/                       可选的文献、参数来源和措施说明
└── experiments/<study_id>/
    ├── contract.json                 本次冻结的输入、情景、指标和预算
    ├── graph.sqlite3、ledger.sqlite3 检查点与领域账本
    ├── candidates/<candidate_id>/    补丁、候选模型和回读差异
    ├── runs/<job_id>/<attempt_id>/   情景与运行产物、SQL、ERR、日志
    └── reports/                      对照表、指标趋势及结论引用
```

Git 管理代码、配置模板和算法版本。模型版本由清单、内容指纹及可回读的固定输入管理。账本记录派工和指标事实。知识目录按需启用，可先保留带出处的参考文件。

## 使用入口

源码位于仓库根目录，安装后以 `agent` 为 Python 包名。首次使用在仓库根目录创建环境并安装。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
```

文本会话读取根目录的 `.env` 或环境变量，按会话 ID 在 `.sessions/` 续接。真实仿真使用原项目工作区的模型、天气及工具。

```bash
.venv/bin/python -m agent.chat_session --help
```

Agent Loop 已可用本地占位实现运行。演示的第二轮会读取第一轮观察，并在第二轮返回演示目标达成。将 `--max-rounds` 改为 `1` 可以验证轮数用尽时退出。

```bash
.venv/bin/python -m agent.cli demo --goal '验证 Agent Loop' --max-rounds 3
```

在交互终端运行 TUI 可以向已配置的模型连续发消息。按 `Enter` 发送，`Ctrl+J` 换行，`Page Up` 或 `Page Down` 浏览历史，`Esc` 退出。使用同一 `--session` 和 `--profile` 重新打开时可接着聊。`--model` 临时覆盖当前 API 配置的默认模型。

```bash
.venv/bin/python -m agent.cli tui --session thermal
```

直接在终端比较两种实现时，可用 `demo --engine python` 运行标准库版本，或用 `demo --engine langgraph` 运行图版本。

接下来先在终端接入“选建筑模型、勾选指标、确认任务草稿”。下一阶段再把草稿接到实验契约与模拟循环。实验 CLI 随后提供 `run`、`status`、`resume` 和 `cancel`。[开发 SOP](DEVELOPMENT_SOP.md)

基准模型、历史断电批次和原始输出留在原目录，配置以版本和指纹引用。每次新运行写入独立产物目录，按候选、作业和实际尝试关联。模型凭证沿用本机配置，产物与配置示例仅记录模型标识和公开运行参数。
