# Agent AutoResearch

本目录是建筑改造 Agent 的开发入口。首个工程用例为桃源屋面保温。系统从实验契约启动，循环提出措施、构建候选、运行仿真、计算指标并据此选择下一轮。

| 文档 | 用途 |
|---|---|
| 本页 | 查文件结构、代码入口、依赖和产物位置 |
| [项目架构](ARCHITECTURE.md) | 查四层职责、数据接口、循环、作业状态和执行边界 |
| [分期开发 SOP](DEVELOPMENT_SOP.md) | 查开发顺序、模块交付物、测试和验收条件 |

论文研究问题、案例验收及对照实验原则见原项目的 `docs/研究总纲.md`。方案背景、框架选型和文献调研见 `docs/Agent实验框架.md`。下文的 `models/`、`scripts/`、`Experiment/` 和 `docs/` 路径相对原项目工作区，实际仿真和历史产物通过原项目访问。[原项目仓库](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)

## 文件结构

「现有」表示仓库已有实现，「计划」表示后续按 SOP 创建，「生成」表示运行产物。下面的树同时给出开发目录及它依赖的仓库位置。

```text
Dissertation/
├── agent/
│   ├── README.md                       文件结构与入口
│   ├── ARCHITECTURE.md                  技术架构与数据接口
│   ├── DEVELOPMENT_SOP.md               分期开发与验收
│   ├── .gitignore                        排除本机凭证、缓存与数据库
│   ├── requirements.txt                 Python 依赖 [现有]
│   ├── model_client.py                   模型连接、配置及错误转换 [现有]
│   ├── chat_session.py                   可续接的终端文本对话 [现有]
│   ├── contracts.py                      实验契约、模型行动、工具结果 [计划]
│   ├── graph.py                          决策、分派、等待、收取、结束 [计划]
│   ├── context.py                        模型摘要、反馈和预算视图 [计划]
│   ├── cli.py                            实验启动、查询、恢复和取消 [计划]
│   ├── tools.py                          工具入口、领域校验和作业准入 [计划]
│   ├── model_ops.py                      参数映射、候选构建、回读与误改检查 [计划]
│   ├── simulation.py                     场景 OSW、仿真进程及产物核验 [计划]
│   ├── evaluation.py                     SQL 读取、情景指标与约束比较 [计划]
│   ├── store.py                          实验事实、作业、预算与事件 [计划]
│   ├── configs/                          可提交的实验配置 [计划]
│   │   └── taoyuan_roof_mock.json          首期离线用例
│   ├── tests/                            单元测试和模拟闭环 [计划]
│   │   ├── test_contracts.py
│   │   ├── test_graph.py
│   │   ├── test_model_ops.py
│   │   ├── test_evaluation.py
│   │   ├── test_store.py
│   │   └── integration/                   需真实依赖或历史产物的验收
│   └── .sessions/                        本机数据库 [生成]
│       ├── chat.sqlite3                   默认文本会话
│       └── experiments/<study_id>/
│           ├── graph.sqlite3              实验图检查点
│           └── ledger.sqlite3             领域账本
├── scripts/modeling/
│   ├── run_model_experiment.py            参数副本及建模与仿真入口 [现有]
│   └── run_preserving_history.py          OpenStudio 运行与保留历史 [现有]
├── models/taoyuan_11a_b_l0/
│   ├── inputs/、scripts/                  参数、天气和 Ruby 建模 [现有]
│   └── experiments/agent/<study_id>/      Agent 实验产物位置 [计划]
└── Experiment/Baseline/
    ├── run_round1.py                      断电情景准备与运行 [现有]
    ├── analyze_round1.py                  断电及恢复指标计算 [现有]
    └── runs/                              已有基准产物与审计
```

## 使用入口

当前可以从包含 `agent/` 的仓库根目录查看文本会话入口。示例使用该根目录下已安装 Agent 依赖的 `.venv`。文本会话复用已配置的模型，支持按会话 ID 续接。实验入口随开发新增，真实仿真需要原项目工作区的模型、天气及工具。

```bash
.venv/bin/python -m agent.chat_session --help
```

首期开发从 `contracts.py`、`graph.py`、模拟配置和对应测试开始。实验 CLI 随模块接入提供 `run`、`status`、`resume` 和 `cancel`，其中恢复和取消以作业管理验收为准。[开发 SOP](DEVELOPMENT_SOP.md)

基准模型、历史断电批次和原始输出留在原目录，配置以版本和指纹引用。每次新运行写入独立产物目录，按候选、作业和实际尝试关联。模型凭证沿用本机配置，产物与配置示例仅记录模型标识和公开运行参数。
