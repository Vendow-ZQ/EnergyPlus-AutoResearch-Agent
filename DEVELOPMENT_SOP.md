# EnergyPlus AutoResearch Agent 分期开发 SOP

## 开发与验收流程

本节适用于本仓库的每次改动。[Architecture](ARCHITECTURE.md#依赖边界) 定义模块边界和兼容规范，[README](README.md#开发入口) 提供文件落点与运行入口。调整模块边界或数据接口时，代码、受影响的测试和文档在同一改动中交付。

1. **确定落点和影响范围。** 从正常入口追踪现有调用链，找出负责的模块和可复用的接口。改名或迁移前查 import、测试、文档及持久化格式的使用方。
2. **按职责实现。** 保持界面、会话、运行循环、协议和工具的依赖方向。Tool 新增或更改时，同步核对 schema、参数检查、执行入口及注册。Prompt 或 Skill 变更时，核对实际加载的位置与触发条件。
3. **验证正常入口和相关异常。** 代码变更运行下方离线回归。对新行为和现有测试未覆盖的回归点补充验证。按下表选取受影响的场景核验，涉及实际外部 API 或仿真求解时单独记录实测。
4. **同步文档和验收结果。** 使用方式及文件位置更新 README，职责、依赖或数据格式更新 Architecture，开发步骤及验收条件更新 SOP。记录执行的命令、结果和仍未验证的项目。纯文档改动核对链接、文件路径、命令和相关文档的一致性。分开检查独立仓库和论文工作区的相对路径。

| 改动范围 | 验收标准 |
|---|---|
| CLI 或 TUI | 通过 `python -m agent` 进入受影响的命令。交互或流式展示变更要在终端实际走通，核对回复和状态出现的时机 |
| 模型配置、协议或运行循环 | 用模拟响应覆盖受影响的协议和成功、失败分支。涉及模型流或工具调用时，核对增量事件顺序、调用 ID、工具结果回传和终止条件 |
| 会话与持久化 | 核对新会话、重开旧会话及续聊。涉及格式、锁或迁移时，用旧格式样例验证兼容性，并检查失败或中断后已完成的历史仍可读。删除会话时核对取消、当前会话重置、所属配置和旧格式回退 |
| Tool、Prompt 或 Skill | Tool 验证合法参数、非法参数和依赖失败。Prompt 或 Skill 验证实际加载的文本和触发入口。改造策略记录另验收同 ID 重试、证据对象核对和跨会话读回 |
| 建筑模型库和读模 | 从工具注册表验证目录发现、版本歧义、越界引用及字段分页。用真实 OSM 和对应历史 IDF 核对对象计数、OSW 措施顺序和求解参数来源 |
| 研究、仿真与评价 | 核对输入快照、日志、原始输出与指标引用。断电验收覆盖基准只算一次、两轮不同候选、上一轮评价传给下一轮假设，以及预算用尽后保存下一轮方案。检查旧运行通过统一读取入口取证，年度验收核对完整时间轴、显热潜热口径、同时峰值和占用覆盖 |

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

## 研究阶段与交付目标

通用能力通过两类实例验收。**首个闭环**用桃源 B518 外窗玻璃 SHGC，至少完成两轮真实试验，第二轮引用第一轮证据。**复用验收**用另一份经过登记的 EnergyPlus 模型和年度能耗或冷热负荷目标，验证同一入口、循环和结果结构可以复用。桃源与荔园是论文案例，独立 EnergyPlus 模型负责检验跨项目接入。

| 阶段 | 主要模块 | 交付目标 |
|---|---|---|
| A. 基础 Agent | TUI、模型接入、会话、循环 | 完成基础 Agent，再确定研究工具或技能的接入方式 |
| B. 真实物理执行与评价 | 模型登记、OpenStudio 适配、运行器、韧性指标 | 固定操作能执行，实际改模可核查，短期指标可复算 |
| C. 真实研究闭环 | 规划器、观察、CLI/TUI、实验账本 | 桃源连续两轮真实实验，逐轮提案、指标和预算在同一界面读取 |
| D. 运行管理与恢复 | 去重、任务状态、取消、崩溃对账 | 重启或断开界面后仍能查同一批次，运行及额度结算可复核 |
| E. 通用接入与研究验收 | 原生模型适配、年度指标、案例配置 | 独立模型使用年度任务，论文案例完成所需短期和年度评价 |

## A. 基础 Agent

当前已有终端多轮对话、历史会话、模型切换、流式推理与正文，以及时间、天气和只读建筑模型工具。研究循环的规划、执行与观察接口已有离线原型，测试覆盖观察反馈、终止条件和两种循环实现的一致性。

基础 Agent 完成后，再确定如何以工具或技能接入现状分析、实验设计、模型改动、模拟实验、数据分析和实验结论。后续阶段的物理执行、评价与闭环验收作为开发参考。

## B. 真实物理执行与评价

1. **B1 / 登记、授权与改模。** 在 `energyplus/catalog.py` 登记桃源版本、完整 OSW 及依赖，通过 `tools/` 提交合法操作，由领域服务核对屋面对象和数值范围。复用参数副本和 Ruby 构建。候选保存完整补丁 `patch.json`、实际差异及生成的模型。用不改造对照和合法候选核对厚度、构造绑定及冻结项。
2. **B2 / 真实仿真。** `energyplus/simulation.py` 使用仓库已有运行器及固定场景配置，保留完整 OSW 的必要步骤。每次尝试使用独立目录，检查实际退出状态、`eplusout.end`、SQL 和 ERR，并保存运行时间与失败原因。
3. **B3 / 指标复算。** `metrics/outputs.py` 读取原生变量、对象及时间窗，`metrics/resilience.py` 复用 HI／SET 计算，`metrics/compare.py` 给出同条件差异。用手算案例和历史审计结果核对复算。反馈包含公式版本、单位、有效状态及产物引用。

阶段验收要求能从一个指标结果找到对应的原始输出、实际求解输入、候选补丁、基准输入快照和情景。空补丁候选作为基准执行相同情景。对同一候选重跑一次，确认旧尝试保留。构建一个继承前轮操作的候选，核对完整补丁包含两轮的有效操作。有相同所需输出时，改变一项评价规则并从已有 SQL 重算，确认新结果单独登记。历史校准图用于诊断，改造评价采用批次登记的规则。

## C. 最小真实闭环

B518 工程试点使用 `study start/status/resume` 和 [案例配置](configs/cases/taoyuan_b518_glazing.json)。验收需覆盖真实两轮对照、第二轮引用首轮指标、重启后复用在途作业、预算停止，以及缺少评价输出或模型选择失败时的状态。论文阶段沿用下方正式研究目标与评价口径。

多措施验收以桃源登记版 `taoyuan_20261124_105137` 的 B518 为首例。原 Ruby 整栋构建器通过 `ROOF_INSULATION_THICKNESS_M` 设置共享屋面层。候选构建在冻结副本上为目标表面单独复制构造和材料。屋面保温 50、75、100 mm 取自模型原有的敏感性范围。外墙试验使用既有保温代理，在登记外墙保留原有层次的前提下插入新层。屋面、外墙和运行控制均为模型敏感性试验，参数依据保存在 `configs/cases/`。

#### 整栋改造验收

新批次每轮从同一冻结基准出发，统一给整栋施加一项措施及一组参数。模型构件清册、覆盖数和参数一起冻结，评价热区可以只选一个。候选 OSM 与提交给 EnergyPlus 的 IDF 均核对全覆盖，拒绝缺项、重复对象和超范围参数。既有局部试验沿其原契约读取。

| 措施 | 全范围依据 |
|---|---|
| 桃源外窗 | 141 扇外部固定或可开启窗，统一 SHGC，各窗原 U 值和可见光透射率保持 |
| 桃源屋面保温及高反射屋面 | 29 个外露屋面，分别统一保温厚度或最外层太阳吸收率 |
| 荔园阳台遮阳 | 28 个登记的阳台遮阳面，按代表层倍率对应 172 个阳台。每个位置都依据阳台轮廓和朝向延长外缘，保留其高度和宽度 |
| 桃源阳台遮阳 | 登记模型缺少可核对的全楼阳台轮廓及关联遮阳面，当前批次不开放 |

桃源整栋验收批次 `20261210012235` 只评价 B518。首轮实际求解输入覆盖 141 扇外窗，第二轮实际求解输入覆盖 29 个外露屋面，均完成候选 OSM 和实际 IDF 回读。高反射屋面的独立构建同样通过 29 个屋面的 OSM 和转译 IDF 回读。桃源两轮记录（本地 `.studies/20261210012235/state.json`） · 高反射屋面覆盖记录（本地 `workbench/building-scope-accept-reflective_roof/candidate.json`）

荔园使用登记模型的 PixelCounting。整栋验收批次 `20261210121309` 在 Mac 图形环境中完成同条件断电基准和候选。遮阳深度由 1.2 m 调至 1.8 m，候选 OSM 与实际 IDF 均回读 28 个代表阳台；R01 阳台门的受晒比例在本次断电窗内持平。荔园整栋遮阳记录（本地 `.studies/20261210121309/state.json`） · 图形环境与立面修正记录（本地 `../models/liyuan_2_tower/FACADE_CORRECTION_20261025.md`）

后续桃源在 12 月 10 日基准上，以模型实际选案交替试验整栋外窗玻璃与屋面保温。轮次分别保留 OSM、实际 IDF 覆盖数、SET 指标和前轮引用。批次完成状态与预算以项目进度索引为准。 逐轮本地证据（本地 `.studies/20261210211839/state.json`） · 项目进度（本地 `../docs/项目进度与文件索引.md#四agent-与工程验收`）

```bash
.venv/bin/python -m unittest agent.tests.test_building_retrofits -v
.venv/bin/python -m agent.tests.integration.verify_multimeasure_batch
.venv/bin/python -m agent.tests.integration.verify_building_balconies
```

#### 复跑命令

在仓库根目录执行。单措施脚本保存候选登记、候选 OSM、实跑 IDF、ERR／SQL、物理输出摘要及 HI／SET。更换候选编号可以发起新的独立试验。指定与既有记录完全相同的编号时可复核原产物。下表的局部工程试点用于验证物理机制，整栋批次按上方命令另行验收。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
.venv/bin/python -m agent.tests.integration.verify_multimeasure_batch
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures window_glazing Window_F05_B518 .35 b518-registry-glazing-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures roof_insulation 'Surface 814' .075 b518-registry-roof-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures wall_insulation 'Surface 811' .05 b518-registry-wall-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures window_shading Window_F05_B518 .6 b518-registry-shade-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures reflective_roof 'Surface 814' .30 b518-registry-reflect-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures natural_ventilation 'B518 Open Window Ventilation' 1 b518-registry-vent-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures precooling TZ_F05_B518 22 b518-registry-pre-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures recooling TZ_F05_B518 22 b518-registry-re-01
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures roof_pv 'Surface 814' .5 b518-registry-pv-01 --baseline-id b518-retrofit-physics-pv-01
.venv/bin/python -m agent.tests.integration.verify_pcm_mechanism --id pcm-native-mechanism-replay
```

历史局部措施验收批次 `20261209210359` 用同一冻结基准。第一轮外窗 SHGC 0.70 → 0.35，第二轮屋面保温 30 → 75 mm。第二轮规划输入包含首轮评价文件、指标变化和物理输出，当时仍有未试的外窗选项。两轮均完成实际求解输入回读和 HI 对照。固定规划器响应便于复现决策顺序。批次记录（本地 `.studies/20261209210359/state.json`） · 第二轮规划输入（本地 `.studies/20261209210359/planner-input-2.json`）

桃源单措施对照使用同一天气、14 天连续预运行、2026 年 8 月 9 日 00:00–24:00 断电及 72 小时恢复。下表 HI／SET 为超限度时相对基准变化，负数表示下降。每个试验文件中可追到分项指标、原始数据和实际模拟输入。

| 措施与实现 | 生效证据 | HI／SET 变化（°C·h） | 结果文件或待补条件 |
|---|---|---:|---|
| 外窗玻璃 `glazing.py` | 单层 SimpleGlazing 绑定、SHGC／U 值／可见光透射率、共享窗核验；本窗断电平均透射太阳辐射 421.88 → 124.43 W | −25.93／−14.49 | 玻璃证据（本地 `workbench/b518-registry-glazing-01/experiments/outage/measure-acceptance.json`） |
| 屋面保温 `roof_insulation.py` | `Surface 814` 关联 B518，30 → 75 mm，原构造另 28 个表面未动；记录内表面传导热流 | −17.68／−9.32 | 屋面证据（本地 `workbench/b518-registry-roof-01/experiments/outage/measure-acceptance.json`） |
| 外墙保温 `wall_insulation.py` | `Surface 811` 外抹灰下增加 50 mm 保温，核对原有各层及共享表面；内表面传导热流变化可追溯 | −5.28／−2.77 | 外墙证据（本地 `workbench/b518-registry-wall-01/experiments/outage/measure-acceptance.json`） |
| 外遮阳 `window_shading.py` | 北向目标窗安装 0.6 m 水平板，OSM 和 IDF 核对几何与关联空间。断电期该窗受晒比例及透射太阳辐射均持平 | −1.00／−0.52 | 遮阳证据（本地 `workbench/b518-registry-shade-01/experiments/outage/measure-acceptance.json`）。该工况未观察到目标窗的遮阳收益 |
| 高反射屋面 `reflective_roof.py` | 最外层太阳吸收率 0.45 → 0.30，断电平均屋面外表面温度 36.93 → 33.79°C | −11.90／−6.28 | 反射屋面证据（本地 `workbench/b518-registry-reflect-01/experiments/outage/measure-acceptance.json`） |
| 辐射制冷表面 | 桃源现有屋面仅提供整体太阳吸收率与长波热吸收率 | 待验证 | 需要产品在 8–13 µm 及带外波段的发射率、太阳反射率、天空长波边界及外表面换热分项。候选方法是以外表面热平衡的附加长波通量实现经校验的光谱修正，用外表面温度、天空净长波和传导热流的时序区分反射与辐射效果 |
| 可控自然通风 `natural_ventilation.py` | 登记模型的 B518 可开窗与 0.6 ACH 等效流量，叠加室内外温差 1°C 启闭条件，实际断电平均换气 0.242 → 0.113 ACH | +1.14／+0.19 | 通风证据（本地 `workbench/b518-registry-vent-01/experiments/outage/measure-acceptance.json`）。原有开窗日程保持，真实空气流量未经实测 |
| PCM `phase_change_material.py` | 原生最小试验箱，两侧同用 CondFD；公开示例的温度—焓曲线令一个节点穿越 20–20.5°C 且节点半层热容量峰值由约 12,768 升至 1,116,855 J/(m²·K) | 独立试验箱 +0.02／−0.09 | 最小模型（本地 `workbench/pcm-native-mechanism-04/acceptance.json`）。使用 [EnergyPlus 温度—焓示例](https://bigladdersoftware.com/epx/docs/25-1/input-output-reference/group-surface-construction-elements.html#materialpropertyphasechange)。待取得桃源候选产品的温度—焓或熔凝曲线、导热系数、密度、厚度及适用位置，核验登记模型的局部求解配置 |
| 屋面光伏 `roof_pv.py` | B518 屋面有效电池覆盖 50%，逆变器断电侧 AC 为 0 kWh，复电后 72 h 输出 44.93 kWh AC | 0.00／0.00 | 光伏证据（本地 `workbench/b518-registry-pv-01/experiments/outage/measure-acceptance.json`）。停电期间模型仍报告阵列端 DC 16.72 kWh，逆变器未向负荷供电。评价停电供冷还需孤岛逆变、储能或调度和实际负荷覆盖证据 |
| 预冷 `timed_cooling.py` | 8 月 8 日 21:00–24:00 改为 22°C，时段平均显冷量从 0 升至 1.94 kW，断电期制冷为 0 | −57.85／−27.94 | 预冷证据（本地 `workbench/b518-registry-pre-01/experiments/outage/measure-acceptance.json`） |
| 复冷 `timed_cooling.py` | 8 月 10 日 00:00–03:00 改为 22°C，对照与候选实际显冷量、功率和复冷时间持平 | 0.00／0.00 | 复冷证据（本地 `workbench/b518-registry-re-01/experiments/outage/measure-acceptance.json`） |

1. **C1 / 规划与上下文。** `research/planner.py` 通过 `llm/client.py` 取得结构化行动，`research/context.py` 组合 `prompts/research.md`、实验契约和本轮证据，按需加载已批准的 Skill。记录模型配置、提示版本、实际使用的 Skill 版本及给 LLM 的证据范围。
2. **C2 / 实验入口。** `research/application.py` 连接实验图与真实服务，`research/store.py` 保存最小候选、作业、结果和额度记录。CLI 与 TUI 共用模型选择、启动和状态入口。
3. **C3 / 两轮验收。** 在终端选桃源、确认契约、启动批次。每轮都能看到提案、实际改动、当前情景、指标变化与出处。第二轮引用第一轮的结果 ID。终态报告与实际仿真和额度一致。

## D. 运行管理与恢复验收

| 模块 | 开发与故障注入 | 通过条件 |
|---|---|---|
| `research/store.py`、`tools/` | 持久请求键、输入指纹、预算事务。测试同键同参、同键异参、两个提交争用同一额度 | 同键同参找回旧作业，同键异参拒绝。只承认已获准的额度预留 |
| `energyplus/simulation.py` | 记录进程与产物身份，测试运行超时、取消和结果不明 | 取消后确认进程退出并结算。未知状态保留在途记录，核查前无重复启动 |
| `research/graph.py`、`research/application.py`、CLI/TUI | 增加恢复及取消入口，模拟入账后图尚未保存即退出、运行中重启、完成后尚未收取 | 恢复按请求键或 `job_id` 对账。重开界面能查看历史轮次，评价失败时可使用合格产物重算 |
| `tests/integration/` | 从正常入口重跑两轮，查询状态、复核预算、校验文件及结果引用 | 从配置和账本能重放已登记行动，证据能独立复查，状态与实际产物相符 |

## E. 验证跨模型、跨目标复用

桃源已用深圳典型气象年运行 8,760 h，并比较同一基准及候选的占用过热。正式试验还须核对年度输入、阈值依据和能耗与负荷的输出覆盖。 全年试算账本（本地 `.studies/20261209233617/state.json`）

1. **E1 / 年度指标。** 布置具有全年输入和完整输出的测试情景。用 `metrics/annual.py` 核对全年能耗、累计供热与供冷负荷、峰值负荷的对象、单位、周期及聚合方式。
2. **E2 / 独立模型。** 用 `energyplus/native.py` 登记一份模型和随附资源，跑匹配的 IDF／epJSON 与天气，读出年度指标。在一项获准参数上实现原生模型改造及回读检查。验收更换模型与任务配置后，沿同一应用入口和循环完成候选、运行、比较及报告。
3. **E3 / 论文实验。** 为桃源和荔园分别冻结热韧性、长期情景与评价配置。先测耗时、失败率、人工干预与调用消耗。固定策略、数值优化及 Agent 通过同一工具接口运行。正式比较按原项目的 `docs/研究总纲.md` 完成基准和规则验收，并核查反馈消融各入口的可见范围。

## 研究阶段验收记录

真实仿真与历史产物复算放在 `tests/integration/`，按阶段显式运行。研究阶段验收记录代码版本、契约版本、运行命令、输入或测试夹具、预期行为、实际结果及证据位置，并据此更新阶段状态。数据与运行规则见[项目架构](ARCHITECTURE.md)。

## 面向论文的开发顺序

目前处于 C 已有真实闭环、D 在做可靠性验证、E 仅有案例试点的阶段。正式论文实验采用[实验 SOP](EXPERIMENT_SOP.md)，与工程验收分别编号。先解决选案依据与实验可比性，再增加策略复杂度。

| 顺序 | 开发工作 | 进入下一步的证据 |
|---|---|---|
| 1 运行可审计 | 检查冻结候选数，按 ID 去重，区分阶段和求解尝试。用锁和作业状态识别驱动中断。保留每次选案输入和已执行方案 | 试跑可核对轮数、候选与实际覆盖、状态、重试、降级、时间、前轮反馈和产物。附 十轮试跑报告（本地 `../docs/auto_research/AutoResearch十轮试跑.md`） |
| 2 恢复与计量 | 在计划落盘后、提交成功但未保存 run 引用时、仿真中、指标落盘后、评价中和批末预存时分别强制退出。按稳定请求键找回作业，拒绝同键异参。对断网、无效 ID、空输出和配额不足做注入测试 | 完成的求解不重复启动。失联可查、可继续或明确停止。独立记录求解尝试、模型逻辑请求、服务端重试、输入输出 Token、缓存、人工干预与时长。缺失用量标记未知，不能填零 |
| 3 统一论文指标 | 从同一 SQL 导出室温、HI、SET。实现室温主指标、最不利空间汇总、工料与成本约束。研究者确认阈值、费用口径和验证事件 | 手算样例、阈值边界、删失、代表层、复电后再超限和独立复算一致。规划目标、计算结果、排序与图表使用同一规则。无造价证据不参与等造价排名 |
| 4 对照入口 | 在选案层接入人工表单、数值策略、完整反馈和屏蔽反馈。统一候选 ID、执行器和计费规则。把可见证据构造与评价分开 | 同条件、同预算、同失败处理。注入带标记的虚构性能，在屏蔽组全部请求、文件入口、错误和历史中均不可见。用同一轨迹回放验证 |
| 5 对照演练与冻结 | 单任务四组各 4 轮，输出可行值曲线、费用与执行日志。按预算和方差修订样本量，保留未用于调试的验证事件 | 通过一次离线复核与一次真实作业恢复后冻结版本、指标、预算和数据切分，登记后再启动正式任务 |
| 6 按证据扩展 | 若候选过少，优先扩充有整栋适用证据且可报价的措施。组合另测冲突、顺序与联合生效。跨批迁移、多智能体单独设置增益检验 | 逐措施有构造、物理诊断、效果与费用证据。没有独立留出任务时只报告探索性结果 |

### 一次迭代怎么验

1. 从故障批次的契约、状态和事件复现问题。先核对基准与求解产物，明确是请求、执行、物理量、指标或解释失效。保留原证据，另建测试。
2. 选择最小改动位置。新增整栋措施在措施模块和注册项提供枚举、构件原值读取、应用、回读和诊断。校验非法参数、不适用对象、遗漏、共享构造与非目标修改。新提示或反馈格式需版本化，旧批恢复继续使用冻结格式。
3. 离线回归后取已完成批次做只读复算。新提交的模型或情景再跑真实求解。重放历史决策不计作新模型决策。涉及正式研究目标变化时重新冻结基准与契约。
4. 审计时区分 `action=call`、返回事件和状态观察。查看 `repeat_payloads`、相同候选、未配对调用、暂停、模型重试与估值来源。相同工具处理不同候选属于正常流程。若在同一轮同一输入上无新证据，暂停排查，禁止自动追加预算。
5. 比对契约、OSM 和实际 IDF 覆盖记录，再复算 SQL。综合分改善不能代替物理诊断。保存带版本的测试结果、未解决事项和下次验收标准。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
node --check ui/web_static/app.js
.venv/bin/python -m agent.tests.integration.replay_planner_evidence 20261217020505 --after 5
.venv/bin/python -m agent.research.batch_audit 20261217020505
.venv/bin/python -m agent.research.batch_audit 20261217020505 --thermal-csv
```

十轮试跑沿用原版模型证据格式。试跑期间发现全楼最低 SHGC 被模型误作评价房间原值。新批次 v2 增加原值分布及热区对应构件，保留最近一轮完整解释和旧轮结构化比较，按请求留档。旧契约兼容、真实模型构件取值、输入保存与历史裁剪走离线回归。新格式能否改善决策需要另做在线对照。批次审计依据已有的覆盖回执和输入输出哈希，独立重做几何核对应运行措施模块的验证器。

## 12 月 17 日开发验收与下一轮门槛

先读整栋验收报告（本地 `../docs/auto_research/README.md`）。本次是开发集内的物理与系统检查。正式方法对照继续沿用上面的预算和隔离要求。

| 项目 | 实现及本次验证 | 继续开发的验收条件 |
|---|---|---|
| P0 中断恢复 | `outage_study.py` 先写提交意图和批末候选。真实 20261217031135 在提交后丢失引用，重启找回同一作业。单测覆盖计划、在途等待、已有指标、评价失败、下一轮方案预存和参数漂移 | 对进程被强杀、磁盘满、断电重启等逐项做实机注入。分别记录业务调用和实际求解数，正式预算按尝试结算 |
| P0 兜底与计量 | 默认暂停，显式授权后仅选案错误能转参考策略。无效 ID、空回复、配额、网络、错误证据均有测试。模型评价失败保留确定性说明。事件记录模型请求、重试、耗时、回传用量与缓存 Token | 在线按服务商账单核实用量，空缺保持未知。正式对照锁住策略，降级另列 |
| 读模 | `inspection.py` 按内容复用 OSM 解析，`glazing.py` 复用构造索引。`building_summary.py` 归纳空间邻接、外表面及朝向。按冻结版本回放历史前缀并检查屏蔽组 | 保持候选与单位完整。另做模型决策准确率和成本对照 |
| 组合与速度 | `physics_matrix.py`、`matrix_job.py`、`compare_fidelity.py`。九组真实工况，四组原步长核对。浏览器实测参数数量、显示和后台脱离。停止后以原参数恢复 | 扩展前按不同天气、断电起点和代表层验证排序稳定性。计时分冷启动、并发、缓存和复核，禁止把步长变化报告为等精度加速 |
| 指标与成本 | `objectives.py` 支持最不利热区、完整单项与组合报价及预算过滤。仅用开发阈值复算，造价测试使用单测夹具 | 确认阈值与独立观测、采购可行性和报价后再开展等成本对照 |
| 记忆与消融 | `memory.py` 归档、冻结、追溯、屏蔽、防串批。反馈组使用白名单，隐藏结果的请求中不应出现标记值。历史 v1 可恢复，新建迁移组跳过已试 ID | 独立封存测试任务。按相同实际求解预算比较启用、关闭及人工预登记组。新规则单独版本化，退化则保留旧规则 |

### 复跑顺序

从仓库根目录执行。单元测试无需外部模型 API。后两条命令读取已有本地账本。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
node --check ui/web_static/app.js
git diff --check
.venv/bin/python -m agent.tests.integration.replay_planner_evidence 20261217020505 --after 5
.venv/bin/python -m agent.research.batch_audit 20261217031135
```

真实故障注入需要一个**新建、已完成基准准备、尚未执行候选的一轮参考批次**。执行 `.venv/bin/python -m agent.tests.integration.recover_outage <批次ID>`。脚本在提交成功、保存 run 引用前退出，再启新驱动，核对提交数、作业文件身份、指标与完成轮数。该操作会运行一次真实候选。

物理试验的复跑入口在[实验 SOP](EXPERIMENT_SOP.md)。新增措施时，单项的适用性、执行器、材料和物理诊断先在独立模块及注册项通过。原生矩阵需要独立证明目标材料没有外溢、组合顺序相容和两种步长结果有效，不能自动继承单项许可。

两栋新版的 OSM、OSW、参数、IDF 和 SQL 与版本清单的指纹均一致。跨批规则 v2 已在 20261217160558（本地 `../docs/auto_research/transfer_audit.json`） 完成一次新候选求解并再次归档。批次审计只统计主循环，组合任务另按每份报告的 `cache_hit`、`solver_s`、`elapsed_s` 和 `outputs` 计量。

## 配对学习与计量验收 · 2026-12-18

- 修改策略前锁定学习来源、目标、预算、主指标和强规则参照。只改 `research/transfer_policy.py` 中的策略时，新建研究目录，禁止复用旧实验名覆盖结果。保持 `decide` 无文件访问，只返回允许的动作及预测。执行端必须先写动作再查询物理观察，未知、重复动作均终止。
- 用 `python -m unittest agent.tests.test_transfer_campaign` 检查负反馈、五批隔离、决策顺序、改写已存观察、重复和越界、缺失 Token、页面路由。兼容服务上的用量尾包与默认完成即退出分别由 `test_chat_agent.py` 覆盖。仓库根目录执行 `.venv/bin/python -m unittest discover -s tests -p 'test_*.py'` 和 `node --check ui/web_static/app.js`。本次 153 项通过。
- 加速回归须分别计原步长冷启动、粗步长冷启动、从 SQL 重算、仅核验归档重放。检查九组同输入的指标、诊断、审计和原始输出哈希逐项一致。多进程耗时之和不能代替墙钟时间。首个试点结果见 五批记录（本地 `../docs/auto_research/ty1218/README.md`）。
- 启动 `.venv/bin/python -m agent web`，点击「Time & Tokens」。默认展开当前批次，逐轮核对时间、输入、输出和缓存计数。HTTP 测试覆盖首页、`/usage`、`/usage.css` 和 `/api/usage`。Codex 开发任务可显式执行 `.venv/bin/python -m agent.ui.usage_board --capture-turn --export /private/tmp/research-usage.html`，同一任务重复采集只更新同一个计数快照。未提供本地线程计数器时去掉采集参数。不要用字数估算账单。
- 断电研究批次的 Chat Completions 默认请求末尾用量包。不兼容的 profile 可设置 `LLM_STREAM_USAGE=0`。额外读取一个事件，可能受流空闲超时影响。TUI 默认关闭，保留收到结束帧立即结束的行为。Responses 读取终帧用量。此改动通过本地模拟协议测试，未核对在线账单。

### 当前离线回归

按 [README](README.md#安装与启动) 安装后，从仓库根目录执行。`tests/` 位于仓库根目录。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

登记本地模型的验收环境通过 163 项。干净检出时通过 160 项，另有 3 项因缺少本地建筑模型而跳过。真实求解、在线模型和独立案例验证分别记录在各自的验收中。

### 工作台命名与界面验收

- 新建 Web 批次时，ID 与显示名统一使用上海时间 `YYYYMMDDHHmmss`。用途另存为可选英文 `state.description`，不写入冻结实验契约。旧批次只修正显示元数据，保留 ID、目录、契约、事件和引用。
- 首页、批次管理与用量页使用同一批次标题。切换语言只改变界面文案。检查中英文、窄屏、键盘焦点、减少动态效果、请求中和错误状态。复用 `style.css` 的控件高度、字号、间距、圆角与状态色。

### 规划证据变更

按[离线验证](RESEARCH_HARNESS.md)检查同一历史前缀、候选一致性、屏蔽组隔离、模拟前登记和原始记录不变性。只读回放不得调用在线模型、提交仿真或向原批次写活动。新增字段必须区分未观测与零值。
