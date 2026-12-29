# EnergyPlus AutoResearch Agent 项目架构

## 1. 系统边界

论文《面向建筑热韧性提升的大语言模型智能体自主实验方法研究》对应三个相互依赖的研究循环。论文架构图与验收标准见[研究架构](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent/blob/main/docs/Agent实验框架.md)。本文件按代码说明边界。

| 研究循环 | 已接通的调用链 | 尚缺的连接 |
|---|---|---|
| RQ1 自主实验执行 | `design_space.discover` → 冻结候选 → `OutageDriver.build_round_model` 调用 `build_experiment_model` → 后台断电求解与 SET 审计 | 多措施共享构造的联合编辑与全模型核验 |
| RQ2 自主实验设计 | 授权假设、多批多轮契约、离散选点、逐轮反馈和独立执行 | 多措施联合编译、高维代理模型验证、等预算在线对照 |
| RQ3 自主研究能力改进 | `memory` 显式导入、`transfer_policy` 专项试验和 `policy_benchmark` 离线回放 | 策略版本登记、未见任务盲测和晋级回滚 |

### 三层框架与迁移边界

工作台以一项可以反复修订的研究为入口。研究者给出问题、工况、授权与资源上限。系统分别保存研究计划和实验设计，供研究者查看、下游程序解析。研究者确认执行后，数值算法在同一批次内自适应选点。完成后的解释与局限可供下一版计划参考。是否修改研究问题由用户发起。

```mermaid
flowchart TD
    UI["研究计划 → 实验设计 → 实验执行"] -->|提交动作或查询版本| API["ui/web.py · HTTP 接口"]
    API --> WF["workflow.py · 基准匹配后的任务与版本管理"]
    WF --> P["L3 · planning.py"]
    P -->|agenda.json| O["L2 · design.py"]
    O -->|program.json| C["campaign.py · 校验、启动、结算"]
    C --> B["每批一个 ExperimentOrchestrator"]
    B -->|锁定本轮 RunSpec| E["L1 · 并行执行器"]
    E --> S["OpenStudio 或 IDF 改模 → EnergyPlus → 独立 SET 审计"]
    S -->|RunReceipt| B
    B -->|整轮核验后选下一组参数| B
    B --> L["会话账本与核验产物"]
    L --> M["memory.py · 生成有来源的总结"]
    M -->|重做计划或设计时按权限读取| C
    C -->|限定范围的历史摘要| P
    C -->|限定范围的历史摘要| O
    C --> A["events.jsonl · 进度与计量事件"]
    A -->|SSE| UI
    A --> T["meter.py · 时间与用量"]
    T --> H["hierarchy.py · 构建研究树"]
    M --> H
    L --> H
    H --> V["研究记忆与资源消耗"]
```

### 研究决策与执行权限

| 决策 | 可变部分 | 程序核验与约束 |
|---|---|---|
| [L3 研究计划](research/autoresearch/planning.py) | 模型读取实投 IDF 的几何与构造摘要、各热区五项 SET 指标、综合分、获准措施及可比记忆，调用 `save_research_agenda`，形成排序假设、预期、否证条件和下一步 | 用户给目标、模型、情景、评价范围与授权。核对基准指标原件，拒绝未授权因素。下一项研究由用户发起 |
| [L2 实验设计](research/autoresearch/design.py) | 模型调用 `design_experiments` 为各批绑定假设、子空间、方法及预算内的轮次与方案数。消融补对照，LHS 分层，贝叶斯优化按高斯过程置信上界选点，束搜索扩展高分近邻 | 工具从冻结档位中选参数。先预览并核对首轮，再按整轮观测自动选点。后续轮次不再请求模型。未核验项使本批停止，其他批独立结算 |
| [L1 实验执行](research/autoresearch/executor.py) | 按冻结方案调用 IDF 或 OpenStudio 工具，独立目录实算 | 无假设和历史成绩输入。不得自行增减参数或换方案。回传核验结果，失败不计为零分 |

**工具调用边界。** 在线模式下模型以结构化工具参数提交研究计划、设计策略。L2 的 Python 工具负责计算具体选点。批内后续轮次不请求 LLM 逐案选点。批次和版本完成后可以有额外的总结请求。固定规则模式走相同的契约与执行路径。模型请求或契约校验失败时，计划或设计保留错误，不能自动转为本地方案。总结失败时可以保存标明来源的本地统计，不改变求解结果。

**版本、基准与文件。** 基准 `study` 是一份可复用的冻结环境，包含模型、天气、断电、评价热区和候选集。研究名仅供显示。新研究用 `family` 隔离历史，重做计划会产生新的 `plan_id`，同一计划重做设计保留 `plan_id`。首版计划与首次设计可以共用版本目录。重做或重跑创建新版本，用 `parent` 追溯来源。不得以名称、日期或前端版本序号关联证据。

