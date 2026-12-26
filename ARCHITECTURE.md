# EnergyPlus AutoResearch Agent 项目架构

## 1. 系统边界

论文《面向建筑热韧性提升的大语言模型智能体自主实验方法研究》对应三个相互依赖的研究循环。论文架构图与验收标准见[研究架构](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent/blob/main/docs/Agent实验框架.md)。本文件按代码说明边界。

| 研究循环 | 已接通的调用链 | 尚缺的连接 |
|---|---|---|
| RQ1 自主实验执行 | `design_space.discover` → 冻结候选 → `OutageDriver.build_round_model` 调用 `build_experiment_model` → 后台断电求解与 SET 审计 | 多措施共享构造的联合编辑与全模型核验 |
| RQ2 自主实验设计 | Web 单项选案、`doe.frozen_design` 生成设计和 `physics_matrix` 求解专用双因素矩阵分别运行 | 设计表 → 组合编译 → 同轮预算锁定与并行求解 → 结果汇总 → 在线优化 |
| RQ3 自主研究能力改进 | `memory` 显式导入、`transfer_policy` 专项试验和 `policy_benchmark` 离线回放 | 策略版本登记、未见任务盲测和晋级回滚 |

**目标调用关系**　Campaign 管理共同协议和留出边界。Batch 固定任务与策略。Round 根据上一轮已获准的结果锁定一组 Design。每次 Run 记录物理输入、状态、产物和消耗。计划中的 `compile_design` 必须从冻结 ID 解析完整操作，拒绝写入冲突。设计算法无权直接提交求解，评价器不采纳预测值。开发批完成后才允许提出策略变更。完整过程尚未统一接入 Web。

### 当前入口

系统目标是支持多种 **EnergyPlus 模型与研究任务**。通用核心管理模型登记、实验契约、规划、改模、仿真、评价和逐轮记录。模型适配器提供特定输入格式和对象的操作能力，任务配置指定研究问题、情景和指标。论文实例使用桃源与荔园模型，评价热韧性、全年能耗与冷热负荷。首个闭环试点使用桃源 B518。Web 研究批次以结构化候选运行已登记的多类措施，验收记录见开发 SOP。Web 批次由 `research/outage_study.py` 的 Python 驱动推进，批次状态、事件和仿真回执保存在本地。`research/graph.py` 保留 LangGraph 编排原型。

首版运行于一台机器，每批次一个 Agent、最多一个未结算作业。研究者可以直接选择建筑模型，也可以让 Agent 根据任务比较已登记模型的覆盖范围和缺项。研究者确认实际采用的基准和契约后启动批次。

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

可调用工具以 `tools/registry.py` 为准。Web 编排器内部的选案、检验、停止与恢复由 `research/outage_study.py` 管理。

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

## 4. Web 与物理执行

### 两种实验怎样共享证据

Web 主循环每轮只接收一种冻结的整栋措施。建批时保存契约摘要、模型树哈希、候选、可见字段策略、失败处理和显式迁移快照。准备基准后，`research/building_summary.py` 从求解器的实际 IDF 提取构造层、方位、面积、代表层倍率和相邻热区。`research/retrofit_options.py` 汇总构件原值及分布。v3 起将这两部分、基准结果、可选 ID 和允许的历史投影交给选案器。模型没有文件或工具入口。v1、v2 仍按原结构读取。开窗比例、材料来源及缺项仍须回查模型，摘要不推断未知信息。

1. 单项通过 `build_experiment_model` 修改冻结 OSM 副本，核对转译输入，再用同一情景求解。提交前先写请求摘要和计数，恢复后对照已保存引用或按原 ID 重提。持有候选锁的 `scenario_runs.py` 匹配原作业，同键异参拒绝。指标、评价、批末假设分别落盘。原始日志保留崩溃前无返回的请求。
2. 组合由 `research/physics_matrix.py` 从同批经审计 IDF 独立构造整栋玻璃 × 屋面试验。仅支持已核准、共享材料完全落在目标集合内的单层玻璃和屋面保温。逐项核对构造绑定、热区、层和原值，再让 EnergyPlus 转为 epJSON，验证全模型仅白名单字段变化。每个工况单独求解，复用断电审计与 SQL 指标函数。组合没有额外 OSM，独立保存设计和预算，不写入单项轮次。
3. `research/matrix_job.py` 复用后台进程、文件锁及停止信号。Web 限已完成、完整反馈、单独断电的批次。独立工作进程继承批次锁，关闭浏览器或 Web 服务不终止求解。停止后新作业继承原 ID 清单，用 `resumed_from` 建立关联。只复用匹配 IDF、天气、求解器及原始产物哈希的成功单元，SQL 重新计算。中途退出且无有效回执的单元从头求解。
4. `research/objectives.py` 提供有阈值依据的最不利热区室温超限度时和可选报价约束。`research/compare_fidelity.py` 按批次契约、基准、天气及相同候选 ID 对齐，记录两档分辨率的偏差和排序。排名仅覆盖已计算工况，选出的最佳双项还须和两个单项及原型比较。

