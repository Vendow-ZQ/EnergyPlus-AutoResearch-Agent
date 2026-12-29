# EnergyPlus AutoResearch Agent

用大语言模型提出改造假设，由程序核验并执行 OpenStudio / EnergyPlus 仿真，从实际求解输入和结果检查每轮决策。

## 启动

使用 Python 3.12。在独立仓库根目录执行以下命令。若从论文工作区启动，在外层目录把安装命令的 `-e .` 改成 `-e ./agent`。已有环境可直接启动。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m agent web
```

打开 [研究计划](http://127.0.0.1:8765/#planner)。终端交互用 `python -m agent tui`，查看命令用 `python -m agent --help`。配置文件位于源码根目录，作为子模块使用时即 `agent/`。

- 仿真需安装 OpenStudio CLI、匹配的 EnergyPlus，并在[模型库](models/README.md)登记模型、天气和依赖。可用 `OPENSTUDIO_CLI` 指定可执行文件。
- 调用模型时通过环境变量或本地 `.env` 提供 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`。模型配置见 [llm/config.py](llm/config.py)。
- `.sessions/` 保存对话，`.studies/` 保存批次与契约，`workbench/` 保存运行证据。文件保存在本地。模型选案与反思会向配置的模型服务发送必要的实验摘要。详见[记忆的使用](EXPERIMENT_SOP.md#记忆的使用)。

## 选择入口

| 目的 | 操作和边界 |
| --- | --- |
| 研究计划 Planner | 选择已有研究或新建。默认名称为「住宅热韧性改造措施」加本地日期 YYYYMMDD。选模型、天气、热区、SET 指标和断电时段，填写研究目标、可选措施与 LLM。开始计划时自动匹配或准备基准。勾选指标决定模型关注点和结果卡片，综合分仍按五项计算 |
| 实验设计 Orchestrator | 选择研究计划，约束批次、轮次、每轮方案、步长和并发上限。模型选择实验设计工具，按冻结候选生成契约。可指定方法做对照 |
| 实验执行 Executor | 选择实验设计和批次，查看排队、运行和完成状态。检查首轮后启动真实仿真。按已核验方案和热区看指标与温度曲线。变化百分比和曲线对比使用同批、同步长的已核验原状方案。后续选点在整轮结算后完成 |
| 研究记忆 Memory | 从右上角进入，回看所选研究的历史版本、假设、来源和批次结果。重做沿用研究名称、原工况和授权，读取同一研究下已完成且通过核验的观察，重跑记录不增加独立证据 |
| 资源消耗 Time & Tokens | 按研究、计划、设计、批次、轮次、Run 逐级查看有效耗时、模型请求、仿真累计时间与 Token。≈ 为本地估算，缺失计数显示为 —。无模型调用时计 0。并行任务的仿真时间相加，不能与有效耗时再相加 |
| 设计实验 | 聊天工具 `list_retrofit_options` 查询权限，`build_registered_retrofit` 构建已登记候选，`plan_retrofit_experiments` 只生成设计表 |

新建整栋实验使用[参数化玻璃库](configs/cases/glazing_parametric.json)。U、SHGC、VT 各取三个等距水平，27 组中有 23 组通过当前等效模型筛查。桃源 1227 R6、荔园 1227 R4 的固定 U、SHGC 对照中，VT 未改变断电 SET、全年电表或理想冷热负荷。两版新实验仅搜索 9 个 U × SHGC 组合，每组保留通过筛查的最高 VT。其他版本仍使用完整候选库，历史方案可回读。Low-E、超白等名称说明性能原型，不指向厂商或具体镀膜构造。旧产品库保留用于复核冻结记录。[参数与检查命令](EXPERIMENT_SOP.md)

### 三层自主实验框架

各批首轮保留原状对照，后续轮次沿用它。新设计中标记「复用基准」的原状引用同工况、同步长的已核验结果，只复核 SQL 和指标，计一个方案位，新增求解次数为零。旧设计、改变步长的对照和显式重跑仍按原要求求解。

执行时若进度请求连续两次遇到网络错误，页面会提示重连并保留上次状态。恢复后提示自动消失。可从实验实况和各方案回执核对后台进度，无需重复提交。

计划、设计和执行页左侧共用实验实况。基准准备记录沿用单项实验日志，每项研究的事件独立保存在 `workbench/autoresearch/<study>/campaigns/<id>/events.jsonl`。CH/EN 切换界面语言，新计划及其设计使用创建计划时的语言，历史记录保留原文。

「查看研究计划」和「查看实验设计」分别读取已保存的 `agenda.json` 与 `program.json`。研究者查看业务内容，下一层读取结构化字段。可暂停、继续和重做，重做生成新版本。暂停在安全节点生效，已发出的请求和仿真可收尾，继续时无需重复提交。关闭标签页不影响后台任务。服务重启时若计划或设计中断，可从原研究重新发起。执行页的暂停作用于本次设计的全部批次。执行结束后，重跑批次复用采样种子与策略，重跑轮次只使用该轮已登记的方案，新结果独立保存。

工作台以研究为入口，基准作为底层仿真环境。一次研究可有多批实验，每批多轮。同批轮次串行，轮内多个 Worker 可并行。在线计划与设计各请求一次支持工具调用的模型，批次与版本总结可能追加请求。可以显式选择本地固定规则测试链路。模型调用失败时保留错误，不会自动改用规则启动实验。总结失败可单独退回标明来源的本地统计。详见[操作说明](EXPERIMENT_SOP.md#web-操作)与[决策边界](ARCHITECTURE.md#研究决策与执行权限)。

研究记忆和资源消耗共用 `/api/research-tree?family=<研究 ID>`。两页切换保留所选节点。各版本按 ID 关联，同名研究互不合并。资源先按事件归属统计，再逐级汇总。重跑计入消耗，基准及反思的「其中」行已包含在上层，不能重复加总。

每个完成核验的原始批次生成一份轮次与批次总结，全部批次完成后再重写设计、计划和研究结论。在线模式下，N 个批次通常增加 N + 1 次模型请求。快照保存在对应版本的 `memory/<批次 ID>.json` 和 `memory/revision.json`，保留证据引用与校验信息。重做时最多读取三个符合条件的历史版本。重跑不参与总结，打开页面不会为旧记录补发模型请求。

计划和设计的工具参数只列本次授权的措施 ID。计划阶段会将唯一匹配的中英文措施名还原为 ID，合并同一假设中的重复项，并在实验实况记录变更。不同假设可以复用同一措施。模型返回未授权措施时，错误会标明假设编号、问题值和可用 ID。可在原研究重新开始计划，复用已就绪的基准。刷新时，若上次停在失败的计划且已有成功的重做版本，工作台会打开新版本。


工作台的后端入口为 [campaign.py](research/autoresearch/campaign.py)，回归测试见 [test_campaign.py](tests/test_campaign.py)。独立 Python 研究循环使用 [run_research](research/autoresearch/__init__.py)。运行 `.venv/bin/python -m unittest discover -s agent/tests -p 'test_autoresearch.py' -v` 可在论文工作区离线检查固定规划、换向、指定行并行、预算和反馈隔离。示例见[测试](tests/test_autoresearch.py)，无需 API 密钥或新仿真。

真实适配器需已准备且指纹匹配的纯断电 SET 批次。以下函数示意如何用固定规划做一次四格对照，调用时会提交实际求解。传入该批冻结的一个窗 ID 和一个屋面 ID。若无可用基准，先在 Web 新建并准备基准，保留旧批原始证据。

```python
from agent.research.autoresearch import DesignBatch, FixedPlanner, ResearchIntent, run_research
from agent.research.autoresearch.native import native_orchestrator


def compare_pair(study_id, glass, roof):
    intent = ResearchIntent(
        hypothesis="外窗与屋面联合改造对 SET 超限度时存在交互",
        evidence_required="同条件基准、窗、屋面和组合",
        limitations="只检验冻结事件与评价热区",
        next_step="核对四份回执及分区度时后判断交互",
        factors=("window_glazing", "roof_insulation"), max_runs=4,
    )

    def design(intent, state):
        return DesignBatch(method="factorial", rows=((), (glass,), (roof,), (glass, roof)))

    coordinator = native_orchestrator(study_id, [glass, roof], design=design,
                                      budget=4, workers=2, minutes=10)
    result = run_research("交互初筛", FixedPlanner((intent,)), coordinator, max_rounds=1)
    return result, coordinator.folder
```

检查 `result.context.history` 中的拒绝原因、未核验任务与 SET 综合分，按任务 ID 查回执和分区指标。Python 入口提供原始观测，Web 在四项齐全时另算分数交互项。两者均不自动生成机理结论。详细约束见[三层框架](ARCHITECTURE.md#三层框架与迁移边界)。

桃源 R6 可在论文工作区运行 `.venv/bin/python -m agent.tests.integration.verify_l1 --prepare`，准备 1 分钟基准，再按 10 分钟步长分别串行和双并发实算四组。需要支持 PixelCounting 的图形环境。已有同条件基准时改用 `--study 批号`。详见[复现实验](DEVELOPMENT_SOP.md#三层框架回归)。

### 桃源内阳台模型

工作台从模型清单识别 1227 内阳台校准工作流，核对求解输入指纹和构件。后续新建实验默认选中 `taoyuan_20261227_r7`（15 mm 屋面保温，压缩机反馈系数上限 0.43）。两栋夏季断电实验统一使用 10 分钟气象、热区步长和 SET 评价。R7 暂保留 23 个玻璃候选，R6 的 VT 验证仅适用于原指纹。荔园推荐选择 `liyuan_20261227_r4`（noon，统一设备和蓄热，按房号控制），支持整栋玻璃、外遮阳和阳台板改造。模型清单以 preferred_experiment_baseline 标注，两版均保留旧版，supersedes 在列表中取消前版推荐，不修改历史包。桃源 R5 为 `distributed_loads`，早期 `low_plugs` 试跑仅保存在本地 `workbench/inner-check/`。选择本版自带天气、卧室热区（如 `TZ_F05_B518`）、2026-08-09 零点断电 24 小时，可使用外窗玻璃、屋面保温、外墙保温、高反射屋面、外遮阳和内玻璃门通风。每轮整栋执行一项。

- 130 间宿舍的外窗常开一半，净开口 1.4 × 2.1 m。玻璃替换只覆盖左右重叠窗扇的等效区域与公共外窗，不改虚拟开口和内门。水平挑檐按三个相邻窗面分段覆盖整个窗洞。
- R6 通过 `list_ventilation_strategies` 获取 8 个策略 ID，交给 `build_registered_retrofit`。同一候选分别运行 baseline 和 candidate，保持天气、评价卧室及情景相同。0 或 12 点起，持续 24、48、72 或 168 小时，天气须覆盖前 14 天和恢复 72 小时。R5 保留 8 月 9 日零点起 24 小时的三种原策略。
- R6 在实际断电期间可选常关、夜开（20 点至次日 8 点）、常开，或逐间比较上一步卧室与内阳台的温差（大于 0、1、2 °C）、比焓、温度与含湿量（同时较低）。达到相等边界时关门，复电后释放控制。阈值是试验设定。保留基础双向换气和外窗风压热压通风。开关门通过附加混合流量表达，门的传热和透光面积不变。
- R6 分钟复核使用模型内置气象、14 天前运行和 72 小时恢复。通风在论文工作区运行 `.venv/bin/python -m agent.tests.integration.verify_r6_controls 新目录`，再以相同参数加 `--option door-v1-cooler` 求解，最后加 `--verify-only` 比对。可同时指定 `--day 2026-08-10 --hour 12 --hours 48`。已有配对在本地 `workbench/door-r6/{midnight,noon}/`，分别用 `door-v1-cooler` 和 `door-v1-enthalpy`，复核加 `--baseline base-current`。各自 `paired.json` 记录两间门的流量复核和 B518 的 SET。
- R5 在论文工作区运行 `.venv/bin/python -m agent.tests.integration.verify_inner_balcony agent/workbench/inner-new --pixel` 可在新目录逐项复核。脚本使用原始 1 分钟气象和步长，将求解期限定为 14 天前运行、1 天断电与 3 天恢复。已有完整输出可加 `--verify-only`。该检查不调用语言模型。
- `--pixel` 需要可用的图形环境。基准与六项措施统一使用 PixelCounting 512，核对实投算法、三个窗面的受晒率与透射功率。默认多边形裁剪在内阳台可能测不到挑檐的直接响应。不得将不同阴影算法的结果混作一组。本次选定版的实投输入、SQL 与验收摘要位于本地 `workbench/inner-r5/`，可用上述命令将目录换成 `agent/workbench/inner-r5` 并加 `--verify-only` 复核。

### 整栋固定外遮阳

`list_exterior_shading` 从注册 OSW 的种子 OSM 读取室外墙上的固定窗与可开启窗，按所在空间的平移和转角换算到建筑坐标。它按墙面、窗台、窗顶和相邻端点组合连续窗面。每块窗面设置一段水平板，每个窗洞只在两端设置侧板。评价热区不缩小改造范围。门和内窗不计入外窗。遇到斜窗、天窗、非矩形窗、重复窗面、无法解析的归属或有歧义的既有窗板时，停止构建并检查输入。几何校验不代替结构、风荷载、通风阻力或采光审查。

按 `option_id` 和同期模型摘要调用 `build_registered_retrofit`。比较水平挑檐、双侧竖板与等深组合，深度分别为 0.4、0.6、0.8 m。深度为选中方向的**最终总挑出长度**。已匹配的板原位调深，缺少的板新增，其余板件保留。荔园已有窗顶板和侧板，所以只调水平板时侧板仍然存在。荔园的阳台板改造是独立措施。

基准与改造用同一候选的两个 case 配对，请求受晒率时统一使用 PixelCounting 512，求解后检查 EIO。整栋逐窗核对 OSM、实投 IDF 及新旧遮阳板清单。日常诊断按评价区选窗，下面的跨模型验收另取全部外窗逐时受晒率和透射功率。

在论文工作区用 `.venv/bin/python -m agent.tests.integration.shade_matrix build` 生成三组输入，在支持图形的主机上用同一解释器运行 `-m agent.tests.integration.solve_shade_matrix`，然后分别运行 `-m agent.tests.integration.shade_matrix audit` 和 `-m agent.tests.integration.shade_matrix report`。脚本复用已完成的本地目录，重新试验前保留并移走旧目录。证据在 `workbench/shade-matrix/`，每个模型的 `base/` 是配对基准，`results.csv` 和 `summary.json` 汇总各案。各取自带天气的 8 月 9 日 0 点断电 24 小时，前运行 14 天、复电后 72 小时。桃源保留 1 分钟步长，荔园保留 10 分钟步长。太阳辐射按实际建模窗面累计，不展开代表层倍率。SET 仅代表所选卧室。

外墙保温用 `list_wall_assemblies` 查全楼的 9 个热工研究候选。选 ID 如 `wall-v1-mw-60`，交给 `build_registered_retrofit`。外墙在砌体外新增一层，屋面替换原有保温层。[外墙选材与限制](EXPERIMENT_SOP.md#外墙保温做法库-v1) · [桃源复跑命令](DEVELOPMENT_SOP.md#外墙保温验收)

屋面保温用 `list_roof_assemblies` 按模型和断电情景查整栋做法。选一个 ID（如 `roof-v1-mw-75`）交给 `build_registered_retrofit`，附基准摘要、假设与理由。Web 新批次也可直接选。三种板材各有三档总厚度，[物性来源与对照设计](EXPERIMENT_SOP.md#屋面保温做法库-v1)列出可比条件。

新断电搜索与学习只采用 SET。历史批次按原契约复查。整栋改造范围与用于评分的房间分别登记。

[实验与复核](EXPERIMENT_SOP.md) · [代码架构](ARCHITECTURE.md) · [开发与测试](DEVELOPMENT_SOP.md) · [论文与实验记录](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)