| 数据位置 | 写入与读取 |
|---|---|
| `workbench/autoresearch/<study>/campaigns/<id>/research.json`、`stage.json` | [workflow.py](research/autoresearch/workflow.py) 保留身份、请求、阶段状态和失败原因。准备基准和生成计划可由一次请求串联 |
| 同目录 `agenda.json` | 目标、研究条件、候选授权、指标、假设、预期与可用历史。设计前重新检查冻结契约与实投模型 |
| 同目录 `program.json` | 计划指纹、各批假设和策略、精度、种子、上限、首轮方案与独立会话号。执行前核对程序指纹、计划指纹、首轮和预算 |
| `workbench/autoresearch/<study>/<session>/ledger/round-<n>/` | `intent.json`、`plan.json`、运行回执和 `evidence.json` 按轮保留。方案行 D01 等在轮内编号，回执以会话和运行 ID 定位 |
| 版本目录的 `memory/` 与 `events.jsonl` | [memory.py](research/autoresearch/memory.py) 存带证据签名的批次及版本总结。[activity.py](research/autoresearch/activity.py) 追加事件，供进度展示和资源计量。事件与文字解释不能代替回执 |

**并发与记忆。** 按 `⌊Worker 总上限 / 并行批数⌋` 静态分配每批并发，余量不派工。只有同批同档位、整轮已结算且四项通过核验时才计算评分交互。重做时优先查父版本，最多读取三项同研究、同基准契约、授权范围相容的已完成版本，每项至多 32 条核验观察。未完成的父版本可作为假设来源，重跑不增加独立观测。离散 GP-UCB 使用归一化档位序号，不能据此假定各类材料间有连续的物理距离。

### 独立研究循环与复用模块

[run_research](research/autoresearch/__init__.py) 由 Python 或 Web 的固定规划任务调用，整轮结算后才允许下一次决策。单项实验、全网格矩阵和跨批对照各自保留独立入口。一个会话只绑定一份冻结协议、一个策略组和一种精度。独立会话之间不自动导入记忆或物理缓存。

| 层 | 已实现接口 | 状态和可替换部分 |
|---|---|---|
| L3 [ResearchPlanner](research/autoresearch/planner.py) | `decide(PlannerContext) → ResearchIntent 或 Stop` | 读取目标、作用域、因素名、余量及允许揭示的轮次。只提交问题、证据需求、局限、下一步、因素范围和额度。内置 `FixedPlanner` 作预设计划对照。旧 [planner.py](research/planner.py) 仍处理玻璃变体 |
| L2 [ExperimentOrchestrator](research/autoresearch/orchestrator.py) | `conduct(intent) → RoundEvidence` | 注入 `design(intent, DesignState) → DesignBatch`。选点可读已尝试组合与核验成绩。支持显式行和 `DesignBatch.from_doe`，后者核对路由，带来源的提案还要匹配批号与契约指纹。只派工传入的行，必要基准和对照由设计策略显式安排 |
| L1 [ExperimentExecutor](research/autoresearch/executor.py) | `execute(RunSpec) → RunReceipt` | 每次仅处理一个方案，空集代表原状。输入不含假设。核对回执身份，坏回执和异常都作为失败。线程并发时需保证执行器可重入。原生适配器对接独立 EnergyPlus 子进程 |

**依赖边界。** [契约](research/autoresearch/contracts.py)使用冻结记录和元组。[装配入口](research/autoresearch/native.py)经 `physics_matrix.native_context` 核验 Web 基准，只向 L1 注入选定候选和计算函数。整栋窗与屋面支持 1 或 10 分钟 IDF 求解。其他已授权单因素走 [OpenStudio 单项执行](research/autoresearch/single.py)，限原步长，校验提交的 IDF 与物理响应。原状按同精度对照规则处理。

**L1 验收。** 改造行必须实际求解。新设计若与已准备基准的原步长一致，可显式绑定 `control_ref`。原状行校验身份与输入指纹，从基准 SQL 复算指标并核对审计，保留来源、`cache_hit=true` 和 `solver_s=0`。原状占一个设计行，物理求解数不增加。旧契约和显式重跑中没有此引用时仍求解原状。回执核对方案、步长和求解前后的 IDF 指纹。原步长原状还需与准备基准的 IDF、审计、诊断及指标相符。新工作台的 R7 和荔园 R4 采用原生 10 分钟气象和热区步长，原状保留原 IDF。历史 1 分钟基准转 10 分钟筛选时单独求解原状。若该转换中的内阳台模型原 IDF 留空预热上限，所有设计统一提高到 100 天，保留原收敛容差、EMS 和正式运行期。显式上限及 1 分钟模型不改。仍有严重错误的输出一律拒收。

**账本与上下文。** 新会话使用独立目录，拒绝覆盖。原生运行写入 `workbench/autoresearch/<批号>/<会话>/`。每行核验摘要在 `artifacts/`，原生 IDF 求解目录也留在此处。OpenStudio 单项求解目录由摘要的 `folder` 指向。`ledger/` 中的 `protocol.json` 保存范围、候选、预算与并发，`research.json` 保存研究目标和反馈设置。独立规划循环另存可见上下文。各轮先存意图和锁定计划，随后按完成顺序落回执，整轮结束后按设计顺序生成 `evidence.json`。仅合格观测进入下一轮。失败详情、日志与原始路径不传入 Planner。独立规划循环启用 `masked` 还会隐藏选点、成绩和失败 ID，中层仍读真实观测。此处是对象接口隔离，尚无不可信插件沙箱或完整盲测验收。