- [工作台](ui/web.py)通过 `ui/web_static/` 展示批次、曲线、研究积累与用量。进度来自状态文件和事件。Web 页面关闭与计算任务结束分别判断。
- [模型请求](llm/client.py)负责协议适配，流式事件在 `llm/stream.py` 解析。TUI 由 `runtime/chat.py` 加载 `prompts/chat.md` 并调用工具。Web 选案由 Python 驱动构造结构化上下文，不依赖 TUI 会话。
- 新断电契约采用 SET。历史 HI 与混合契约保留原定义。`energyplus/scenario_runs.py` 调用随包提供的断电措施。年度正常供电单独登记天气、日程、计量边界与输出覆盖。

## 5. 证据、版本和恢复

现行整栋批次每轮从冻结基准构建，使用契约中的单项候选。轮次记录保存前轮证据引用、选案、候选目录、改模核验、仿真、指标与评价。组合实验由独立矩阵运行。跨批只迁移显式选定的记忆，候选仍从基准构建。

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
- **Memory** · 原始证据在 `.studies/<id>` 与 `workbench`。归档生成 `.studies/.memory/<sha256>.json`。情节层存每轮证据，语义层按候选汇总，程序层标记已试项和建议。导入时沿父哈希回溯，重复方案不重复计权，分差超过 0.000001 的同条件重复观测阻断迁移。已发布快照独立保留。新批次默认不读全局历史。
- **查询** · `GET /api/context` 按审计范围分组并列出排除原因。`GET /api/replications` 核对协议、材料、输出摘要和评分后返回配对结果。同一次弹窗会复用响应，关闭再打开重新核查。工作台的轻量详情只用于展示，审计读取完整原件。

## 6. 受约束的跨批学习实验

研究控制程序与物理求解分开。Web 保留逐轮改 OSM 的原有流程。实验入口 `python -m agent.research.transfer_campaign` 处理独立的五批配对试验，共用 Web 冻结基准、全楼目标和求解审计。它不追加 Web 轮次，也不读取既有 Web 记忆库。

1. **实验契约**由 `research/transfer_campaign.prepare` 检查三个按日期递增的工况，校验基准摘要、评分、天气、热区、断电时长、候选及单位。冻结程序策略文件摘要、契约摘要、参数、随机种子和学习来源。策略或基准变化后另建实验。
2. **物理执行**使用 `research/physics_matrix.native_context`，从实际提交的断电 IDF 做全楼两因素设计。几何与材料共享关系、求解输入、网电状态和 SQL 时序沿用同一审计。原步长提名只补跑目标工况的入选方案，重读该工况 Web 基准。两因素完整消融仍用原矩阵入口。加速来自进程池按工作进程传输模型、合并电表和供电日程扫描、共享同工况物理结果及对已封存记录做哈希校验。
3. **决策**在 `research/transfer_policy.decide` 完成。输入限候选特征、允许的父批次观察及本批已揭示结果。按归一化 SHGC 降幅、厚度增幅、二者乘积拟合无截距岭回归，正则系数 0.1，每个来源批次总权重 1，本轮每个观察权重 1。最大预测 SET 评分增量优先，同分用种子和候选 ID 摘要打破。程序先校验和保存动作，再按键取实测仿真结果。预测不能写成仿真分数。这是同进程函数接口隔离，信任本地实现，若未来加载第三方策略应使用独立进程和只允许按 ID 查询的接口。
4. **记忆与评价**中，逐轮观察和 SQL 引用是情景记忆，拟合系数是有适用范围的经验，选案与预算规则是固定程序。只读 B01 或 B01 加 B03，两个对照组的结果永不用于拟合。结束后 `learning_review` 对比无记忆、只读第一批与固定最大改造规则。即便通过也只进入独立验证，不自动修改线上提示词、模型权重或评价标准。
5. **计量**由 `research/usage.py` 读取工作区中的聚合快照及 Web 事件，`ui/usage_board.py` 提供页面与离线导出。Web 的 /usage 和 /api/usage 只读取实验批次状态和事件。按事件间隔累计至最后一条记录，排除暂停与等待启动时间，基准准备和后续提案各自单列。开发计量与跨批次报告仅用于离线导出。仅手动执行 `--capture-turn` 时按当前线程最近任务的累计计数器作差，保存起止时间与计数。输入包括命中缓存部分。研究模型调用按逻辑请求去重，未上报的次数单列。

完整记录位于 `workbench/campaigns/<名称>/`。轮次动作和观察分开原子写入，重启后重放并比对已存在的记录。报告哈希和原始文件哈希用于检测意外变更，未提供防恶意篡改的外部签名。

### v4 研究闭环

新契约由 `research/experiment_design.py` 提供候选对照、模拟前登记和预测复核。旧契约沿用原版本。`research/evidence.py` 与 `research/replication.py` 是回顾性读模型，不进入运行中的规划器。跨批次输入只经 `research/memory.py` 显式冻结。详见[配对试验与复核](EXPERIMENT_SOP.md)。
