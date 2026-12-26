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