**计量与停止。** 每个锁定行预留一个名额，失败、取消同样占用。超额、越权、冲突、重复或无效引用会整轮拒绝，消耗一次决策机会，不扣求解名额。首版按同一精度去重，禁止隐式重试。名额数不等于真实启动数。规划器停止、预算耗尽、取消或决策次数达到上限均结束。首版账本用于复查，尚无崩溃续跑、跨批学习或自动策略晋级。

**迁移验收清单（含待办）。**

1. 固定 L1 单元测试。冻结候选含 A₁、A₂、B₁、B₂，只请求 A₁B₂ 和 A₂B₁ 时，按显式行执行且只返回两项。现有 `matrix` 加入基准并展开两轴会得到九项，继续保留给全因子专用入口。稀疏结果禁止直接传给假定对照齐全的 `factorial`。四格缺失时返回所缺角色，不能补零。
2. 固定 L2 的设计与执行边界。按设计 ID 的固定顺序锁定任务，原子预留额度，先落盘再启动。每次尝试单独标识。超时、取消、求解错误、审计不通过均有独立回执。已成功的同一尝试重复到达只结算一次。恢复时核实输入、天气、求解器、输出和在途作业，失联任务先对账。预算不足拒绝整套必要对照。纯 SQL 复算另记，不派发求解。
3. 测试并行等价。相同输入、精度与种子用一个和多个进程分别运行，故意乱序完成并注入一次失败。检查无漏项、无超支、无跨组读取、合格结果在预设容差内相同。整轮终态后按设计 ID 一次释放证据并更新策略，避免快任务改变同轮其余选点。独立记录并发上限和设计批量。
4. 验证 L3 的在线决策。已有本地规则与模拟工具调用测试，仍需实测所选 LLM。锁定相同研究意图、历史与随机种子应复现设计表。给定相反证据，审查下一轮选择是否符合预登记的转向条件。协议外问题返回不可检验原因。无新信息时限制重复提案，耗尽调用上限后明确停机。

使用同一份[论文侧记录定义](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent/blob/main/docs/Agent实验框架.md)。在正式比较中固定评价器与执行器。研究策略只能在开发批提出新版本。

### 当前入口

系统目标是支持多种 **EnergyPlus 模型与研究任务**。通用核心管理模型登记、实验契约、规划、改模、仿真、评价和逐轮记录。模型适配器提供特定输入格式和对象的操作能力，任务配置指定研究问题、情景和指标。论文实例使用桃源与荔园模型，评价热韧性、全年能耗与冷热负荷。首个闭环试点使用桃源 B518。Web 研究批次以结构化候选运行已登记的多类措施，验收记录见开发 SOP。历史单项实验由 `research/outage_study.py` 的 Python 驱动推进，批次状态、事件和仿真回执保存在本地。`research/graph.py` 保留 LangGraph 编排原型。

单项实验运行于一台机器，每批次一个 Agent、最多一个未结算作业。三层研究的一个后台作业支持批次并行和轮内并行，同一批按轮串行。研究者可以直接选择建筑模型，也可以让 Agent 根据任务比较已登记模型的覆盖范围和缺项。研究者确认实际采用的基准和契约后启动批次。

```text
研究者提供实验契约
  → 读取基准、既有结果和剩余额度
  → LLM 提出行动
  → 领域服务校验提案、登记假设并派工
  → 构建与回读候选 → 运行固定情景 → 计算指标
  → 登记证据与结算额度
  → 更新观察并继续，或记录终止原因并报告
```

## 2. 代码与依赖

### 依赖边界

以下路径相对 Agent 仓库根目录。跨模块通过已有入口调用，禁止循环依赖。调整一级目录或依赖方向时，同一改动须更新本节、调用方和测试。

| 模块 | 允许的依赖与职责 |
|---|---|
| `ui/` | 通过 `sessions/` 发送消息、读取和删除会话，通过 `llm/config.py` 读取模型选项。`ask` 直接调用 `llm/client.py`。界面根据共用事件展示结果，存储、工具执行和协议解析由各自的模块负责 |
| `sessions/` | `service.py` 调用 `runtime/` 和 `store.py`。`store.py` 管理会话位置和锁，调用 `transcript.py` 读写 JSONL，并用 `legacy.py` 读取和删除旧格式记录。会话分组复用 `llm/config.py` 的配置名校验 |
| `runtime/` | 调用 `llm/` 与 `tools/`，决定每次请求可用的工具，执行调用并把结果交回模型。运行事件经回调交给上层 |
| `llm/` | 依赖共用事件类型及本包配置，接收调用方传入的消息和工具声明。协议差异和工具结果消息格式都在本包处理 |
| `tools/` | `registry.py` 注册并分派已声明的工具。领域工具经明确接口调用领域服务，物理约束和指标计算归各自领域模块 |
| `research/` | 实验目标、轮次、预算、证据和作业状态归研究层。研究层可调用模型客户端、工具或领域服务，终端只消费研究入口和事件 |
| `energyplus/measures.py` 与各措施模块 | 注册措施的适用性、参数、建模、回读及物理输出。共用外墙和屋面构造操作放在 `envelope.py`，日程回读放在 `schedule_readback.py` |
| `energyplus/run_results.py` | 把单次 OpenStudio、快速 A/B 和场景仿真归一为同一种运行记录，提供参数证据、工况、输出路径及身份。现有结果原位兼容 |
| `metrics/` | 通过运行记录读取完成的求解产物。计算、指标存档和策略比较拆为各自模块；在证据缺失时报告对应指标的限制 |
| `events.py` | 共用事件定义和追加规则。上层用事件传递进度、推理、正文增量和工具结果，事件模块不导入业务包 |

