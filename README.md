# EnergyPlus AutoResearch Agent

用大语言模型提出改造假设，由程序核验并执行 OpenStudio / EnergyPlus 仿真，从实际求解输入和结果检查每轮决策。

## 启动

使用 Python 3.12。在独立仓库根目录执行以下命令。若从论文工作区启动，在外层目录把安装命令的 `-e .` 改成 `-e ./agent`。已有环境可直接启动。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m agent web
```

打开 <http://127.0.0.1:8765>。终端交互用 `python -m agent tui`，查看命令用 `python -m agent --help`。配置文件位于源码根目录，作为子模块使用时即 `agent/`。

- 仿真需安装 OpenStudio CLI、匹配的 EnergyPlus，并在[模型库](models/README.md)登记模型、天气和依赖。可用 `OPENSTUDIO_CLI` 指定可执行文件。
- 调用模型时通过环境变量或本地 `.env` 提供 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`。模型配置见 [llm/config.py](llm/config.py)。
- `.sessions/` 保存对话，`.studies/` 保存批次与契约，`workbench/` 保存运行证据。这些目录以及模型输入只保存在本地。

## 选择入口

| 目的 | 操作和边界 |
| --- | --- |
| 跑单项 | Web 新建批次，选定建筑版本、天气、断电事件、评价热区与预算。准备基准后，每轮从冻结清单选一项。暂停后可继续 |
| 设计实验 | 聊天工具 `list_retrofit_options` 查询权限，`build_registered_retrofit` 构建已登记候选，`plan_retrofit_experiments` 只生成设计表 |
| 验证组合 | 从已完成的适用批次打开“研究证据”。外窗与屋面双因素矩阵修改经审计的 IDF，独立执行与计费 |
| 复查结果 | “研究积累”查看同条件与跨日期证据。“时间与用量”区分服务端用量和估算。回放只复用已有结果 |

新断电搜索与学习只采用 SET。历史批次按原契约复查。整栋改造范围与用于评分的房间分别登记。

[实验与复核](EXPERIMENT_SOP.md) · [代码架构](ARCHITECTURE.md) · [开发与测试](DEVELOPMENT_SOP.md) · [论文与实验记录](https://github.com/Vendow-ZQ/Thermal-Resilient-Agent)
