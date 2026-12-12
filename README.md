# EnergyPlus AutoResearch Agent

面向建筑热韧性改造的 EnergyPlus 研究 Agent。Web 工作台负责设置实验与查看逐轮结果。Agent 从可执行候选中选案，程序负责修改、核对、仿真及指标计算。

## 开发进度（2026-12-12）

- **Web 研究批次。** 可选择基准模型、天气、评价热区、断电时刻和指标。支持基准复用、后台运行、停止与继续、复跑历史方案，以及逐轮查看仿真证据。
- **工程验收。** 整栋候选可按模型支持程度配置外窗 SHGC、屋面保温、高反射屋面或阳台遮阳。桃源实跑覆盖 141 扇外窗和 29 个外露屋面，荔园实跑核对了 28 个阳台遮阳面。断电评价提供 HI／SET 的分项与综合分，全年评价可核算已配置的过热、用电和冷负荷指标。
- **最新自主试跑。** 桃源批次 `20261210211839` 在同一基准下，由语言模型逐轮选择整栋外窗 SHGC 0.20、屋面保温 100 mm、SHGC 0.25、屋面保温 75 mm 和 50 mm。B518 的 24 小时断电 SET 超限度时由基准 42.72 °C·h 分别变为 17.71、28.49、23.01、30.94 和 35.36 °C·h。6 轮预算内，已保存 5 轮仿真指标，前 4 轮评价已完成，第 5 轮评价和第 6 轮尚无结论。该批次提供了在一栋楼、一个断电情景下跨轮切换措施的初步证据。

## 安装与启动

推荐用 Python 3.12 从仓库根目录安装。运行真实仿真需要兼容的 OpenStudio CLI 和本地登记的模型与天气文件。可用 `OPENSTUDIO_CLI` 指定可执行文件。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m agent web
```

打开 `http://127.0.0.1:8765`。模型放置与版本登记见[模型库说明](models/README.md)。语言模型凭证在本机 `.env` 或环境变量中配置。原始建筑模型、凭证、聊天记录和实验产物由本地工作区管理。

| 文档 | 用途 |
|---|---|
| 本页 | 查开发入口、文件落点、运行命令和产物位置 |
| [项目架构](ARCHITECTURE.md) | 模块职责、依赖方向、命名和兼容规范 |
| [开发 SOP](DEVELOPMENT_SOP.md) | 每次改动的开发流程、验收要求和研究阶段交付物 |

论文研究问题、案例验收及对照实验原则见原项目的 `docs/研究总纲.md`。方案背景、框架选型和文献调研见 `docs/Agent实验框架.md`。原项目的 `Dissertation/models/` 保存论文工程原件，Agent 自己的模型库是 [`models/`](models/README.md)。[原项目仓库](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)

## 从三个仓库借鉴的目录边界