### 命名与资源归属

- Python 包名用简短小写单词，模块文件、函数和变量用 `snake_case`。模块文件名描述所属职责，例如 `sessions/transcript.py` 和 `llm/stream.py`。
- 每个对模型公开的工具放在单独的文件，例如 `tools/current_time.py`。同文件定义工具 schema、针对该工具的参数处理和执行入口。`tools/registry.py` 统一注册、做通用参数检查并分派。工具 ID 使用动词和对象组成的小写 `snake_case`，例如 `get_current_time`。
- 系统 Prompt 正文放 `prompts/<场景>.md`，运行模块负责加载和装配。Skill 放 `skills/<skill_id>/SKILL.md`，ID 用小写字母、数字及连字符。Skill 记录工作方法、所需输入、工具和验证依据，实际执行通过已注册的工具。
- `configs/cases/` 和 `configs/examples/` 放可复用的配置模板。凭证由本机环境或 `.env` 提供，聊天历史由 `.sessions/` 保存。实验输入快照、运行目录和结果按工作区规则归档。

### 接口与数据兼容

- CLI 命令、模型配置键、工具 ID、事件字段和持久化格式都是调用方依赖的接口。重命名内部文件时同步更新引用。确需改接口时，在同一改动中说明影响并验证调用方。涉及持久化格式变更时，提供兼容读取或迁移，并验证旧数据和新数据。
- 会话以 UTF-8 JSONL 保存。首行写格式版本与会话 ID，其后记录已完成的对话轮及活动，并可附加独立的实验终态通知。实验在后台启动前登记会话关联。后台实验写入最终结果后，通过本机命名管道唤醒 TUI。TUI 读取磁盘结果，并在会话锁下按实验 ID 写入一次通知。再次启动时查找待补发结果。删除会话时同步移除实验跟踪记录和所属配置下的旧 SQLite 记录。
- 改造提案按模型 ID、版本和方案 ID 保存为独立 JSON。记录包含输入指纹和待验证状态，可以跨会话读取。同一 ID 重试返回已有记录，内容变更使用新 ID。候选构建与实验结果各自保存。
- 报告模型或工具失败时保留真实失败状态。研究产物按第 5 节绑定输入版本、作业尝试和评价证据，变更后的结果另行登记。

## 3. 聊天工具与实验入口

| 能力 | 入口示意 | 实现落点 |
|---|---|---|
| 只读选择与检查模型 | 已实现 `list_models`、`inspect_model`、`query_model_objects`。从 Agent 自己的模型库识别版本，检查源输入和归档求解输入的设置，并按需读取对象及字段 | `tools/`、`energyplus/catalog.py`、`energyplus/inspection.py`、格式读取器 |
| 改造策略记录 | `record_retrofit_plan` 保存 Agent 提出的措施及证据，可按模型版本列出和读取 | `tools/record_retrofit_plan.py`、`energyplus/retrofit_plans.py` |
| 改造实验模型 | `build_experiment_model` 把选中的方案措施落实到候选副本，回读字段及可用求解输入，校验后发布候选编号 | `energyplus/experiment_models.py`、`energyplus/measures.py`、各措施模块、`file_editing.py` |
| 断电和正常供电仿真 | `run_experiment_simulation` 使用冻结输入，调用现有后台运行器，按断电、事件正常供电或全年条件审计结果 | `energyplus/scenario_runs.py`、`energyplus/scenario_worker.py` |
| 实验证据读取 | `read_experiment_evidence` 从多种运行来源读取状态、输出目录、指标和评价 | `energyplus/run_results.py`、`tools/read_experiment_evidence.py` |
| 指标与策略评价 | 计算与比较可分别执行。延后评价由研究层等候两组运行并串接两步，通过既有 Hook 送达 | `metrics/experiment_results.py`、`metrics/retrofit_evaluation.py`、`research/evaluation_jobs.py` |
| 交互式候选和单次运行 | 已实现 `create_model_candidate`、`read_file`、`edit_file`、`run_terminal` 和 `run_openstudio`。为候选和运行保留独立路径和输入 | `workspace.py`、`tools/`、`energyplus/candidates.py`、`energyplus/simulation.py` |
| 交互式基线对照 | 已实现 `run_energyplus_experiment`，将登记基线和候选固定为两份输入，复用单次运行器，核对控制条件并按同一时间轴比较可用的分区温度指标 | `energyplus/experiment.py`、`energyplus/experiment_worker.py`、`metrics/zone_temperature.py` |
| 跨批证据查询 | `read_research_context` 只读核验同条件结果。工作台另提供跨日期比较 | `research/evidence.py`、`research/replication.py` |

