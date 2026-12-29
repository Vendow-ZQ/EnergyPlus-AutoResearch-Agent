# 开发与验收

## 开发与验收流程

本节适用于 `agent/` 的每次改动。[Architecture](ARCHITECTURE.md#依赖边界) 定义模块边界和兼容规范，[README](README.md#选择入口) 提供文件落点与运行入口。调整模块边界或数据接口时，代码、受影响的测试和文档在同一改动中交付。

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

## 离线回归

在已安装依赖的独立仓库根目录运行。论文工作区根目录执行时，将 `tests` 换成 `agent/tests`，将 `ui/` 换成 `agent/ui/`。

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
for file in ui/web_static/*.js; do node --check "$file" || exit 1; done
```

离线测试使用临时目录或已有模型清单。检查跳过项，尤其是本机没有登记案例时。前端变更还应在实际工作台检查新建、暂停、恢复、结果切换与用量展示。语法检查只验证文件能否解析。

### 三层框架回归

**研究工作台。** 在论文工作区运行 `.venv/bin/python -m unittest agent.tests.test_campaign -v`。覆盖授权、结构化工具调用、同条件记忆、批次并发、整轮结算、失败隔离、契约篡改、跨轮交互对照和四种设计工具。模型返回和热仿真使用测试替身。

2026-12-30 在桃源 R7 基准 `20261230015333` 的本地隔离副本中，通过浏览器选择本地固定规则、授权玻璃与屋面，打开计划与设计报告，再提交 1 批 1 轮、4 行、2 个 Worker、种子 42 的消融实验。核对真实求解、文件指纹、评分交互、曲线与运行记录。随后从同一计划重做 2 行 LHS 设计，核对基准引用的 `solver_s=0`、组合行的独立求解与旧版四行结果互不覆盖。用当前记忆格式从核验回执重建隔离副本的统计摘要，不追加求解。旧版 R6 的计划缺少 `report_metrics` 时按五项读取，已用既有回执验证，保留原文件不变。

页面回归时从 `/api/research` 确认版本状态，再检查 `/api/research-tree` 返回研究层级。分别进入记忆和资源消耗，展开同一次运行核对结果与计量。若静态资源已更新但新接口返回 404，先确认服务进程的版本。检查在途生成请求和研究锁后才切换服务。

2026-12-30 措施校验回归通过 271 项离线测试及前端脚本语法检查。测试覆盖工具参数按授权枚举、名称匹配、重复项记录、越权拒绝与原研究重做。另复用桃源 R7 批次 `20261230015333` 的已核验基准，调用一次 DeepSeek-V4.1-Flash-1214。浏览器可查看六条单项假设和一条窗玻璃与屋面保温的组合假设。未发起设计或求解，未验证假设中的物理预期。

2026-12-30 使用桃源 R6 批次 `20261229183232` 的隔离副本，从浏览器选本地固定规则，只开放窗与屋面，选择贝叶斯优化、1 批 2 轮、每轮 2 项、2 个 Worker、10 min 步长、种子 42。实际完成四项 EnergyPlus 求解并验收回执。组合均缺同参数的两项单改，工作台标明缺口。由记忆页沿用授权，下一项研究读取一份核验记录并生成两批 LHS 契约，未提交这两批。此检查验证前后端、设计工具与执行路径，未在线调用模型或测定研究方法收益。

同一隔离副本另以 1 min 步长运行外墙保温 `wall-v1-mw-40` 单项，核对提交模型、工况、改造覆盖和连续 24 小时的断电输出。单项验证独立于上述 10 min 搜索，不混合比较得分。

**历史 Web 回归。** 在论文工作区运行 `.venv/bin/python -m unittest agent.tests.test_research_web -v`。替换物理求解，覆盖 HTTP 提交、批次锁、非法参数、取消、部分失败、只读 Python 会话、回执与整轮证据不一致。浏览器检查研究计划、实验设计、实验执行和右上角的研究记忆与资源消耗。仅浏览历史和预览不能计为真实求解。

在论文工作区运行 `.venv/bin/python -m unittest discover -s agent/tests -p 'test_autoresearch.py' -v`。在独立工程根目录去掉 `agent/` 前缀。先用假执行器核对按行派工、乱序回传、拒绝整轮、失败和预算、证据引用、取消、屏蔽与换向。真实验收另用同一有效契约的串行和并发任务，逐项比对输入、物理响应、SET 与回执，不能把离线桩计作新增求解。

2026-12-29 初版三层入口 8 项离线测试通过，全套 244 项通过，Web 脚本语法检查通过。用旧批 `20261223173359` 的存档 IDF 独立检查 10 min 输入准备、计算函数序列化和两组窗屋面组合的 EnergyPlus 转换回读，均通过。旧批当前适配器或诊断指纹不符，`20261228173607` 的阴影条件与当前设置不符，原生入口按预期拒绝。

**2026-12-29 工作台验收。** 含本地模型和独立专项的工作区通过 251 项测试。浏览器检查中英文、窄屏、草稿选项联动、已结算与部分失败回执、单项实况和报告、记忆与用量。另在临时副本对批次 `20261229183232` 直接调用 Web 的 POST 和 GET 处理器，使用真实后台进程与 EnergyPlus。沙箱内图形服务不可用，取消后在支持 PixelCounting 的环境重新启动。10 分钟、并发上限 4 的四项均核验通过，逐行评分与串行账本完全相等，源批次状态文件逐字节不变。未验证 Web 的 1 分钟全轮、LLM 多轮规划或跨楼迁移。

**桃源 R6 实机对账**使用[验收脚本](tests/integration/verify_l1.py)。在可用本地图形环境下执行下列命令之一。保留 PixelCounting 512、原始运行期和断电控制。若基准与环境指纹不匹配，应重新准备，保留原始批次。

```bash
.venv/bin/python -m agent.tests.integration.verify_l1 --prepare
.venv/bin/python -m agent.tests.integration.verify_l1 --study 20261229183232
```

两条命令均会实算八次。第一条还会创建批次并准备基准，准备过程遵循 Web 基准的指纹复用规则。默认四组用 10 min 筛选步长，`--minutes 1` 可切换至原步长，届时原状还需与 1 min 基准实投 IDF、物理审计及指标一致。两组共用冻结契约和固定设计，分别使用独立会话，关闭方案缓存。按求解调用起止时间核对实际重叠。计时覆盖从进入 `run_research` 到整轮结算，排除基准准备、适配器装配和事后对账。

只有全部回执通过，实投 IDF、EPW、求解器指纹匹配，断电审计、指标、诊断和 SQL 的 `ReportDataDictionary`、`Time`、`ReportData` 逐行一致，且按时间和热区复算的断电 SET 完全相等，才在并发会话下写出 `serial-parallel.json`。作业日期和运行耗时等元数据不参与比较。若失败，先查对应会话 `ledger/round-1/` 的单项回执与 `artifacts/` 下的求解日志。

2026-12-29 桃源 R6 验收中，默认预热上限下屋面单改产生 5 条严重错误，执行器拒收，整组未纳入对照。10 min 内阳台筛选统一将留空的最大预热日数设成 100，保留显式设置和原收敛容差。重新实算后四组串并行一致。计时使用单调时钟，另记每项系统时钟与单调时钟测得的耗时差。若任一项相差超过 1 秒，脚本仍对账物理结果，跳过加速比。详见[论文侧实机记录](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent/blob/main/docs/auto_research/README.md#桃源-r6-串并行验收)。

## 复核已有证据

以下命令从论文工作区根目录执行。需要本地批次、冻结输入和运行目录。前两项输出可与论文仓库的 `ty17-policy-replay.json` 和 `ty17-acceptance.json` 比对。缺少历史原件时保留缺项记录。

```bash
.venv/bin/python -m agent.research.policy_benchmark docs/auto_research/ty1218
.venv/bin/python -m agent.tests.integration.ty17_acceptance
.venv/bin/python -m agent.tests.integration.replay_planner_evidence 20261217020505 --after 9
.venv/bin/python -m agent.research.batch_audit 20261223173359
```

规划证据变更应回放同一历史前缀，核对候选和反馈可见范围。回放不应写回原批次、调用在线模型或启动求解。固定请求记录与实验产物分别核验。原协议的计费、评分和结果不能被新规则追溯改写。

## 物理集成验收

以下操作可能写入候选并启动求解。使用指定的历史环境复核，或选择新的独立 ID 开展试验。真实求解与离线测试分别报告。

```bash
verify_ty17() {
  .venv/bin/python -m agent.tests.integration.verify_taoyuan_measures "$@" --revision taoyuan_20261217_031115 --baseline-id ty17-v1-reference
}
verify_ty17 wall_insulation 全楼外墙 .05 ty17-v1-wall_insulation --whole
verify_ty17 reflective_roof 全楼外露屋面 .30 ty17-v1-reflective_roof --whole
verify_ty17 window_shading 全楼外窗水平挑檐 .60 ty17-v2-window_shading --whole
verify_ty17 natural_ventilation '全楼宿舍断电开窗（0.6 ACH 假设）' 1 ty17-whole-natural_ventilation --whole
verify_ty17 natural_ventilation 'B518 Open Window Ventilation' 1 ty17-v1-natural_ventilation
verify_ty17 roof_pv 'Surface 814' .5 ty17-v1-roof_pv
verify_ty17 precooling TZ_F05_B518 22 ty17-v1-precooling
verify_ty17 recooling TZ_F05_B518 22 ty17-v1-recooling
.venv/bin/python -m agent.tests.integration.verify_pcm_mechanism --id ty17-pcm-cell-repeat
.venv/bin/python -c 'from agent.research.physics_matrix import confirm_variant; print(confirm_variant("20261223173359", ["window_glazing-acee28af33b472","roof_insulation-ff34c77d821812"])["delta"])'
```

新增措施验收先在 energyplus 注册 prepare/apply/verify、整栋发现、member_baseline、诊断输出和 required_scenario。确认对象无缺失、重复、越界或共享副作用。再通过真实冻结批次、聊天 ID 构建、OSM、转译、实际 IDF、供电、机制、SET 和失效样本。单项注册不授予组合权限。措施边界见[代码架构](ARCHITECTURE.md)。

遮阳另用 `python -m agent.tests.integration.ty17_shading_check` 和加 `--alternate` 的同一命令核对算法敏感性。两者使用实际输入副本，按 10 min 步长检查全窗诊断量。

单项通过后，组合仍需验收对象冲突、操作顺序、对照完整性和非目标副作用。对照及计量规则见[实验操作](EXPERIMENT_SOP.md)。

## 屋面保温验收

在 Dissertation 根目录执行。模型、气象、软件版本与旧归档必须匹配。原步长用登记 OSW。10 分钟筛选另需本地已审计的 `base-55faf423fefb0b03-7548517a/ty17-v1-reference`，原始 IDF、气象或求解器不符时停止，不能用模拟数值填补。

```bash
.venv/bin/python -m unittest agent.tests.test_roof_boards agent.tests.test_roof_retrofit
.venv/bin/python -m agent.tests.integration.verify_roof_boards --all
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures roof_insulation 全楼外露屋面 0.075 ty17-board-mw75 --revision taoyuan_20261217_031115 --whole --product-id roof-v1-mw-75 --baseline-id ty17-board-ref-2 --run-id outage-2 --timeout-seconds 7200
```

1. 调用 `list_roof_assemblies`，传 `{"model_id":"taoyuan_11a_b_l0","revision":"taoyuan_20261217_031115","outage_date":"2026-08-09","start_hour":0,"outage_hours":24}`。确认 29 片外露屋面、9 个 ID。重复厚度对应不同物性。测试未登记厚度、越界物性、漏选、混合构造、误改邻层、历史合同、同材料方向判断与无热流数据时的拒绝。
2. 聊天用返回的 `baseline_sha256`、`option_id` 和原五个参数，加上 `plan_id`、`hypothesis`、`reason` 调用 `build_registered_retrofit`。用同一 candidate_id 及不同 run_id 调用 `run_experiment_simulation`，分别指定 baseline、candidate。保持断电参数一致，仿真工具的 start_hour 为字符串 "00"，指定相同 zones。完成后计算双方指标并调用 `evaluate_retrofit`。Web 使用冻结选项、共享情景输出和独立回读。
3. 在候选记录及实投 IDF 中逐面核对保温位置、四项物性、热区与其他构件。确认 130 个制冷代理区断电审计、零电耗、无严重错误。审查日志警告。B518 对应 Surface 814，积分断电热流并复查 SET。记录无差异与不利效果，不能以是否改善作为程序正确性的判断。
4. 10 分钟直接改 IDF 的筛选与 1 分钟 OSM 路线分别留档。前者比对全量 epJSON，后者核验 OSM、转译和实际 IDF。不同步长不得拼成一组对照。重复原步长验收使用新的候选及基准运行编号以启动新求解。相同编号仅用于复查已有记录。

### 桃源筛选记录

TY17、2026-08-09 零点断电 24 h、B518，EnergyPlus 25.2.0。10 分钟步长，48 天运行期，29 片屋面。实投 IDF 经 epJSON 对照，十组原始 SQL 均复读，130 个制冷代理区通过审计，断电期间整楼电耗为零。按 SET 超 30°C 的度时（°C·h）列出观测值。基准 50.30。

|板材|50 mm|75 mm|100 mm|
|---|---:|---:|---:|
|EPS|42.89|38.43|35.99|
|XPS|39.86|36.15|34.13|
|岩棉|43.46|38.81|36.23|

Surface 814 的正向传导积分从基准 19.38 降至岩棉 75 mm 的 6.98 Wh/m²。该面 18–06 净量从 +14.70 变为 −25.61 Wh/m²，不能假设热流符号固定随昼夜切换。75 mm XPS 和 100 mm 岩棉的超限度时差仅 0.08 °C·h，未证明差异超过步长和材料参数不确定性。十组均为 0 严重错误、7 条警告，包括地温范围、计量表及报告变量问题，逐组保留 err。该组结果只用于该版本与情景的筛选，不能推至 R5、其他房间或实楼。

本地证据目录 `agent/workbench/ty17-boards/4dafee3fb78e418cb0e785c724228724/`。查看 `report.json` 的物性、求解器摘要、分区指标与断电审计，`comparison.json` 的热流积分与指标差，逐案目录的 `in.idf`、`solver.log`、`eplusout.err`、`eplusout.end`、`eplusout.sql`。以下命令从 SQL 重算并检查文件摘要。

```bash
.venv/bin/python -m agent.tests.integration.verify_roof_boards --review workbench/ty17-boards/4dafee3fb78e418cb0e785c724228724
```

原步长岩棉 75 mm 的构建记录位于 `agent/workbench/ty17-board-mw75/candidate.json`。两套输入分别在 `agent/workbench/base-55faf423fefb0b03-7548517a/experiments/ty17-board-ref-2/simulation/` 和 `agent/workbench/ty17-board-mw75/experiments/outage-2/simulation/`。R5 仅验证候选发现，49 片屋面、原保温 20 mm、9 个可选 ID。


### 原步长复核

首次 `ty17-board-ref` 与 `outage` 在 1800 秒超时，未计入。复用同一候选，新编号与时限见上方命令。基准与改造均完整跑完，断电 1440 个一分钟区间，整楼断电期电耗为零。回读 OSM 与实际 IDF 各确认 29 片目标屋面绑定岩棉 75 mm（λ 0.041、ρ 120、c 840），其余 1270 个绑定未改变。EnergyPlus 两组均无严重错误，基准 7 条警告，候选 8 条，新增一项为名义未使用构造。OpenStudio 日志有 measure.xml 元数据校验提示。屋面热流与 SET 输出完整。

|TY17 B518，1 分钟|基准|岩棉 75 mm|
|---|---:|---:|
|SET 超限度时 °C·h|51.886|40.145|
|SET 峰值 °C|33.982|33.397|
|首次超限 h|3.00|4.33|
|超限时长 h|21.00|19.67|
|恢复时间 h|0.667|0.50|
|Surface 814 正向传导积分 Wh/m²|18.64|5.35|

见 `agent/workbench/ty17-board-mw75/experiments/outage-2/measure-acceptance-set.json`。超限度时下降 11.741 °C·h（22.63%），与 10 分钟筛选的下降 11.486 °C·h 方向一致。仅复核了这一对，未校准整库排序。开发回归 `.venv/bin/python -m unittest discover -s agent/tests -p 'test_*.py'` 通过 218 项，两个前端脚本通过 Node 语法检查。

## 外墙保温验收

使用本地登记的桃源 `taoyuan_20261227_r6`、原始 EPW 和 OpenStudio 3.11 / EnergyPlus 25.2。在 Dissertation 根目录执行。新求解请更换候选目录名和 baseline-id，两项原步长实验须共用同一 baseline-id 和脚本版本，筛选也可使用该基准。下例复查的是早期筛选，使用其原始 r6-wall-ref，重跑时改用新基准和当次打印的目录。复查不修改旧合同或既有候选。

```bash
.venv/bin/python -m unittest agent.tests.test_wall_boards agent.tests.test_roof_boards
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures wall_insulation 全楼外墙 0.06 r6-wall-mw60 --revision taoyuan_20261227_r6 --whole --product-id wall-v1-mw-60 --baseline-id r6-wall-ref2 --run-id outage2 --timeout-seconds 7200
.venv/bin/python -m agent.tests.integration.verify_taoyuan_measures wall_insulation 全楼外墙 0.08 r6-wall-mw80 --revision taoyuan_20261227_r6 --whole --product-id wall-v1-mw-80 --baseline-id r6-wall-ref2 --run-id outage2 --timeout-seconds 7200
.venv/bin/python -m agent.tests.integration.verify_wall_boards --baseline-id r6-wall-ref2 --workers 3
.venv/bin/python -m agent.tests.integration.verify_wall_boards --baseline-id r6-wall-ref --review workbench/r6-walls/be704f53b4db4c0db8df6f71ad175acd
.venv/bin/python -u -m agent.tests.integration.verify_wall_boards --trace workbench/r6-walls/be704f53b4db4c0db8df6f71ad175acd --acceptance workbench/r6-wall-mw60/experiments/outage2/measure-acceptance-set.json workbench/r6-wall-mw80/experiments/outage2/measure-acceptance-set.json
```

1. 聊天入口 `list_wall_assemblies` 接收 `{"model_id":"taoyuan_11a_b_l0","revision":"taoyuan_20261227_r6","outage_date":"2026-08-09","start_hour":0,"outage_hours":24}`。查原有层序、218 片外墙、九个不同 ID 以及固定厚度、固定材料两组对照。确认 `construction_approved=false`。R5、TY17 另查各自清单。原 30、50、75 mm 代理层仅供历史合同复现。
2. 使用发现返回的 option_id、baseline_sha256 加上原五项参数、plan_id、hypothesis 和 reason，调用 `build_registered_retrofit`。禁止自由传入四项热物性。聊天用同一 candidate_id 分别跑 baseline 和 candidate，设不同 run_id，配置相同 zones 与事件，start_hour 用 "00"。调用 `evaluate_retrofit` 的 when_ready 等待配对结果。Web 使用冻结选项和统一输出集合。
3. 1 分钟验证检查候选 OSM、转译 IDF 和实际求解 IDF。新层位于外抹灰与砌体之间，逐片验证原层序、四项物性、绑定和热区，检查其余构造用户未受影响。实际投递记录在 `agent/workbench/r6-wall-mw60/experiments/outage2/`，模型与构建回执见 `agent/workbench/r6-wall-mw60/candidate.json`。
4. 十分钟筛选从同一原步长控制 IDF 出发，按气象元数据及逐记录检查还原 10 分钟 EPW。验证墙体构造无其他用户，仅修改步长和在原构造中插入指定层，EnergyPlus 复转 epJSON 后与预期全量比较。各方案独立求解，十组均需核验电网日程、零断电电耗、130 个制冷代理区、完整 SET 和热流时序、零严重错误。保留 in.idf、solver.log、eplusout.err、eplusout.end、eplusout.sql 与 summary.json。复查用当次打印的目录替换示例路径，从 SQL 重算并核对摘要。
5. 统一检查 2026-08-09 00:00 起 24 小时，恢复观察 72 小时。Surface 1483 关联 TZ_F05_B518_Balcony，读该面的传导热流。评分对象为 TZ_F05_B518。正负向分别积分，按当地时钟 06–18、18–06 给出净量。SET 超 30°C 度时以候选减基准报告，负值代表减少。筛选与原步长各自配对。不得用单面热流代表整栋或将微小差异解释为确定排名。

### 桃源 R6 全楼外墙单措施筛选

10 分钟步长的 SET 超限度时（°C·h），B518 卧室基准 52.810。各列厚度为新增层厚度。

|材料|40 mm|60 mm|80 mm|
|---|---:|---:|---:|
|岩棉板|51.731|51.520|51.846|
|岩棉带|51.282|51.186|51.836|
|泡沫玻璃板|51.960|51.390|51.987|

原始记录在 `agent/workbench/r6-walls/be704f53b4db4c0db8df6f71ad175acd/report.json`。十组 SQL 重算与首轮结果一致，每组 7 条警告、0 个严重错误。警告涉及地温、计量表和卧室窗透射太阳辐射输出等，未用缺失变量推断机理。岩棉板从 40 到 80 mm，阳台外墙内侧正向传导积分从 89.65 降至 83.74、79.78 Wh/m²，基准为 120.05 Wh/m²。三种材料在此步长均出现 80 mm 的卧室超限度时高于 60 mm 的现象。

用 `--trace` 读取断电前 10 分钟、首个 10 分钟及全事件均值。卧室空气温度、平均辐射温度、湿度和阳台换气次数采用热区步长，两区混合风量单独报告首小时和事件均值。筛选中岩棉板 60 与 80 mm 断电前室温分别为 23.54 与 23.89 °C。各模型都从事件前开始运行，断电起点已包含改造效应。不能把 SET 差值全部归因于事件期间的外墙传热。

### 桃源 R6 原始 1 分钟步长复核

同一原始气象、事件与 10 分钟 SET 评分间隔。初次 80 mm 提交期间断电脚本发生变更，配对检查拒绝跨版本比较。保留旧记录，三组都用相同版本重新求解。以下使用 `agent/workbench/base-bb58f9f528c71c7c-0bff672f/experiments/r6-wall-ref2/` 与 `agent/workbench/r6-wall-mw{60,80}/experiments/outage2/measure-acceptance-set.json`。验收脚本现会在提交外墙候选前复查基准环境。

|指标|基准|岩棉板 60 mm|岩棉板 80 mm|
|---|---:|---:|---:|
|SET 超限度时 °C·h|56.306|55.785|55.723|
|较基准变化 °C·h|0|−0.521|−0.583|
|峰值 SET °C|34.530|34.500|34.497|
|首次超限 h|1.50|1.50|1.50|
|超限时长 h|22.50|22.50|22.50|
|恢复时间 min|20|20|20|
|Surface 1483 向内传导 Wh/m²|117.29|82.01|78.47|
|同面反向传导 Wh/m²（带符号）|−135.89|−125.75|−125.09|

两项均核对 218 片墙，OSM 其余 2407 个绑定和求解 IDF 其余 2536 个绑定不变。每组均核查 130 个制冷代理热区，1440 个断电分钟整楼电耗均为零。基准 7 条、候选各 8 条警告，候选多一项未使用构造，均无严重错误。原步长 80 相对 60 mm 减少 0.062 °C·h，筛选反而增加 0.326 °C·h。两级计算的气象时间分辨率也不同，无法单独归因于求解步长。不得据此宣布最佳厚度或以粗筛排序淘汰邻近方案。其余七项仅完成筛选。开发回归通过 233 项，前端 app.js 和 context.js 通过 Node 语法检查。

同筛选目录的 `paired-state.json` 保留两级 SQL 指纹及温湿度、辐射和通风摘要。原步长断电前十分钟卧室温度依次为 24.730、24.728、24.728 °C，60 与 80 mm 的起点差异远小于筛选。断电期间平均气温依次为 31.676、31.646、31.643 °C。此对照仅支持本事件的判断。