| 仓库 | 实际目录组织 | 采用到本项目的做法 |
|---|---|---|
| Pi | `packages/ai`、`agent`、`coding-agent`、`durable`、`tui` 各自成包。CLI 的核心和运行模式放在 `coding-agent/src/core` 和 `modes` | 维持模型适配、循环和界面的清楚边界，给读者一条可运行的离线示例。 [Pi 包目录](https://github.com/earendil-works/pi/tree/941d420ad29d9f14af3741735d6f776fe6986a65/packages) |
| DeepSeek Harness | `packages/core` 下分 `agent-loop`、`session`、`tools` 等，`jobs`、`plan` 等能力另列。文档分总体架构、子系统和编写指南 | 按能力分工，写清增加一个模型适配、改造操作或评价指标应改哪个模块。 [DSH 模块目录](https://github.com/deepseek-ai/deepseek-harness/tree/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages) · [架构说明](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/docs/architecture.md) |
| Codex | `codex-rs` 同时包含 `core`、`tui`、`app-server`、`app-server-protocol` 及执行模块，仓库另设 `sdk/` | CLI/TUI 共用一个 Python 应用入口，通过结构化事件展示同一批次。接口先在本机进程内使用。 [Codex Rust 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/codex-rs) · [SDK 目录](https://github.com/openai/codex/tree/ebd0765aafa255d63ebf690ebdffe0164dc14a0c/sdk) |

三个项目都把循环、外部能力、用户入口和持久状态分开。Pi 主要按可复用的库分包，DSH 按可组合能力分包，Codex 进一步把产品客户端与运行协议分开。我们在一个 Python 工程内采用这些职责边界，并随着实现分期新增目录。

## 文件结构

源码目录负责定义 Agent 和可复用能力。下节的实验工作区保存模型版本和每次实验的实际文件。以下列出常用源码入口。

```text
EnergyPlus-AutoResearch-Agent/
├── README.md、ARCHITECTURE.md、DEVELOPMENT_SOP.md
├── pyproject.toml、requirements.txt、.gitignore
├── __init__.py、__main__.py           Python 包与 python -m agent 入口
├── ui/                              终端与 Web 入口
│   ├── cli.py、tui.py                命令分派与全屏聊天
│   ├── web.py、web_static/           本地研究工作台与断电曲线
│   └── terminal.py、markdown.py     终端绘制与 Markdown 排版
├── sessions/                        会话服务与本地存储
│   ├── service.py                    续聊与提交已完成对话轮
│   ├── store.py                      会话查找、分组、加锁、保存和删除
│   ├── transcript.py                 JSONL 读写
│   └── legacy.py                     读取和删除旧 SQLite 检查点
├── runtime/
│   └── chat.py                       模型请求、工具执行和结果回传
├── llm/
│   ├── config.py                     API 配置与模型列表
│   ├── client.py                     两种 API 的选择及调用
│   └── stream.py                     流式文本及工具请求解析
├── events.py                         运行、模型与界面共用的事件类型
├── research/                        研究批次与循环
│   ├── application.py、store.py       启动、恢复与本地账本
│   ├── outage_study.py               Web 断电批次编排与评价
│   ├── retrofit_options.py           候选清单及批次约束
│   └── contracts.py、planner.py       两轮 CLI 试点的契约与选案
├── tools/                           可调用工具的声明与入口
│   ├── registry.py                  工具注册与分派
│   ├── current_time.py              当前时间查询
│   ├── current_weather.py           当前天气查询
│   └── list_models.py、inspect_model.py、query_model_objects.py    建筑模型工具
├── prompts/
│   └── chat.md                      TUI 使用的 EnergyPlus AutoResearch System Prompt
├── energyplus/                      模型登记、措施注册、改模、回读及仿真
├── models/                          本地建筑模型库，按建筑和版本组织
├── metrics/                         SQL 读取、断电与全年指标、证据核验
├── configs/cases/                   研究案例与措施参数依据
└── tests/
    ├── test_chat_agent.py           模型协议、工具调用与流式输出测试
    ├── test_chat_commands.py        TUI 命令和会话切换测试
    ├── test_chat_transcript.py      会话存储和迁移测试
    ├── test_graph.py                研究循环测试
    ├── test_weather_tool.py         天气工具测试
    └── integration/                 显式运行的真实仿真与跨模型验收
```

TUI 通过会话服务启动聊天。会话服务分别调用运行模块和会话存储。运行模块从工具注册表取得允许调用的工具，再把工具声明传给模型客户端。`ask` 直接使用同一模型客户端完成单次请求。[模块与接口](ARCHITECTURE.md)

批次编排与账本集中在 `research/`。工具参数和入口放在 `tools/`，物理操作和回读放在 `energyplus/`，指标放在 `metrics/`。TUI 使用 `prompts/chat.md`，Web 选案和评价使用批次契约与轮次记录生成上下文。模型输入按下节登记。[开发顺序](DEVELOPMENT_SOP.md)

Web 断电批次把允许的措施、对象和参数冻结为同一张候选清单。实验记录可追溯到实际求解输入、原始 SQL 和 HI／SET 评价。桃源的验收工况、支持范围和可复跑命令见 [开发 SOP](DEVELOPMENT_SOP.md#c-最小真实闭环)。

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

## 本地建筑模型库

把文件放到 `models/<model_id>/<revision>/`，TUI 可立刻发现。单个 `.idf`、`.epJSON` 或 `.osm` 可直接放入版本目录。完整 OpenStudio 工作流用 `.osw` 作为入口，保留其种子、天气、措施及依赖。用 `manifest.json` 登记多个入口或历史求解输入。 [放置方法与清单示例](models/README.md)

| Tool | 用途 |
|---|---|
| `list_models` | 列出本地建筑、版本和入口 |
| `inspect_model` | 检查版本、对象数量、OSW 步骤、依赖及运行期、时间步长、模拟控制和输出计量。`view="both"` 可同时读源输入和归档求解输入 |
| `query_model_objects` | 按类型、名称或 ID 分页读取对象、字段、单位及可识别引用。用 `field_names` 取指定字段，用 `candidate_id` 读取当前候选，或配合 `view="solver"` 和 `run_id` 读取指定运行生成的 IDF |

在 TUI 输入「描述荔园 903 热区的求解参数并给出文件出处」即可调用。源模型和已登记的求解器输入分别使用 `source` 和 `solver`。工具只读本地文件，TUI 将查询结果返回给选中的语言模型。

### 改造策略记录

在 TUI 输入「读荔园模型，为 903 热区提出降低过热的改造策略并保存」。Agent 根据模型证据提出措施，通过 `record_retrofit_plan` 的 `save` 保存目标、对象、拟改参数、物理依据和验证方法。记录标为待验证，保存在 `workbench/_retrofit_plans/<model_id>/<revision>/<plan_id>.json`，并附所引用模型输入的文件名和 SHA-256。

另开会话也可以说「列出荔园这个版本的改造策略」或「读取方案 <plan_id>」。工具的 `list` 按模型版本列出方案 ID，`get` 读回完整记录。相同 ID 和内容可安全重试，修订内容使用新的方案 ID。

### 候选编辑与 OpenStudio 仿真

| Tool | 用途 |
|---|---|
| `create_model_candidate` | 将登记版本及其配套文件复制到 `workbench/<candidate_id>/model/`，登记基线版本和工作流入口 |
| `read_file` | 分页读取 UTF-8 文本，返回文件 SHA-256 和续读行列。用 `format="raw"` 读取可直接用于精确替换的原文 |
| `edit_file` | 原子提交候选文件中一处或多处精确替换，返回行号、变更预览和 SHA-256。支持 `expected_sha256` 校验原文版本及 `dry_run` 预览 |
| `run_terminal` | 用 `pwd`、`ls` 查看工作区，用内置 `rg` 字面搜索定位到行和列，查询可带上下文并分页 |
| `set_window_glazing` | 按候选 OSM 中的确切窗名更新单层 SimpleGlazing 的 U 值、SHGC 和可见光透射率，为目标窗单独分配构造 |
| `run_openstudio` | `version` 查看版本，`translate` 执行 Measure 并生成 `in.idf`，`run` 执行完整模拟，`status` 查询指定运行记录。指定 `wait_seconds` 时可在后台执行 |
| `run_energyplus_experiment` | `submit` 为候选和其登记基线提交后台对照仿真，`status` 按候选 ID 和实验 ID 读取状态、证据路径及可用指标 |

文件工具使用相对于仓库根目录的路径。写入范围为候选的模型文件。OpenStudio 执行使用已登记的 OSW 及其 Measure 顺序，可更换候选内的 OSM 和 EPW，也可调整已登记的分区显热或湿量容量 Measure 参数。每次运行将候选输入复制到独立的 `runs/<run_id>/`，记录实际输入、日志、退出状态和可用产物。同一候选和运行 ID 引用同一次运行。

`edit_file` 的批量替换以同一份原始文件为基准。各处原文必须唯一且互不重叠。读取与编辑通过 SHA-256 对齐；`dry_run` 返回拟修改内容，不写入候选。工具只在所有替换校验通过后写入一次。

OpenStudio 默认同步等待。传 `wait_seconds=0` 即可提交后台任务，短暂等待时可传 1–30 秒。随后用 `action="status"`、`candidate_id` 和 `run_id` 查询。退出 TUI 后，后台进程继续处理自己的输入副本，并保留日志与最终状态。

例如在 TUI 输入「复制荔园 `liyuan_20261111_131704` 为 `liyuan-humidity-check`，把 `TZ_F09_R03` 的湿量容量倍率从 6 改为 7，只转译并在新 `in.idf` 中核对」。

每条聊天消息随模型给出正文而自然结束。模型也可以继续分批查询。连续两轮只得到已有的读模结果或相同的工具错误时，Agent 会提前收尾。工具阶段默认有 180 秒时间预算，可在启动 TUI 时用正整数覆盖。

```bash
AGENT_TOOL_TIME_LIMIT_SECONDS=300 .venv/bin/python -m agent tui
```

参数相同且已成功的读模查询会引用当前消息内先前的结果。时间预算在发起模型请求和执行工具之前检查，已启动的请求按自身超时机制处理。到时或连续查询无进展后，Agent 会额外请求一次总结，说明停止原因和证据缺口。模型接口在工具执行后出错或无法给出正文时，会话会保存已有工具结果及未完成说明。

OpenStudio 默认进程超时为 600 秒，`timeout_seconds` 可随单次运行调整。使用后台模式时，聊天工具阶段时间预算和进程时限各自计时。

### 基线与候选对照实验

先创建并编辑 OSW 候选。`run_energyplus_experiment` 会从候选记录定位登记基线，在 `workbench/<candidate_id>/experiments/<experiment_id>/` 保存两份输入副本，核对天气、运行期、步长、输出设置及配套文件，再顺序执行两个 EnergyPlus 模拟。两组结束后会回读各自的 `in.idf` 核对求解设置。实验保留每组 `eplusout.end`、`eplusout.err`、`eplusout.sql` 和指纹。相同实验 ID 和设置返回已有状态，新一轮比较使用新 ID。

传 `zone` 可选算该热区的峰值、时间加权平均气温、超过阈值的小时数和度时，并返回候选减基线的差值。两份 SQL 都须包含同一时间轴上无日程过滤的 `Zone Mean Air Temperature` 分区步长数据。`threshold_c` 默认 28 °C。该指标比较两组输入设定下的模拟空气温度。

TUI 示例请求「提交 `taoyuan_b518_window_upgrade` 和它登记基线的对照实验，实验 ID 用 `b518-window-test`，热区用 `TZ_F05_B518`，过热阈值用 28 °C。」工具接受实验后，会把实验 ID 和发起会话的关联写入 `.sessions/experiment_watches/`（备用配置存到对应目录）。后台进程在保存最终结果后，通过本机管道唤醒 TUI。TUI 将完成、失败、超时或中断的摘要保存到原会话。退出 TUI 后，后台进程继续运行并保存结果。下次启动会补发，打开已有会话也会恢复旧记录中尚待结果的实验。查询中间进度仍可用 `status`。

### 两轮可恢复研究批次

从仓库根目录启动 [桃源 B518 案例](configs/cases/taoyuan_b518_glazing.json)。首轮使用契约指定的 SHGC，第二轮由当前 API 配置的语言模型根据首轮结果从剩余选项中选择。加 `--policy reference` 可使用确定性参考策略进行离线验收。案例固定 U 值、可见光透射率、天气和运行期，以超过 28 °C 的分区空气温度度时为主指标。预算为两轮，每轮一组基线和一组候选。

```bash
.venv/bin/python -m agent study start b518-pilot configs/cases/taoyuan_b518_glazing.json
.venv/bin/python -m agent study status b518-pilot
.venv/bin/python -m agent study resume b518-pilot
```

`start` 和 `resume` 默认等待并推进批次。加 `--no-wait` 在提交或发现后台作业后返回。关闭驱动进程后，已启动的仿真会继续运行。重新执行 `resume` 会读取已有作业并继续规划，`status` 只读进度。仿真失败、缺少指标或基线指标不一致时，批次保存原因并结束。模型选择请求出错时，批次暂停，可继续恢复同一批次。

`.studies/<study_id>/` 保存契约、基线快照和 `state.json` 账本。账本包含各轮的实际参数、第一轮证据引用和结果文件路径。独立候选及原始仿真产物仍保存在 `workbench/`。

### 改造模型、断电试验与年度评价

工具注册表共有 18 个入口。标准断电研究使用下列 9 个工具。时间、天气、文件操作、手动候选、单窗编辑、OpenStudio 运维和快速 A/B 共 9 个辅助入口，适用各自明确的任务。

| Tool | 用途 |
|---|---|
| `list_models`、`inspect_model`、`query_model_objects` | 识别基准的模型版本，检查场景条件，读取具体对象和字段 |
| `record_retrofit_plan` | 保存假设、主指标、验收条件及措施。可引用基准指标和上一轮评价，程序校验证据所属的基准版本 |
| `build_experiment_model` | 在独立副本上实施并核验方案。支持外窗、登记范围内的单屋面保温，以及带读取核对项的精确源文件编辑。OSW 实际转译为 IDF 验证 |
| `run_experiment_simulation` | 为登记的基线或已验证候选运行 `outage`、`normal_control` 或 `annual`。候选编号配合 `case="baseline"` 使用它冻结的原始基线 |
| `read_experiment_evidence` | 按运行定位状态、SQL 输出目录、已保存的指标或已有评价。读 A/B 单侧结果时指定 `case` |
| `compute_experiment_metrics` | 根据 SQL 和指标口径计算并保存一份带输入指纹的指标记录 |
| `evaluate_retrofit` | 核对基线身份、天气、运行设置及指标方法，再对比两组结果。仿真还在跑时用 `when_ready`，后台等待两组结束后计算、对比并通过 Hook 回传 |

先组成基准证据，再提出候选假设。基准证据包含登记模型、匹配的断电仿真记录及已计算的基准指标。找到可复用的基准时直接读取。完成候选评价后，下一轮方案引用基准指标和上一轮评价。Web 工作台在已授权轮次内自动执行这一顺序。新 Web 批次从措施注册表和模型对象清册生成整栋候选，每轮按候选 ID 选择一项。历史局部批次沿用原候选和状态。 [整栋措施与验收](DEVELOPMENT_SOP.md#整栋改造验收)

状态和指标工具统一兼容 `run_openstudio`、`run_energyplus_experiment` 和 `run_experiment_simulation` 的现存结果。OpenStudio 单次运行可查看输出并计算有完整数据的温度或年度指标。同一 A/B 实验的两侧可通过 `case` 分别读回、计算并对比。碰到重名运行时用 `source` 消除歧义。HI／SET 需要具备事件时间及审计结果的运行。旧的 `compute_experiment_metrics` 读取动作继续可用。

断电仿真使用登记 OSW。提供当地断电日期、00:00 或 12:00 起点、断电时长和求解热区名。断电时长可选 24、48、72 或 168 小时，默认 24 小时。适配器控制其支持的电负荷和制冷／除湿代理，并保留既有占用与自然通风。工具核对 14 天连续预运行、所选断电窗口和 72 小时恢复窗口，以及断电期间设施用电与制冷代理是否为零。带原生空调环路或区设备的模型需要相应的断电适配器。HI 用 32.2 °C，SET 用 30.0 °C，各算超限度时、首次超限时间、超限时长、复电后恢复时间及峰值。

年度指标使用独立的正常供电全年仿真。登记 OSW 和 EPW 要覆盖完整年度。指标包括显热与潜热供冷需求及强度、同期汇总后的峰值冷负荷、空调系统用电、整栋用电及强度、占用和卧室夜间过热时长。供冷需明确覆盖范围和代表层权重，过热需提供空气温度阈值依据。各指标注明 SQL 计量范围或缺项。事件试验使用短期天气。年度试验另选全年配置，桃源已用深圳典型气象年通过占用过热的试算。 桃源本地年度试验 `.studies/20261209233617/state.json`

例如在 TUI 输入「落实已保存的荔园 903 换玻璃方案，给候选编号并验证，再按 2023-07-26 00:00 对原模型和候选跑 24 小时断电。跑完自动计算 HI／SET 并评价」。仿真 SQL、审计、指标和评价保存在候选的 `experiments/` 目录下。

## 实验工作区与版本

正式实验计划使用单独的工作区，路径由配置指定。下面是拟采用的产物布局。正式运行前登记输入来源及指纹，并固定完整输入快照。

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

### 本地 Web 研究工作台

从仓库根目录运行 `.venv/bin/python -m agent web`，在浏览器打开 `http://127.0.0.1:8765`。`--port` 可更换端口。工作台可查看已有批次，并启动独立的断电热韧性批次。

顶部的「English」或「中文」按钮立即切换界面语言。浏览器会记住选择，保存的模型输出与研究记录保留原文。Agent 的模型请求统一要求使用英文推理并以英文输出正文、实验假设、理由和结果评价。模型服务决定是否返回推理文本或摘要。

- **批次设置**使用北京时间 `YYYYMMDDHHMMSS` 作为新批次的名称和编号。设置登记模型、天气、断电时间、评价热区和轮数。新批次可设 1–8 轮，每轮从同一基准出发，为一类符合条件的构件统一施加一项措施。当前按模型支持程度开放外窗 SHGC、屋面保温、高反射屋面或阳台遮阳，改造范围与评价热区分别确定。
- **批次管理**支持切换和永久删除，单击批次条目即可切换。页面顶部和管理窗口的「新建批次」共用同一份表单。运行中的批次在停止或结束后可删除。两次确认后删除该批次的配置、轮次记录、活动日志和冻结模型快照。模型库和独立保存的仿真证据保留。
- **断电评价**在 HI 和 SET 中任选其一。五项指标和热韧性综合指数默认全部展示，可在新建批次时选择报告中的指标卡。计算时五项指标等权，所选热区等权。以所选断电时长 \(H\)（小时）为准，依次用 \(10H\) °C·h、\(H\) h、10 °C、\(H\) h、72 h 缩放超限度时、超限时长、阈值以上峰值、距观察结束的首次超限时间差和恢复时间。未超限用 \(H\) h、未恢复用 72 h 作为计算边界，分项保留截尾标记。平均后的无量纲负担为 \(B\)，综合指数为 \(100/(1+B)\)。转换尺度与权重随批次冻结。
- **全年评价**可选完整 EPW 和累计供冷需求、同一小时峰值冷负荷、空调用电、整楼用电与强度、占用过热。全年正常供电基线与候选使用同一 EPW 和口径。供冷显热、潜热需要经核验的小时输出与覆盖说明。空调用电显示表项范围，整楼强度按 SQL 的建筑面积。过热需填写气温阈值和依据，可勾选卧室单列夜间结果，有输出时同时报告占用时段未达制冷设定小时。证据不足的分项显示不可用。
- **执行和记录**切换所查看的批次后，已启动的批次仍会运行。操作按钮首次显示「开始实验」，运行中显示「停止实验」，停止会保留已完成轮次和基线。「继续实验」接续暂停或中断的运行，也可在批次完成或停止后按剩余候选逐次追加 1–8 个新轮次。
- **准备基准**独立于实验轮次。创建后优先查找模型快照、天气、仿真条件和评价口径匹配的基准。若仅找到已核验的仿真产物，复用 SQL 补算所选指标。若无匹配产物，先准备并保存新的基准。基准就绪后可开始实验。开始前或运行暂停时，可更换该批次的选案方式。
- **实验结论**在「实验实况」右侧，窄屏时排在下方。基准就绪后可查看「初始分析」，报告下拉菜单可切换到任一已记录轮次。断电结果并列显示五项当前值及 Baseline，默认等权汇总所选热区，也可切换到单区。汇总中的 ≥ 表示含按观察窗边界纳入的截尾值。全年指标保留独立统计口径。批次结束或停止后，可复跑选中的已保存方案，生成独立轮次与证据。
- **Agent ReAct 记录**按发生顺序展示，可按轮次、活动步骤和单条事件展开。最内层提供模型输出、推理或摘要、工具调用参数与返回、仿真状态和结果分析。浏览器通过 SSE 接收活动，本地 JSONL 提供历史回放和断线续传。模型推理的可见范围由服务实际返回的内容决定。

从仓库根目录使用 `python -m agent`。`__main__.py` 将命令交给 `ui/cli.py`，`tui` 与 `ask` 共用 API 配置和模型选项。

| 子命令 | 用途 |
|---|---|
| `tui` | 打开全屏聊天，每次从新会话开始 |
| `ask` | 使用所选 API 配置发送一条消息并打印回复 |
| `study` | 启动、查看或恢复两轮 EnergyPlus 研究批次 |
| `web` | 打开本地断电研究工作台 |

示例使用仓库内已安装 Agent 依赖的 `.venv`。

```bash
.venv/bin/python -m agent tui
.venv/bin/python -m agent ask '只回复 PONG'
```

全屏界面用 `/sessions` 打开已保存的会话。两个子命令都支持 `--profile secondary` 和 `--model`。在全屏界面按 `Enter` 发送，`Ctrl+J` 换行，`Page Up` 或 `Page Down` 浏览历史，`Esc` 退出。

在全屏聊天的输入框里输入命令并按 `Enter`。这些命令在本地执行。

| 命令 | 用途 |
|---|---|
| `/new` | 开启新对话，自动生成会话 ID，在窗口顶部显示 |
| `/sessions` | 按 `↑`／`↓` 选择历史会话，按 `Enter` 进入，按 `d` 打开单条删除确认 |
| `/model` | 从本地配置选择模型，也可用 `/model <模型ID>` 指定当前 API 配置下的模型 |
| `/help` | 查看命令 |

历史会话按最近活动排序，标题取自首条用户消息，列表可读取不同 API 配置下已有的本地历史。当前模型和 API 配置显示在窗口顶部，切换模型后在当前 TUI 内继续生效，下一条消息会带上当前会话历史。模型菜单从本机环境变量或 `.env` 读取各 API 配置的默认模型。若同一配置可用多个模型，可用逗号分隔写入 `LLM_MODELS`，备用配置可写入 `LLM_SECONDARY_MODELS`。

聊天历史保存在 `.sessions/chat/`，每个会话一个 UTF-8 JSONL 文件。文件名使用会话 ID 的 SHA-256，首行记录原会话 ID 和格式版本，其后每行记录一轮用户消息和助手回复。其他 API 配置的历史位于 `.sessions/profiles/<profile>/chat/`。历史 SQLite 文件可供读取和导入，续聊时会将旧记录和新消息写入 JSONL。

在删除确认页选择「永久删除」并按 `Enter`。Agent 会移除该会话的 JSONL 与旧 SQLite 记录。如果删除的是当前会话，返回聊天界面时会显示新会话。

在 TUI 输入「现在纽约几点？」可以触发 `get_current_time`。工具读取运行机器的时钟，按请求的 IANA 时区返回日期时间，默认使用 `Asia/Shanghai`。TUI 显示模型调用的参数、工具执行和实际结果，并把这些事件与 API 公开的推理文本保存在已完成对话的 `activity` 字段。

输入「深圳现在天气怎么样？」可以触发 `get_current_weather`。工具先匹配城市和地区，再查当地时间对应的天气、气温、体感温度、湿度、降水和风速。同名城市存在歧义时，工具返回候选地区供确认。数据来自 [Open-Meteo](https://open-meteo.com/en/docs) 的当前天气接口，降水量的统计时段以返回的 `interval_seconds` 为准。

TUI 默认使用 Chat Completions。回答正文会随 API 分段返回实时显示，完成后整轮写入 JSONL。流式回复和历史回复均按当前窗口宽度渲染 Markdown，窄窗口中的表格会折行。接口提供推理文本或摘要时，界面也会实时显示。支持 Responses API 的接入地址可将对应配置的 `LLM_API_FORMAT` 或 `LLM_SECONDARY_API_FORMAT` 设为 `responses`，由客户端请求推理摘要。

模型接口的连接超时为 15 秒，连续无数据的读取超时默认 300 秒。临时网络错误、限流和服务端故障使用带随机偏移的指数退避，服务端给出短暂的 `Retry-After` 时按该时间等待。以 `LLM_STREAM_IDLE_TIMEOUT_SECONDS`、`LLM_REQUEST_MAX_RETRIES` 和 `LLM_STREAM_MAX_RETRIES` 分别覆盖读取超时、发起请求和流式中断的重试上限。两类重试默认分别为 2 次和 3 次，可用 0 关闭。其他接口配置使用各自的前缀，例如 `LLM_SECONDARY_STREAM_MAX_RETRIES`。每次重连会重新请求当前模型步骤，工具只在收到完整模型响应后调用。工作台与 TUI 会展示重连状态，已经落盘的实验基准和轮次产物可在批次恢复时继续使用。

Python `while` 和 LangGraph 循环的行为对照由 `tests/test_graph.py` 离线验证。

当前开发顺序见[开发 SOP](DEVELOPMENT_SOP.md)。

基准模型、历史断电批次和原始输出留在原目录，配置以版本和指纹引用。每次新运行写入独立产物目录，按候选、作业和实际尝试关联。模型凭证沿用本机配置，产物与配置示例仅记录模型标识和公开运行参数。