可调用工具以 `tools/registry.py` 为准。单项实验内部的选案、检验、停止与恢复由 `research/outage_study.py` 管理。

现有 Web 单方案循环与双因素 IDF 矩阵仍独立。聊天和 Web 共用 energyplus/measures.py 注册项及 research/design_space.py。聊天 list_retrofit_options 读模型与情景，build_registered_retrofit 复核模型摘要、重新发现允许 ID、保存假设，再调用 build_experiment_model。Web 仅在新建时冻结可用集合与未通过原因，旧合同不扩容。plan_retrofit_experiments 调用 research/doe.py 生成设计，不提交作业。policy_benchmark.py 只对归档做离线评价。

|模块（agent/energyplus 下）|范围|
|---|---|
|glazing.py、roof_insulation.py|整栋单项，两者还可经 research/physics_matrix.py 组合|
|wall_insulation.py、reflective_roof.py、envelope.py、opaque_edit.rb|外墙新增隔热层与屋面改短波吸收率，复用隔离构造及读回|
|window_shading.py、add_window_overhang.rb|建筑坐标下新增全楼挑檐，分别核对有记录的各窗受晒率和透射得热|
|balcony_shading.py|仅登记的荔园阳台，桃源未开放|
|natural_ventilation.py、dorm_ventilation.py/.rb|B518 单窗控制与全体宿舍事件日代理分开|
|timed_cooling.py|B518 预冷和复冷，仅限局部试验|
|roof_pv.py、pv_backup.py|单屋面及整栋屋面的并网发电、断电脱网检查与假设负荷回放。未与制冷热响应联算|
|phase_change_material.py|仅 CondFD 试件机理试验，含文献石膏板参数|
|research/design_space.py 中的 radiative_cooling|仅记录缺失能力，不编译模型|

### 外墙保温选择与约束

`energyplus/insulation.py` 共享四项材料物性、热阻和带符号热流积分。`wall_boards.py` 从 `configs/cases/wall_boards_v1.json` 生成带材料和厚度的 ID，单独计算外墙的室外修正与增层 U。`wall_insulation.py` 检查所有 Wall + Outdoors 的墙体、构造和热区。新选项不读取任何屋面保温物性。旧的厚度代理和单墙案例仅保留复现路径。

聊天工具 `list_wall_assemblies`、Web 规划器和 DOE 读取相同的 `parameter.board`。外墙厚度是新增量，基准值零。施工审批字段为 false。只允许整栋一次选择一个 ID。构建前重查基准和所选做法。既有任务沿用被冻结的合同。历史与记忆用材料 ID 区分同厚度，厚度趋势仅在同材料内传播。

`opaque_edit.rb` 的 `insert_board` 复用砌体对象作为克隆模板，覆盖厚度、导热系数、密度、比热四项，把新层插入隔离的构造。外表面光学参数不变，原内墙继续使用原砌体。每次核验每片墙的构造绑定、层序、物性、热区及其他绑定。`metrics/measure_verification.py` 比较基准与候选的内侧传导热流，R6 的宿舍 SET 与外墙所属阳台分别记录。十分钟 IDF 选材筛选为专项验收脚本，不扩大组合执行权限。

### 屋面保温选择与约束

`configs/cases/roof_boards_v1.json` 登记材料、来源和厚度，`energyplus/roof_boards.py` 计算层热阻、面质量、面热容及估算整屋面 U。`energyplus/roof_insulation.py` 取模型许可厚度与库的交集，检查外露屋面全集、相同构造层和热区。整栋候选以版本化 ID 标识，`parameter.board` 冻结整套物性，`parameter.value` 只表达替换后的总厚度（m）。改变物性应升版本，保留旧版本用于复现。

`tools/retrofit_options.py` 的 `list_roof_assemblies` 提供同材料与同厚度对照 ID。执行重新校验登记参数和范围。`opaque_edit.rb` 隔离构造与材料，写入厚度、导热系数、密度、比热。构建回读 OSM、转译 IDF，Web 在运行后再验实投 IDF。`research/physics_matrix.py` 只在目标独占共享层时直接修改 IDF，逐项比对 epJSON。`metrics/measure_verification.py` 比较所请求屋面的热流，评价热区没有屋面时单独取一个屋面作物理检查。

规划、DOE、审计与记忆按 ID 区分同厚度选项，只有同材料的序列可推断厚度趋势。历史固定材料合同维持原 ID、参数和范围，早期单面接口仅供内部复现。旧厚度迁移协议拒绝更换板材的实验。

## 4. Web 与物理执行

