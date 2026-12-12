# Agent 模型库

本目录保存 Agent 可读取的本地 EnergyPlus 和 OpenStudio 模型。每个版本使用 `models/<model_id>/<revision>/`。建筑 ID 和版本名使用英文字母、数字、点、下划线和连字符，以英文字母或数字开头。模型文件和依赖由本地工作区管理。

## 放入模型

- **单个 IDF、epJSON 或 OSM**可直接放在版本目录顶层。目录中只有一个受支持的入口文件时，Agent 自动发现它。
- **OpenStudio 工作流**把 `.osw` 作为入口，按其引用放置 `.osm`、EPW、Measures 和外部文件。工作流和清单中的路径使用版本内的相对路径。
- **多入口、嵌套入口或历史求解输入**使用版本目录顶层的 `manifest.json` 明确登记。

```json
{
  "title": "荔园 2 栋",
  "entry": "model.osw",
  "solver_input": "solver/in.idf",
  "dependencies": ["inputs/schedule.csv"]
}
```

`entry` 必填。`title`、`solver_input`、`weather`、`dependencies` 可选。OSW 中的天气引用由工具直接读取，独立 IDF 或 epJSON 可以在清单中用 `weather` 声明 EPW。其他外部文件可在 `dependencies` 登记。存在多个版本时需选定版本。

读取 OSM 需要 `openstudio`。读取 IDF 需要匹配版本的 `energyplus`，程序会查看 `ENERGYPLUS_EXE`、PATH 和本机 OpenStudio 随附的 EnergyPlus。epJSON 可直接读。字段单位、默认值和对象引用使用与输入版本匹配的 EnergyPlus schema，工具会报告是否加载了 schema。

打开 TUI 后可以输入「列出有哪些建筑模型」或「读取荔园 `TZ_F09_R03` 的实际求解输入，给出显热和湿容量倍率及出处」。`source` 读取源模型，`solver` 读取指定版本已登记的求解输入，二者的返回值都带文件和阶段信息。