### 页面与会话边界

[工作台](ui/web_static/campaign.html)用 [campaign.js](ui/web_static/campaign.js) 保留选中版本、表单草稿与查看状态。页面刷新后以服务端记录为准。研究计划按研究选取，实验设计按计划选取，实验执行按设计与批次选取。两份查看报告展示相应 JSON 的业务字段。重做不会覆盖已锁定的计划或已完成的结果。

| 前端动作 | 后端请求与责任 |
|---|---|
| 加载模型和匹配工况 | `GET /api/options`、`/api/targets`、`/api/environments`。由已登记模型和工况筛选候选，最终权限仍由冻结清单决定 |
| 新建、重做、执行 | `POST /api/research` 为新工况建基准并开始计划。已有环境使用 `POST /api/batches/<study>/campaigns`，动作包括 `start_plan`、`start_design`、`execute`、`pause`、`resume`、`stop`、`replay` |
| 查看版本与实况 | `GET /api/research` 读取索引，`GET /api/batches/<study>/campaigns?id=<id>` 回读状态与结果。[实况面板](ui/web_static/campaign_activity.js) 另经 `activity` 订阅事件。基准准备时连接底层批次，研究阶段按版本隔离 |
| 查看结果 | [执行页](ui/web_static/campaign_results.js) 展示逐行状态、指标和同批对照，经 `outage-curve` 查询已核验方案曲线。室温曲线供诊断，断电优化终点固定为 SET |
| 记忆与计量 | [两种视图](ui/web_static/campaign_usage.js) 共用 `GET /api/research-tree`。[hierarchy.py](research/autoresearch/hierarchy.py) 投影研究、计划、实验设计、批次、轮次和运行。[meter.py](research/autoresearch/meter.py) 分开统计阶段有效时间、模型用量和仿真累计时间，不重复叠加父子节点 |

**运行生命周期。** 计划和设计使用服务进程内的后台线程。执行由独立进程持有基准锁。暂停在检查点阻止新工作，在途请求或求解可完成。关闭浏览器不会取消任务。服务中断后应检查状态与回执，不能假设自动续跑。版本重跑另建会话，批次重跑沿用种子与策略，轮次重跑冻结原方案行。

**历史兼容。** `/classic` 和 `/usage` 跳转至当前工作台对应入口。旧固定四组任务的 `/api/batches/<study>/research` 与独立 Python 会话账本仍由 [research_job.py](research/research_job.py) 处理。旧会话不会自动变成新研究的观测。

### 两种实验怎样共享证据

历史单项循环每轮只接收一种冻结的整栋措施。建批时保存契约摘要、模型树哈希、候选、可见字段策略、失败处理和显式迁移快照。准备基准后，`research/building_summary.py` 从求解器的实际 IDF 提取构造层、方位、面积、代表层倍率和相邻热区。`research/retrofit_options.py` 汇总构件原值及分布。v3 起将这两部分、基准结果、可选 ID 和允许的历史投影交给选案器。模型没有文件或工具入口。v1、v2 仍按原结构读取。开窗比例、材料来源及缺项仍须回查模型，摘要不推断未知信息。

1. 单项通过 `build_experiment_model` 修改冻结 OSM 副本，核对转译输入，再用同一情景求解。提交前先写请求摘要和计数，恢复后对照已保存引用或按原 ID 重提。持有候选锁的 `scenario_runs.py` 匹配原作业，同键异参拒绝。指标、评价、批末假设分别落盘。原始日志保留崩溃前无返回的请求。
2. 组合由 `research/physics_matrix.py` 从同批经审计 IDF 独立构造整栋玻璃 × 屋面试验。单层玻璃和屋面保温仅在所有材料使用者都属于目标集合时直接修改。桃源内阳台模型先由 `inner_balcony.inventory` 核对常开洞口、几何和通风，再由 `native_panes` 校验成对窗扇、普通窗面与冻结清单。玻璃方案新建独立等效构造，仅重绑目标窗面，保留洞口、内门和原有共享材料。EnergyPlus 将每份实投 IDF 转为 epJSON，逐项比对完整预期模型。每个工况单独求解，复用断电审计与 SQL 指标函数。组合没有额外 OSM，独立保存设计和预算，不写入单项轮次。
3. `research/matrix_job.py` 复用后台进程、文件锁及停止信号。Web 限已完成、完整反馈、单独断电的批次。独立工作进程继承批次锁，关闭浏览器或 Web 服务不终止求解。停止后新作业继承原 ID 清单，用 `resumed_from` 建立关联。只复用匹配 IDF、天气、求解器及原始产物哈希的成功单元，SQL 重新计算。中途退出且无有效回执的单元从头求解。
4. `research/objectives.py` 提供有阈值依据的最不利热区室温超限度时和可选报价约束。`research/compare_fidelity.py` 按批次契约、基准、天气及相同候选 ID 对齐，记录两档分辨率的偏差和排序。排名仅覆盖已计算工况，选出的最佳双项还须和两个单项及原型比较。

- [工作台](ui/web.py)通过 `ui/web_static/` 展示批次、曲线、研究积累与用量。进度来自状态文件和事件。Web 页面关闭与计算任务结束分别判断。
- [模型请求](llm/client.py)负责协议适配，流式事件在 `llm/stream.py` 解析。TUI 由 `runtime/chat.py` 加载 `prompts/chat.md` 并调用工具。Web 选案由 Python 驱动构造结构化上下文，不依赖 TUI 会话。
- 新断电契约采用 SET。历史 HI 与混合契约保留原定义。`energyplus/scenario_runs.py` 调用随包提供的断电措施。年度正常供电单独登记天气、日程、计量边界与输出覆盖。

## 5. 证据、版本和恢复

现行整栋批次每轮从冻结基准构建，使用契约中的单项候选。轮次记录保存前轮证据引用、选案、候选目录、改模核验、仿真、指标与评价。组合实验由独立矩阵运行。跨批自动合并同条件的启用记忆，候选仍从基准构建。

Web 批次在 `.studies/<study_id>/` 保存 `contract.json`、`state.json`、`events.jsonl` 和基准快照，引用 `workbench/` 中的候选与仿真证据。账本单独记录仿真、指标和模型评价状态。访问凭证由运行环境提供。

OSM 是 OpenStudio 模型，OSW 描述一次 OpenStudio 工作流，最终提交给 EnergyPlus 的 IDF 或 epJSON 是求解输入。原生 IDF 如果是导入的基准就随基准登记，OpenStudio 转译的 `in.idf` 随对应仿真尝试保留。账本的证据链为 `模型版本 → 批次 → 候选及补丁 → 作业及尝试 → 评价及报告`。正式批次通过这条链定位实际输入和原始输出。

工程交付与验收顺序见[开发 SOP](DEVELOPMENT_SOP.md)，实际批次及最新状态见[项目进度与文件索引](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent/blob/main/docs/项目进度与文件索引.md)。

- 创建和追加的预算受不同候选 ID 数量约束。每次决策仅给出未试选项，驱动器从冻结清单回取完整对象。Web 调用模型时工具列表为空。驱动器负责记录、构建、提交、计算和评价。后台状态观察不消耗模型调用。预算结束时如仍有候选，允许保存一次下一轮假设，不执行额外仿真。
- 从 `planner_evidence_version=2` 起，程序在选案及评价中提供全楼原值分布和所选热区构件原值。措施模块的 `member_baseline` 同时用于枚举和证据生成。最近一轮保留详细反馈，较早轮次保留指标变化、诊断摘要和评价引用。年度历史只传指标及评价索引。应用层任务、指令与证据按请求 ID 留在批次内的 `requests/`，不含访问凭证和 SDK 传输信息。旧契约使用原证据格式。事件的 `evidence_chars` 是序列化证据字符数。
- Web 读取状态时对照驱动锁和后台作业。运行账本无驱动且无活动作业时显示中断，读取不改写历史状态。恢复时沿用已有构建、运行、指标和评价记录。只读审计 `research/batch_audit.py` 独立于决策，不自动注入其他批次的成绩。
- `context_sha256` 合并基准摘要、求解与评价条件、原始基准哈希、候选清单、评分规则，用于筛查可以配对复核的任务。它有意忽略规划策略与轮数。正式配对还需核对预算、策略版本、成本与数据分割。见 [实验 SOP](EXPERIMENT_SOP.md)。

### 规划器可见的证据

- **Planning** · 批次冻结搜索目标。默认「优化 SET」先推荐未覆盖的措施，再考虑已测改善方案附近的参数。完整反馈的纯断电自动批次中，若同一措施边缘两个已测档位显示外侧分数更低，程序暂缓继续向外试验。反方向、已有点之间及其他措施仍可选。若全部剩余方向均被暂缓，批次提前完成并记录原因。「测量参数响应」保留变号区间和退步方向的试验。屏蔽、人工和联动年度组不使用此拦截。
- **Tool use** · 规划器建议候选，程序检查合法性。工具链依次登记、构建、提交、算指标、验证和评估。恢复沿用轮次与已提交任务。批次中的内部工具与聊天工具分开，聊天可显式调用 `read_research_context` 检索已审计数据。
- **Reasoning** · 最新轮保留详细诊断，前八轮保留决策摘要，更早的实测剂量仍进入按候选聚合的观测。模型要解释预测误差并提出能区分不同解释的后续试验。程序单独记录验算结果。
- **情节记忆**由 `research/memory.py` 在批次通过核验后写入 `.studies/.memory/<sha256>.json`。每个候选可回到来源批次和轮次。重复计算只作一致性检查，同条件分差超过 0.000001 时该候选隔离待复核。
- **语义记忆**由 `research/reflection.py` 汇总同工况启用来源。模型读取上一版笔记、已测值、反馈、分区指标变化范围、预测偏差和未测选项，改写结论、经验与假设。程序校验证据引用、候选及对照，按实际 SET 综合分判断假设是否获支持。模型对机制的解释仍需实验检验。笔记按工况与来源版本存入 `.studies/.memory/reflections/`，不覆盖旧版或仿真原件。
- **程序记忆**通过 `research/outage_study.py` 在首次选案前冻结可用笔记和实测摘要。候选受当前批次约束，已试或不可用的问题不再进入待选清单。模型需说明历史经验怎样影响选择，程序校验其输出。模型无权改写选案权限、评分方法或原始观测。
- 启停列表保存于 `.studies/.memory/disabled.json`。只有来源集合完全匹配的笔记能进入新批次。修订时旧版的来源必须是当前启用集合的子集。失败稿不参与规划。资源记录位于所属批次的 `reflection-usage/`，不改写已核验轮次的耗时。
- 设计参考包括 [LangChain 记忆分类](https://docs.langchain.com/oss/python/concepts/memory)、[Reflexion](https://arxiv.org/abs/2303.11366) 的反馈反思、[A-MEM](https://arxiv.org/abs/2502.12110) 的关联更新，以及 [ACE](https://arxiv.org/abs/2510.04618) 对重复改写丢失细节的分析。这里采用结构化证据重读、版本化修订和受约束的检索。记忆对选案的净收益需要单独做等预算对照。
- **统一查询**由 `research/notebook.py` 为 `GET /api/memories` 与 `read_research_context` 构建。按完整工况与来源集合连接已核验轮次和反思笔记。每个参数的跨日期对照只放宽断电日期，要求模型、求解器、天气、时刻、时长、热区、评价方法和实际措施相同。同日复跑只计一次，结果冲突的日期不计。独立对照任务通过来源批次关联，10 分钟初筛和 1 分钟复核分列。跨日期证据供回顾，不能写回单一工况的选案分数。旧查询接口保留兼容。

## 6. 受约束的跨批学习实验

研究控制程序与物理求解分开。Web 保留逐轮改 OSM 的原有流程。实验入口 `python -m agent.research.transfer_campaign` 处理独立的五批配对试验，共用 Web 冻结基准、全楼目标和求解审计。它不追加 Web 轮次，也不读取既有 Web 记忆库。

1. **实验契约**由 `research/transfer_campaign.prepare` 检查三个按日期递增的工况，校验基准摘要、评分、天气、热区、断电时长、候选及单位。冻结程序策略文件摘要、契约摘要、参数、随机种子和学习来源。策略或基准变化后另建实验。
2. **物理执行**使用 `research/physics_matrix.native_context`，从实际提交的断电 IDF 做全楼两因素设计。几何与材料共享关系、求解输入、网电状态和 SQL 时序沿用同一审计。原步长提名只补跑目标工况的入选方案，重读该工况 Web 基准。两因素完整消融仍用原矩阵入口。加速来自进程池按工作进程传输模型、合并电表和供电日程扫描、共享同工况物理结果及对已封存记录做哈希校验。
3. **决策**在 `research/transfer_policy.decide` 完成。输入限候选特征、允许的父批次观察及本批已揭示结果。按归一化 SHGC 降幅、厚度增幅、二者乘积拟合无截距岭回归，正则系数 0.1，每个来源批次总权重 1，本轮每个观察权重 1。最大预测 SET 评分增量优先，同分用种子和候选 ID 摘要打破。程序先校验和保存动作，再按键取实测仿真结果。预测不能写成仿真分数。这是同进程函数接口隔离，信任本地实现，若未来加载第三方策略应使用独立进程和只允许按 ID 查询的接口。
4. **记忆与评价**中，逐轮观察和 SQL 引用是情景记忆，拟合系数是有适用范围的经验，选案与预算规则是固定程序。只读 B01 或 B01 加 B03，两个对照组的结果永不用于拟合。结束后 `learning_review` 对比无记忆、只读第一批与固定最大改造规则。即便通过也只进入独立验证，不自动修改线上提示词、模型权重或评价标准。
5. **计量**由 `research/usage.py` 读取工作区中的聚合快照及 Web 事件，`ui/usage_board.py` 提供离线导出。工作台通过 `/api/research-tree` 汇总用量，`/api/research-usage` 提供版本明细。/api/usage 只读取实验批次状态和事件。按事件间隔累计至最后一条记录，排除暂停与等待启动时间，基准准备和后续提案各自单列。开发计量与跨批次报告仅用于离线导出。仅手动执行 `--capture-turn` 时按当前线程最近任务的累计计数器作差，保存起止时间与计数。输入包括命中缓存部分。研究模型调用按逻辑请求去重，未上报的次数单列。

完整记录位于 `workbench/campaigns/<名称>/`。轮次动作和观察分开原子写入，重启后重放并比对已存在的记录。报告哈希和原始文件哈希用于检测意外变更，未提供防恶意篡改的外部签名。

### v4 研究闭环

新契约由 `research/experiment_design.py` 提供候选对照、模拟前登记和预测复核。旧契约沿用原版本。`research/evidence.py` 与 `research/replication.py` 是回顾性读模型，不进入运行中的规划器。跨批次输入只经 `research/memory.py` 显式冻结。详见[配对试验与复核](EXPERIMENT_SOP.md)。
