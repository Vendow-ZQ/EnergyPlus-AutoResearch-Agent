import {installContext} from "./context.js";
import createMarkdown from "./markdown-it-15.0.3.mjs";
import {enhanceSelect, syncSelect} from "./select.js";

const markdown = createMarkdown({html:false, breaks:true}).disable("image");
const $ = (id) => document.getElementById(id);
const languageKey = "autoresearch.language";
let language = localStorage.getItem(languageKey) === "en" ? "en" : "zh-CN";
const t = (zh,en) => language === "en" ? en : zh;
const translated = (labels,value) => labels[value]?.[t(0,1)] || value || "—";
const roundLabel = (round) => t(`第 ${round} 轮`,`Round ${round}`);
const referenceStrategy = () => t("参考策略 · 本地规则","Reference strategy · Local rules");
const staticTranslations = ["textContent","aria-label","placeholder"].flatMap(attribute=>
  Array.from(document.querySelectorAll(attribute === "textContent" ? "[data-en]" : `[data-en-${attribute}]`), node=>{
    if (attribute === "textContent") return {node,attribute,zh:node.textContent,en:node.dataset.en};
    return {node,attribute,zh:node.getAttribute(attribute),en:node.getAttribute(`data-en-${attribute}`)};
  }));

function applyLanguage() {
  document.documentElement.lang = language;
  for (const {node,attribute,zh,en} of staticTranslations) {
    if (attribute === "textContent") node.textContent = t(zh,en);
    else node.setAttribute(attribute,t(zh,en));
  }
  const button = $("language-toggle");
  button.setAttribute("aria-pressed",String(language === "en"));
  button.lang = language;
  button.setAttribute("aria-label",t("切换到英文","Switch to Chinese"));
  document.querySelectorAll("select").forEach(syncSelect);
}

const statusText = {
  ready:["准备就绪","Ready"], running:["运行中","Running"], queued:["排队中","Queued"], preparing:["准备中","Preparing"],
  completed:["已完成","Completed"], failed:["失败","Failed"], cancelled:["已停止","Stopped"], stopping:["正在停止","Stopping"],
  paused:["已暂停","Paused"], planned:["已规划","Planned"], prepared:["已改模","Model ready"], waiting:["待结果","Awaiting results"],
  simulating:["仿真中","Simulating"], reviewing:["评价中","Reviewing"], timed_out:["运行超时","Timed out"],
  interrupted:["进程中断","Interrupted"], verified:["已核验","Verified"], saved:["已保存","Saved"], computed:["已计算","Calculated"],
  already_computed:["已复用指标","Metrics reused"], already_saved:["已复用记录","Record reused"], already_verified:["已复用候选","Candidate reused"],
  improved:["改善","Improved"], worsened:["变差","Worsened"], unchanged:["持平","Unchanged"], censored:["观测窗截尾","Censored"],
  unavailable:["不可用","Unavailable"], evaluated:["已评价","Evaluated"], already_evaluated:["已复用评价","Evaluation reused"],
  translated:["已翻译","Translated"],
  retrying:["正在重连","Reconnecting"],
};
const activityText = {
  status:["批次状态","Batch status"], thinking:["模型请求","Model request"], reasoning:["模型推理","Model reasoning"],
  summary:["推理摘要","Reasoning summary"], plan:["Plan · 计划","Plan"], observe:["Observe · 观察","Observe"],
  answer_delta:["模型输出","Model output"], simulation:["仿真进度","Simulation progress"],
  model_retry:["模型重连","Model reconnect"],
};
const phaseText = {
  baseline:["运行断电基线","Running outage baseline"], annual_baseline:["运行全年基线","Running annual baseline"],
  annual:["运行全年候选","Running annual candidate"], baseline_ready:["基准已就绪","Baseline ready"],
  reviewing_previous:["分析已有结果","Reviewing prior results"], planning:["生成实验假设","Generating hypothesis"],
  planning_next:["提出下一轮假设","Planning the next round"], candidate:["执行候选实验","Running candidate"],
  checking_inputs:["准备仿真输入","Preparing simulation inputs"], simulating:["EnergyPlus 求解","Running EnergyPlus"],
  auditing:["核验模拟结果","Auditing results"], translating:["翻译模型","Translating model"],
  checking_solver_inputs:["核验求解输入","Verifying solver inputs"], evaluating:["计算对照指标","Calculating comparison metrics"],
  finished:["已结束","Finished"],
};
const phaseLabel = value => phaseText[value]?.[t(0,1)] || "";
const retrofitEnglish = {
  "该外窗属于冻结的整栋改造范围。":"This window is in the fixed whole-building retrofit scope.",
  "该外露屋面及其保温层属于冻结的整栋改造范围。":"This exposed roof and its insulation are in the fixed whole-building retrofit scope.",
  "该外露屋面属于冻结的整栋改造范围。":"This exposed roof is in the fixed whole-building retrofit scope.",
  "同一断电条件下提高断电热韧性综合指数，另报告其他已选指标的权衡。":"Improve resilience under the same outage conditions and report trade-offs for the other selected metrics.",
  "回读实际构造后与冻结基线对比断电热韧性综合指数。":"Verify the applied construction and compare the resilience score with the fixed baseline.",
  "改善所选热区的断电热韧性，改造范围为 ":"Improve outage resilience in the selected zones. Scope: ",
  "登记外墙、空间及保温代理物性已核对。":"Exterior walls, spaces and proxy insulation properties verified.",
  "按各立面外法线从窗顶边向外挑出。":"Project outward from each window head along the facade normal.",
  "既有阳台轮廓、楼层倍率及邻接阳台门均已确认。":"Existing balcony outlines, floor multipliers and adjoining balcony doors verified.",
  "可开启窗和宿舍一一对应，走廊独立通风不变。":"Each dorm room has one operable window. Corridor ventilation is unchanged.",
  "超限度时":"Degree-hours above threshold", "超限时长":"Exceedance duration", "断电峰值":"Outage peak",
  "首次超限时间":"Time to first exceedance", "复电后恢复时间":"Post-outage recovery time",
  "全楼宿舍断电开窗（0.6 ACH 假设）":"All dorm rooms during outages (0.6 ACH assumed)",
  "全楼外窗水平挑檐":"All window overhangs", "全楼外窗":"All exterior windows",
  "全楼外露屋面":"All exposed roofs", "全楼阳台":"All balconies", "全楼外墙":"All exterior walls",
  "外窗玻璃":"Window glazing", "屋面保温":"Roof insulation", "外墙保温":"Wall insulation",
  "高反射屋面":"Reflective roof", "外遮阳":"Window overhang", "阳台遮阳":"Balcony shading",
  "可控自然通风":"Controlled natural ventilation", "预冷":"Precooling", "复冷":"Post-outage cooling",
  "并网屋面光伏":"Grid-tied roof PV", "桃源 11A 栋 B 座":"Taoyuan 11A Block B", "荔园 2 栋":"Liyuan Block 2",
};
const retrofitTerms = new RegExp(Object.keys(retrofitEnglish).join("|"),"g");
function localizeMeasure(text) {
  if (language !== "en" || typeof text !== "string" || !/\p{Script=Han}/u.test(text)) return text;
  return text
    .replace(/全楼 (\d+) 扇外窗统一采用 SHGC ([\d.]+)，各窗保留原 U 值和可见光透射率。/g,
      "Set SHGC to $2 for all $1 windows, preserving U-values and visible transmittance.")
    .replace(/全楼 (\d+) 个外露屋面统一加厚至 ([\d.]+) mm。/g,"Increase insulation to $2 mm on all $1 exposed roofs.")
    .replace(/将全楼 (\d+) 个外露屋面的外表面太阳吸收率统一设为 ([\d.]+)。/g,"Set solar absorptance to $2 on all $1 exposed roofs.")
    .replace(/全楼 (\d+) 个代表阳台的遮阳统一延伸至 ([\d.]+) m。/g,"Extend shading to $2 m on all $1 representative balconies.")
    .replace(/全楼外墙外抹灰下增设 ([\d.]+) mm 代理保温层。/g,"Add $1 mm of proxy insulation under the exterior plaster on all walls.")
    .replace(/全楼外窗统一增加 ([\d.]+) m 水平挑檐。/g,"Add $1 m overhangs to all exterior windows.")
    .replace(/断电日全楼宿舍按室内外温差 ≥ ([\d.]+)°C 开窗，0.6 ACH 代理。/g,"Open dorm windows at a temperature difference ≥ $1°C during outages (0.6 ACH proxy).")
    .replace(retrofitTerms,term=>retrofitEnglish[term]);
}
// Keep archived prose intact when only individual terms have translations.
function localizedNarrative(text) {
  const translated = localizeMeasure(text);
  return /\p{Script=Han}/u.test(translated) ? text : translated;
}
const programEnglish = {
  "提前结束优化":"Optimization ended early",
  "剩余候选均沿已观察到的 SET 退步方向外推。":"All remaining candidates extend trends that worsened SET scores.",
  "正在准备基准":"Preparing baseline", "批次开始运行":"Batch started", "基准已就绪":"Baseline ready",
  "基准准备":"Baseline preparation", "断电基准仿真":"Baseline outage simulation", "断电候选仿真":"Candidate outage simulation",
  "全年基准仿真":"Baseline annual simulation", "全年候选仿真":"Candidate annual simulation",
  "复用全年基准":"Reusing annual baseline", "复用断电基准":"Reusing outage baseline", "读取 Baseline 结果":"Load baseline results",
  "应用参考选案规则":"Apply reference selection rules", "生成改造假设":"Generate retrofit hypothesis",
  "评价与反思":"Evaluate results", "模型评价不可用":"Model assessment unavailable",
  "下一轮假设":"Next-round hypothesis", "下一轮假设未生成":"Next-round hypothesis unavailable",
  "批次已完成":"Batch completed", "批次已停止":"Batch stopped", "批次失败":"Batch failed", "批次暂停":"Batch paused",
  "追加实验轮次":"Additional rounds requested", "已更换选案方式":"Model changed", "本地参考策略":"Local reference strategy",
  "开始调用":"Tool call started", "工具已返回":"Tool returned", "工具已停止。":"The tool was stopped.",
  "模型输出已接收。":"Model output received.", "模型请求已停止。":"The model request was stopped.",
  "模型请求超时。":"The model request timed out.", "模型流在完成前断开。":"The model stream disconnected before completion.",
  "仿真与指标已保存，开始实验时直接读取。":"Simulation and metrics are saved and ready for the experiment.",
  "已保留已有轮次与产物，可继续实验。":"Previous rounds and artifacts are available when you continue.",
  "已核验指标记录。":"Verified the saved metrics.", "已核验仿真产物，补算所需指标。":"Verified the simulation artifacts and will calculate the required metrics.",
  "将生成新的轮次与仿真证据。":"The rerun will produce a new round and simulation evidence.",
  "根据现有基准和前序指标选择下一组参数。":"Using the baseline and prior metrics to choose the next parameters.",
  "找不到该批次。":"Batch not found.", "该批次已从实验列表移除。":"This batch was removed from the experiment list.",
  "请等待实验结束或停止运行后再删除。":"Wait for the experiment to finish or stop it before deleting.",
  "批次驱动已中断，已保存的结果仍可用于继续实验。":"The batch driver stopped. You can continue with saved results.",
  "请在开始前或批次暂停时更换模型。":"Change models before starting the experiment or while the batch is paused.",
  "请在批次结束或停止后复跑。":"Finish or stop the batch before rerunning a round.",
  "当前批次结束或停止后才能追加轮次。":"Finish or stop the batch before adding rounds.",
  "基准准备完成后才能开始实验。":"Prepare the baseline before starting the experiment.",
  "该批次在当前状态下无法准备基准。":"The baseline cannot be prepared in the current batch state.",
  "该批次在当前状态下无法执行此操作。":"This action is unavailable in the current batch state.",
  "批次已经结束。":"This batch has already ended.", "请确认要永久删除的批次。":"Confirm which batch to permanently delete.",
  "请先完成基准准备。":"Finish preparing the baseline first.", "可用的新改造方案少于所填轮数。":"The requested rounds exceed the available new retrofit options.",
};

function localizeProgramText(value) {
  if (!value || language !== "en") return value;
  if (Object.hasOwn(programEnglish,value)) return programEnglish[value];
  return localizeMeasure(value)
    .replace(/^当前条件只允许 (\d+) 个不同的整栋候选，无法安排 (\d+) 轮。$/, "This case allows $1 distinct whole-building trials. Requested $2 rounds.")
    .replace(/^读取第 (\d+) 轮的结果分析$/, "Load round $1 analysis")
    .replace(/^第 (\d+) 轮结果分析$/, "Round $1 analysis")
    .replace(/^复跑第 (\d+) 轮方案$/, "Rerun round $1")
    .replace(/^第 (\d+) 轮 · /, "Round $1 · ")
    .replace(/^正在请求 (.+)。$/, "Requesting $1.")
    .replace(/^模型读取超时（连续 (\d+) 秒未收到数据）。$/, "The model read timed out after $1 seconds without data.")
    .replace(/^(模型响应超时|模型连接中断|HTTP \d+)，([\d.]+) 秒后重试（(\d+)\/(\d+)）。$/,
      (_,reason,seconds,number,limit)=>`${{"模型响应超时":"Model response timed out","模型连接中断":"Model connection interrupted"}[reason] || reason}. Retrying in ${seconds}s (${number}/${limit}).`)
    .replace(/^继续完成 (\d+) 轮，保留已有轮次与基线。$/, "Run $1 more rounds using the existing baseline and history.");
}
const legacyMetrics = [
  {id:"degree_hours_above_threshold_c_h",label:"空气温度超限度时",en:"Air-temperature degree-hours",unit:"°C·h",direction:"min"},
  {id:"hours_above_threshold",label:"空气温度超限时长",en:"Air-temperature exceedance",unit:"h",direction:"min"},
  {id:"peak_air_temperature_c",label:"峰值空气温度",en:"Peak air temperature",unit:"°C",direction:"min"},
  {id:"mean_air_temperature_c",label:"平均空气温度",en:"Mean air temperature",unit:"°C",direction:"min"},
];
const resilienceMetrics = [
  {id:"degree_hours_c_h",label:"超限度时",en:"Degree-hours above threshold",unit:"°C·h"},
  {id:"exceedance_duration_h",label:"超限时长",en:"Exceedance duration",unit:"h"},
  {id:"peak_index_c",label:"断电峰值",en:"Outage peak",unit:"°C"},
  {id:"time_to_first_exceedance_h",label:"首次超限时间",en:"Time to first exceedance",unit:"h",direction:"max",state:"first_exceedance_status"},
  {id:"recovery_time_h",label:"复电后恢复时间",en:"Post-outage recovery time",unit:"h",state:"recovery_status"},
];
const resilienceScoreMetric = {id:"resilience_score",label:"热韧性综合指数",en:"Resilience score",direction:"max"};
const annualGroupLabels = {
  cooling_demand:"Annual cooling demand", peak_cooling_load:"Annual peak cooling load", hvac_electricity:"Annual HVAC electricity",
  facility_electricity:"Annual building electricity and intensity", occupied_overheat:"Annual occupied overheating hours",
};
const annualMetricLabels = {
  "cooling_demand.total_kwh_th":"Total cooling demand", "cooling_demand.sensible_kwh_th":"Sensible cooling",
  "cooling_demand.latent_kwh_th":"Latent cooling", "cooling_demand.total_kwh_th_per_m2":"Cooling demand intensity",
  "cooling_demand.sensible_kwh_th_per_m2":"Sensible cooling intensity", "cooling_demand.latent_kwh_th_per_m2":"Latent cooling intensity",
  "peak_cooling_load.thermal_kw":"Coincident peak cooling load", "hvac_electricity.kwh_el":"HVAC electricity",
  "facility_electricity.kwh_el":"Building electricity", "facility_electricity.kwh_el_per_m2":"Building electricity intensity",
  "occupied_overheat.overheated_occupied_hours":"Occupied overheating", "occupied_overheat.nighttime_overheated_occupied_hours":"Nighttime bedroom overheating",
  "occupied_overheat.unmet_cooling_occupied_hours":"Unmet cooling setpoint hours",
};
function metricLabel(metric) {
  if (language !== "en") return metric.label;
  if (metric.en) return metric.en;
  const [prefix,key] = metric.id?.split(".") || [];
  if (["HI","SET"].includes(prefix)) {
    const label = resilienceMetrics.find(item=>item.id === key)?.en || key;
    return `${prefix} ${label.toLowerCase()}`;
  }
  return annualMetricLabels[metric.id?.slice(7)] || metric.label;
}
const number = new Intl.NumberFormat(["zh-CN","en"], {maximumFractionDigits:2, minimumFractionDigits:2});
const percent = new Intl.NumberFormat(["zh-CN","en"], {style:"percent", maximumFractionDigits:2, minimumFractionDigits:2, signDisplay:"exceptZero"});
const format = (x, unit="") => typeof x === "number" ? `${number.format(x)}${unit ? ` ${unit}` : ""}` : "—";
const delta = (x, unit) => typeof x === "number" ? `${x > 0 ? "+" : ""}${format(x, unit)}` : "—";
const status = (value) => translated(statusText,value);
const el = (name, text, type) => {
  const node = document.createElement(name);
  if (text != null) node.textContent = text;
  if (type) node.className = type;
  return node;
};
const append = (node, ...items) => { node.append(...items); return node; };
const pill = (value) => el("span", status(value), `pill ${value || "neutral"}`);
function markdownBlock(text) {
  const node = el("div",null,"markdown");
  node.innerHTML = markdown.render(text);
  return node;
}
let selected = localStorage.getItem("autoresearch.batch");
let current, options, roundsSelected, reportZone = "", annualReportZone = "";
let curveIndex = "", curveRequest, paintedCurve, paintedCurveLanguage, plotOutageCurve;
let cache = "", refreshInFlight = false;

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(localizeProgramText(data.error) || t(`请求失败 (${response.status})`,`Request failed (${response.status})`));
  return data;
}

function showError(id, text) {
  const node = $(id);
  node.textContent = text || "";
  node.hidden = !text;
}

function resetSelection(id) {
  connectActivity(null);
  selected = id;
  if (id) localStorage.setItem("autoresearch.batch", id);
  else localStorage.removeItem("autoresearch.batch");
  current = undefined;
  $("loading").hidden = !id;
  roundsSelected = undefined;
  reportZone = "";
  annualReportZone = "";
  curveIndex = "";
  curveRequest = undefined;
  cache = "";
}

function choose(id) {
  resetSelection(id);
  showError("action-error");
  render();
  refresh();
}

async function refresh() {
  if (refreshInFlight) return;
  refreshInFlight = true;
  const selectedAtStart = selected;
  try {
    const index = (await api("/api/batches")).batches;
    if (selected !== selectedAtStart) return;
    if (!index.some(item => item.id === selected)) {
      const fallback = (index.find(item => item.status !== "cancelled") || index[0])?.id;
      if (fallback !== selected) {
        resetSelection(fallback);
        render();
      }
    }
    if (!selected) {
      showError("boot");
      $("loading").hidden = true;
      current = undefined;
      render();
      return;
    }
    const requested = selected;
    const detail = await api(`/api/batches/${requested}?view=workbench`);
    if (requested !== selected) return;
    showError("boot");
    $("loading").hidden = true;
    const key = JSON.stringify(detail);
    if (key !== cache) {
      current = detail;
      cache = key;
      render();
    }
  } catch(error) {
    if (selected === selectedAtStart) {
      $("loading").hidden = true;
      showError("boot",error.message);
    }
  } finally {
    refreshInFlight = false;
    if (selected && !current && selected !== selectedAtStart) refresh();
  }
}

function resultsFor(step) {
  if (step.metrics) return step.metrics;
  const evaluation = step.result?.evaluation;
  if (!evaluation?.baseline) return [];
  return legacyMetrics.filter(metric => metric.id in evaluation.baseline).map(metric => {
    const before = evaluation.baseline[metric.id], after = evaluation.candidate?.[metric.id];
    const change = evaluation.delta_candidate_minus_baseline?.[metric.id];
    return {...metric, baseline:before, candidate:after, delta:change, status:change < 0 ? "improved" : change > 0 ? "worsened" : "unchanged"};
  });
}

function filename(path) {
  return path?.split("/").at(-1);
}

function titleFor(data) {
  if (data.state.title) return data.state.title;
  const prefix = `${data.contract.baseline.title} · ${(data.contract.case.zones || []).map(zone=>zone.split("_").at(-1)).join(" / ") || data.contract.target?.zone?.split("_").at(-1) || t("断电研究","Outage study")}`;
  return `${prefix}${data.state.study_id.includes("two-day") ? t(" 两轮对照"," · Two-round comparison") : t(" 全时段对照"," · Full-period comparison")}`;
}

function experimentAction({state, live, driver_active, remaining_strategies}) {
  const stopping = state.status === "stopping";
  const active = driver_active || ["queued","preparing","running"].includes(live?.status);
  const pendingBaseline = state.baseline_status && state.baseline_status !== "ready";
  const first = state.status === "ready" && !state.rounds.length && state.phase !== "queued";
  const finished = ["completed","cancelled","failed"].includes(state.status);
  if (active || stopping) return {action:"stop", label:t("停止实验","Stop Experiment"), disabled:stopping || finished};
  if (finished) {
    return {action:"extend", label:t("继续实验","Continue Experiment"), disabled:Boolean(pendingBaseline || state.status === "failed" || !remaining_strategies)};
  }
  return {action:"resume", label:first ? t("开始实验","Start Experiment") : t("继续实验","Continue Experiment"), disabled:Boolean(pendingBaseline)};
}

function render() {
  $("dashboard").hidden = !current;
  $("empty").hidden = Boolean(current || selected);
  if (!current) return;
  const {state, contract} = current;
  connectActivity(state.study_id);
  const config = contract.case;
  const outage = state.kind === "outage";
  $("title").textContent = titleFor(current);
  $("title").title = state.study_id;
  $("batch-description").textContent = state.description || "";
  $("batch-description").hidden = !state.description;
  $("batch-status").replaceWith(Object.assign(pill(state.status), {id:"batch-status"}));
  showError("batch-error",localizeProgramText(state.error));
  const baseline = state.baseline_status;
  const requiresPreparation = baseline && baseline !== "ready";
  const action = experimentAction(current);
  const actionButton = $("experiment-action");
  actionButton.dataset.action = action.action;
  actionButton.textContent = action.label;
  actionButton.disabled = !outage || action.disabled;
  actionButton.classList.toggle("danger",action.action === "stop");
  actionButton.classList.toggle("primary",action.action !== "stop");
  $("prepare").hidden = !outage || !requiresPreparation || current.driver_active || state.status === "stopping";
  const panel = $("research-evidence");
  panel.hidden = !outage || !config.zones?.length || Boolean(config.annual) || baseline !== "ready";
  if (panel.dataset.study !== state.study_id) {
    $("evidence-note").replaceChildren();
    panel.dataset.study = state.study_id;
  }
  const matrixActive = ["queued", "running", "stopping"].includes(current.matrix?.status);
  if (matrixActive) actionButton.disabled = true;
  $("archive-episodes").disabled = contract.case.resilience_index !== "SET" ||
    state.status !== "completed" || current.driver_active || matrixActive;
  renderMatrix(state,contract,current.matrix,matrixActive);
  $("change-planner").disabled = !outage || Boolean(config.manual_order?.length) || !["ready","paused"].includes(state.status) || current.driver_active;
  const duration = config.outage_hours || 24;
  const length = duration === 168 ? t("断电 7 天","7-day outage") : t(`断电 ${duration} 小时`,`${duration} h outage`);
  const scenario = outage ? `${length} · ${config.outage_date} ${config.start_hour}:00` : config.scenario;
  const modelFile = current.files?.model || contract.baseline.entry;
  const weatherFile = current.files?.weather || contract.weather?.name;
  const zones = config.zones?.join(t("、",", ")) || contract.target?.zone || config.zone;
  const settings = [
    [t("模型文件","Model file"),filename(modelFile),modelFile],
    [t("天气文件","Weather file"),filename(weatherFile),weatherFile],
    [t("实验情景","Scenario"),scenario,scenario],
    [t("评价热区","Evaluation zones"),zones,zones],
  ];
  $("configuration").replaceChildren(...settings.map(([label,value,full])=>{
    const field = el("dd",value || "—");
    if (full) {
      field.title = full;
      field.tabIndex = 0;
    }
    return append(el("div"),el("dt",label),field);
  }));
  renderActivityStatus();
  renderRoundReport();
  syncActivity();
}

function roundNumber() {
  return roundsSelected ?? current.state.rounds.at(-1)?.round ?? 0;
}

function selectRound(number) {
  roundsSelected = number;
  renderRoundReport();
}

function renderActivityStatus() {
  const {state,live,contract} = current;
  const planner = state.planner || contract.planner;
  const running = ["queued","preparing","running"].includes(live?.status);
  const phase = ["paused","cancelled","failed","stopping","interrupted"].includes(state.status) ? status(state.status) :
    (running && phaseLabel(live.phase)) || phaseLabel(state.phase) || status(state.status);
  const round = Math.max(latestActivityRound,state.rounds.at(-1)?.round || 1);
  const ready = state.baseline_status === "ready" && state.status === "ready";
  const label = ready ? phaseLabel("baseline_ready") : state.baseline_status === "preparing" ?
    t("准备基准","Preparing baseline") : `${roundLabel(round)} · ${phase}`;
  $("activity-stage").textContent = [planner?.model || (state.kind === "outage" ? t("本地参考策略","Local reference strategy") : ""),label].filter(Boolean).join(" · ");
}

function showReportOptions(id, choices, value) {
  const select = $(id);
  if (select.options.length !== choices.length ||
      choices.some(([key,label], i)=>select.options[i].value !== key || select.options[i].text !== label)) {
    setOptions(select,choices,value);
  }
  if (select.value !== value) select.value = value;
  syncSelect(select);
}

function reportZones(contract) {
  const zone = contract.target?.zone || contract.case.zone;
  return (contract.case.zones?.length ? contract.case.zones : zone ? [zone] : []).map(name=>name.toUpperCase());
}

function reportZoneOptions(zones) {
  const total = t(`所选热区等权汇总（${zones.length} 个）`,`Equal-weight zones (${zones.length})`);
  return [["",total],...zones.map(zone=>[zone,zone])];
}

function baselineReading(baseline, legacyZones, zone, index, metric) {
  const values = baseline.metrics?.[zone]?.[index] || legacyZones?.[zone]?.[index];
  return {value:values?.[metric.id] ?? baseline.metrics?.[`${index}.${metric.id}`], state:values?.[metric.state]};
}

function summarizeMetric(readings, method, singleZone) {
  let total = 0, censored = 0, description = "", shortText = "";
  for (const {value,state} of readings) {
    if (Number.isFinite(value)) {
      total += value;
    } else if (["not_exceeded_during_24h","not_exceeded_during_event"].includes(state)) {
      total += method.event_hours;
      censored++;
      description = t(`断电 ${method.event_hours} 小时内未超限`,`No exceedance during the ${method.event_hours} h outage`);
      shortText = t("未超限","No exceedance");
    } else if (state === "not_recovered_in_72h") {
      total += method.recovery_hours;
      censored++;
      description = t(`复电后 ${method.recovery_hours} 小时内未恢复`,`No recovery within ${method.recovery_hours} h after power returned`);
      shortText = t("未恢复","No recovery");
    } else {
      return {};
    }
  }
  if (!readings.length) return {};
  if (singleZone && censored) return {description,censored,text:shortText};
  return {value:total / readings.length, censored, description:censored ?
    t(`${censored} 个热区在观察窗内未达到条件，按观察窗边界汇总`,`${censored} censored at the observation limit`) : ""};
}

function resultValue(reading, unit) {
  return reading.text || `${reading.censored ? "≥" : ""}${format(reading.value,unit)}`;
}

function relativeChange(reading, baseline, {direction, unit}) {
  const change = el("span","—","metric-change");
  const before = baseline.value, after = reading.value;
  if (baseline.censored || reading.censored) {
    change.textContent = t("截尾 · —","Censored · —");
    change.title = t("观察窗内未取得完整值，无法计算相对 Baseline 的变化率","A censored value prevents an exact percent change from baseline");
  } else if (Number.isFinite(before) && Number.isFinite(after)) {
    const difference = after - before;
    const evaluation = difference === 0 ? "unchanged" : (difference > 0) === (direction === "max") ? "improved" : "worsened";
    change.classList.add(evaluation);
    if (before === 0) {
      change.textContent = `${status(evaluation)} · —`;
      change.title = t("Baseline 为 0，无法计算百分比","Percent change is undefined when the baseline is zero");
    } else {
      const ratio = difference / Math.abs(before);
      const value = ratio && Math.abs(ratio) < 0.00005 ? (ratio > 0 ? "< +0.01%" : "> −0.01%") : percent.format(ratio);
      change.textContent = `${value} · ${status(evaluation)}`;
      change.title = unit === "°C" ? t("按摄氏数值计算相对变化","Relative change based on values in Celsius") : t("相对 Baseline 的变化率","Percent change from baseline");
    }
  } else {
    change.title = t("等待完整的对照数据","Waiting for both values");
  }
  return change;
}

function resultCard(metric, reading, baseline, initial, type="") {
  const value = el("p",reading.text || `${reading.censored ? "≥" : ""}${format(reading.value)}`,reading.text ? "metric-value metric-text" : "metric-value");
  if (Number.isFinite(reading.value) && metric.unit) value.append(" ",el("span",metric.unit,"metric-unit"));
  if (reading.description) value.title = reading.description;
  const reference = el("p",initial ? "Baseline" : `Baseline ${resultValue(baseline,metric.unit)}`,
    baseline.text ? "baseline-value baseline-text" : "baseline-value");
  if (baseline.description) reference.title = baseline.description;
  const card = append(el("div",null,`result-card ${type}`),el("h4",metricLabel(metric)),value,reference);
  if (!initial) card.append(relativeChange(reading,baseline,metric));
  return card;
}

function initialHypothesis(baseline, contract) {
  if (contract.candidates?.length) {
    const counts = new Map();
    for (const item of contract.candidates) {
      const labels = item.labels || (item.type === "roof_insulation" ? ["屋面保温", "Roof insulation"] : ["外窗玻璃", "Window glazing"]);
      const label = t(...labels);
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    const available = [...counts].map(([label, count]) => t(`${label} ${count} 项`, `${label}: ${count} options`)).join(" · ");
    return t(`可选候选为 ${available}。规划器将根据基准结果提出首轮假设。`,
      `Available candidates include ${available}. The planner will use the baseline results to propose a first-round hypothesis.`);
  }
  const targets = (contract.targets || []).filter(target=>
    contract.strategies?.some(option=>option.window === target.name && option.shgc < target.glazing?.shgc));
  const zones = baseline?.score?.zones || {};
  const highest = targets.reduce((best,target)=>
    (zones[target.zone.toUpperCase()]?.burden ?? -1) > (zones[best?.zone.toUpperCase()]?.burden ?? -1) ? target : best,targets[0]);
  const measure = highest ? t(`先检验降低 ${highest.name} 的太阳得热系数（基准 SHGC ${format(highest.glazing.shgc)}）`,
    `reducing solar heat gain through ${highest.name} (baseline SHGC ${format(highest.glazing.shgc)})`)
    : t("检验调整已核验外窗的太阳得热系数","adjusting the SHGC of a verified exterior window");
  return t(`初始假设：${measure}能否缓解断电热暴露。保持原传热系数和可见光透射率，以同一情景复跑验证。`,
    `Test whether ${measure} reduces heat exposure during an outage. Keep the U-value and visible transmittance fixed and rerun the same scenario.`);
}

function baselineSummaryEn(baseline, config) {
  const score = baseline?.score;
  if (Number.isFinite(score?.score)) {
    const summary = `The baseline resilience score is ${format(score.score)} pts.`;
    const [highest] = Object.entries(score.zones || {}).sort((a,b)=>b[1].burden - a[1].burden);
    if (!highest) return summary;
    const [zone,detail] = highest;
    if (!detail.burden) return summary + " The selected zones have zero normalized heat burden.";
    const [component] = Object.entries(detail.components || {}).sort((a,b)=>b[1] - a[1])[0] || [];
    const index = config.resilience_index || config.primary_metric?.split(".")[0];
    const metric = component && resilienceMetrics.find(item=>item.id === component);
    const reason = metric ? ` The largest contributor is ${index ? `${index} ` : ""}${metric.en.toLowerCase()}.` : "";
    return `${summary} ${zone} has the highest normalized heat burden.${reason}`;
  }
  if (config.primary_metric) {
    const metric = resilienceMetrics.find(item=>item.id === config.primary_metric.split(".")[1]);
    const value = baseline?.metrics?.[config.primary_metric];
    if (metric && Number.isFinite(value)) return `Baseline ${metricLabel({id:config.primary_metric})} is ${format(value,metric.unit)}.`;
  }
  return "";
}

function renderResults(step, zones, rows) {
  const {state,contract,initial_report:initialReport} = current;
  const config = contract.case;
  const index = config.resilience_index || config.primary_metric?.split(".")[0];
  const resilience = index === "HI" || index === "SET";
  const choice = reportZone || "";
  const selectedZones = choice ? [choice] : zones;
  const targets = selectedZones.length ? selectedZones : [undefined];
  const method = {event_hours:config.outage_hours || 24,recovery_hours:72,...contract.score_method};
  const baseline = state.baseline || {};
  const report = $("result-metrics");
  const reporting = config.report_metrics;
  const enabled = id => !reporting || reporting.includes(id);
  const noMetrics = resilience && reporting?.length === 0;
  $("result-index").hidden = !resilience || noMetrics;
  $("result-index").textContent = resilience ? `${index} · ${t("断电热韧性","Outage resilience")}` : "";
  $("report-zone").hidden = !zones.length || (noMetrics && state.kind !== "outage");
  showReportOptions("report-zone",reportZoneOptions(zones),choice);
  let cards;
  if (resilience) {
    const rowKey = (zone,id) => `${zone || ""}:${id}`;
    const byZone = new Map(rows.map(row=>[rowKey(row.zone?.toUpperCase() || targets[0],row.id),row]));
    cards = resilienceMetrics.filter(metric=>enabled(metric.id)).map(metric=>{
      const readings = targets.map(zone=>byZone.get(rowKey(zone,`${index}.${metric.id}`)));
      const base = summarizeMetric(targets.map((zone,i)=>{
        const raw = baselineReading(baseline,initialReport?.outage_zones,zone,index,metric);
        return {value:raw.value ?? readings[i]?.baseline,state:raw.state || readings[i]?.baseline_state};
      }),method,Boolean(choice));
      const value = step ? summarizeMetric(readings.map(row=>({value:row?.candidate,state:row?.candidate_state})),method,Boolean(choice)) : base;
      return resultCard(metric,value,base,!step);
    });
  } else {
    const saved = step ? rows : state.rounds.map(resultsFor).find(list=>list.length) || [];
    cards = saved.map(row=>resultCard(row,{value:step ? row.candidate : row.baseline},{value:row.baseline},!step));
  }
  if (enabled(resilienceScoreMetric.id) && (contract.score_method || baseline.score || step?.score)) {
    const baselineScore = choice ? baseline.score?.zones?.[choice]?.score : step?.score?.baseline ?? baseline.score?.score;
    const candidateScore = choice ? step?.score?.zones?.[choice]?.score : step?.score?.candidate;
    const metric = {...resilienceScoreMetric,unit:t("分","pts")};
    cards.unshift(resultCard(metric,{value:step ? candidateScore : baselineScore},{value:baselineScore},!step,"score-card"));
  }
  const empty = noMetrics ? t("此批次未选择热韧性报告指标。","This batch has no selected resilience metrics.") :
    step ? t("暂无本轮实验指标。","No metrics for this round yet.") : t("暂无基准实验指标。","No baseline metrics yet.");
  report.replaceChildren(cards.length ? append(el("div",null,"result-grid"),...cards) : el("p",empty,"empty-copy"));
  if (resilience && !choice && report.querySelector(".metric-value[title], .baseline-value[title]")) {
    report.append(el("p",t("≥ 表示汇总包含达到观察窗边界的热区。","≥ indicates a lower bound that includes censored zones."),"metric-note"));
  }
}

function renderOutageCurve(step) {
  const {state} = current;
  $("outage-curve").hidden = state.kind !== "outage";
  if (state.kind !== "outage") return;

  const index = curveIndex || "SET";
  const choices = [["air","T"],["SET","SET"]];
  showReportOptions("curve-index",choices,index);
  const baseline = state.baseline?.run;
  const visibleCandidate = step?.run && (step.metrics_record || step.run_result?.status === "completed" || step.phase === "completed")
    ? step : undefined;
  if (baseline && state.baseline.metrics_record) {
    const query = new URLSearchParams({round:visibleCandidate?.round ?? 0,zone:reportZone,index});
    const key = JSON.stringify([state.study_id,baseline,visibleCandidate?.run,String(query)]);
    if (curveRequest?.key !== key) {
      const request = {key};
      curveRequest = request;
      api(`/api/batches/${state.study_id}/outage-curve?${query}`).then(async data=>{
        if (curveRequest !== request) return;
        if (!plotOutageCurve) {
          const {outageChart} = await import("./outage_chart.js");
          if (curveRequest !== request) return;
          plotOutageCurve = outageChart($("curve-canvas"),$("curve-readout"));
        }
        request.data = data;
        renderOutageCurve(step);
      }).catch(error=>{
        if (curveRequest !== request) return;
        request.error = error.message;
        renderOutageCurve(step);
      });
    }
  }
  const values = baseline && state.baseline.metrics_record ? curveRequest?.data : undefined;
  $("curve-plot").hidden = !values;
  const message = $("curve-message");
  message.hidden = Boolean(values);
  message.classList.toggle("loading-label", Boolean(!values && baseline && state.baseline.metrics_record && !curveRequest?.error));
  message.textContent = baseline && state.baseline.metrics_record
    ? localizeProgramText(curveRequest?.error) || t("正在读取仿真曲线…","Loading simulation curves…")
    : t("断电基准完成后显示曲线。","The curve will appear after the outage baseline is complete.");
  if (!values || (paintedCurve === values && paintedCurveLanguage === language)) return;

  paintedCurve = values;
  paintedCurveLanguage = language;
  const label = choices.find(([value])=>value === index)[1];
  const candidateLabel = values.round ? roundLabel(values.round) : "";
  const legend = [["baseline","Baseline"]];
  if (candidateLabel) legend.push(["candidate",candidateLabel]);
  if (values.threshold_c != null) {
    legend.push(["threshold",t("超限阈值","Threshold")+` ${values.threshold_c} °C`],
                ["excess",t("断电期超限","Above threshold during outage")]);
  }
  $("curve-legend").replaceChildren(...legend.map(([key,text])=>el("span",text,`curve-key ${key}`)));
  $("curve-canvas").setAttribute("aria-label",[label,"Baseline",candidateLabel].filter(Boolean).join(" · "));
  plotOutageCurve(values,{
    pre:t("断电前","Before outage"), outage:t("断电","Outage"), post:t("复电后","After outage"),
    axis:t("距断电开始（h）","Hours from outage start"),
    resolution:t(`${values.interval_minutes} 分钟分辨率`,`${values.interval_minutes}-minute resolution`),
    reading:(hour,before,after)=>[
      format(hour,"h"),`Baseline ${format(before,"°C")}`,
      after != null ? `${candidateLabel} ${format(after,"°C")}` : "",
    ].filter(Boolean).join(" · "),
  });
}

function annualContext(text) {
  if (language !== "en") return text;
  return text.replace(/^室内气温 > (.+?) °C。依据：(.+?)。( 夜间 22:00–07:00。)?$/,
    (_,limit,source,night)=>`Indoor air > ${limit} °C. Reference: ${source === "测试依据" ? "Test reference" : source}.${night ? " Nighttime 22:00–07:00." : ""}`)
    .replace(/^同一时刻汇总，间隔 (\d+) 分钟。(基准|候选)峰值时段起点 (.+)。$/,
      (_,minutes,kind,start)=>`Coincident ${minutes}-minute totals. ${kind === "基准" ? "Baseline" : "Candidate"} peak starts at ${start}.`);
}

function renderAnnualResults(step,zones) {
  const {contract,initial_report:initialReport} = current;
  const config = contract.case.annual;
  const section = $("annual-results");
  section.hidden = !config;
  if (!config) return;

  const initial = !step;
  const baseline = initialReport?.annual || [];
  const results = step?.annual?.metrics || [];
  const choice = zones.includes(annualReportZone) ? annualReportZone : "";
  const selector = $("annual-report-zone");
  selector.hidden = !config.groups?.includes("occupied_overheat") || !zones.length;
  showReportOptions(selector.id,reportZoneOptions(zones),choice);

  const metrics = new Map();
  for (const row of [...baseline.map(row=>({...row,candidate:undefined})),...results]) {
    if (!metrics.has(row.id)) metrics.set(row.id,new Map());
    const readings = metrics.get(row.id);
    const key = row.zone?.toUpperCase() || "";
    readings.set(key,{...row,baseline:row.baseline ?? readings.get(key)?.baseline});
  }

  const buildingCards = [], zoneCards = [];
  const bedroomZones = new Set(config.bedroom_zones?.map(zone=>zone.toUpperCase()));
  for (const [id,rows] of metrics) {
    const metric = rows.values().next().value;
    const zonal = metric.group === "occupied_overheat";
    const bedroom = id.endsWith(".nighttime_overheated_occupied_hours");
    const eligible = bedroom ? zones.filter(zone=>bedroomZones.has(zone)) : zones;
    const scope = zonal ? (choice ? eligible.filter(zone=>zone === choice) : eligible) : [""];
    if (zonal && !scope.length) continue;
    const readings = scope.map(zone=>rows.get(zone));
    const mean = field => readings.every(row=>Number.isFinite(row?.[field]))
      ? readings.reduce((total,row)=>total+row[field],0)/readings.length : undefined;
    const before = {value:mean("baseline")};
    const after = initial ? before : {value:mean("candidate")};
    const card = resultCard(metric,after,before,initial,"annual-card");
    const contexts = [...new Set(readings.map(row=>(row || rows.get(""))?.context).filter(Boolean))];
    if (contexts.length) card.append(el("p",contexts.map(annualContext).join(" "),"annual-card-context"));
    (zonal ? zoneCards : buildingCards).push(card);
  }

  const report = $("annual-metrics");
  report.replaceChildren();
  for (const [cards,label] of [[buildingCards,t("整楼指标","Whole-building metrics")],
                              [zoneCards,t("热区指标","Zone metrics")]]) {
    if (!cards.length) continue;
    if (cards === buildingCards || buildingCards.length) report.append(el("p",label,"annual-scope"));
    report.append(append(el("div",null,"result-grid"),...cards));
  }
  if (!buildingCards.length && !zoneCards.length) {
    report.append(el("p",t("暂无全年指标。","No annual metrics yet."),"empty-copy"));
  }
}

function renderRoundReport() {
  const {state,contract,initial_report:initialReport} = current;
  const number = roundNumber();
  const step = state.rounds.find(item=>item.round === number);
  const count = state.rounds.filter(item=>item.phase === "completed").length;
  const scope = state.kind !== "outage" ? "" : contract.measure_scope === "whole_building"
    ? t("整栋改造","Whole-building retrofits") : t("历史批次 · 局部改造","Historical batch · Local retrofits");
  const stopNote = state.stop_reason === "declining_directions"
    ? t("提前结束 · 剩余方向已观察到 SET 退步","Ended early · Remaining directions showed declining SET scores") : "";
  $("round-context").textContent = [t(`${count} / ${state.max_rounds} 轮已完成`,`${count} / ${state.max_rounds} rounds complete`),scope,stopNote]
    .filter(Boolean).join(" · ");
  showReportOptions("report-round",[["0",t("初始分析","Baseline Analysis")],...state.rounds.map(item=>[
    String(item.round),[roundLabel(item.round),localizeMeasure(item.candidate?.target?.name || item.target || item.window),status(item.phase)].filter(Boolean).join(" · "),
  ])],String(number));
  $("replay-round").hidden = state.kind !== "outage" || (!step?.option_id && typeof step?.shgc !== "number") ||
    !["completed","cancelled","failed"].includes(state.status);

  const rows = step ? resultsFor(step) : [];
  const first = state.rounds[0];
  const baselineReady = Boolean(state.baseline?.metrics || (first && resultsFor(first).length));
  const zones = reportZones(contract);
  renderResults(step,zones,rows);
  renderOutageCurve(step);
  renderAnnualResults(step,zones);
  const comparison = rows.find(row=>row.id === step?.comparison?.metric);
  let comparisonText;
  if (comparison) {
    const [before,after,change] = [format(comparison.baseline),format(comparison.candidate,comparison.unit),delta(comparison.delta,comparison.unit)];
    comparisonText = t(`${comparison.label}从 ${before} 变为 ${after}（${change}）。`,
      `${metricLabel(comparison)} changed from ${before} to ${after} (${change}).`);
  }
  const savedBaselineSummary = contract.case.report_metrics?.includes(resilienceScoreMetric.id) === false ? "" :
    t(initialReport?.analysis || state.baseline?.analysis,baselineSummaryEn(state.baseline,contract.case));
  const baselineConclusion = savedBaselineSummary || (baselineReady ?
    t("已取得基准实验指标，可作为后续改造实验的统一对照。","Baseline metrics are ready for comparison with retrofit candidates.") :
    t("基准结果就绪后会展示初始分析。","The baseline analysis will appear once results are ready."));
  const waiting = step?.phase === "cancelled" ? t("本轮已停止。","This round was stopped.") : t("等待本轮数据分析。","Waiting for this round’s analysis.");
  const conclusion = step ? step.assessment || comparisonText || waiting : baselineConclusion;
  const analysis = append(el("section",null,"report-section"),el("h3",t("数据分析结论","Analysis and Findings")),markdownBlock(localizedNarrative(conclusion)));
  const plan = step;
  const target = plan?.window || contract.case.window || contract.target?.name;
  const shgc = plan?.shgc ?? plan?.variant?.shgc;
  const strategyTitle = step
    ? `${roundLabel(step.round)} · ${t("建筑改造策略","Retrofit Strategy")}`
    : t("候选改造措施","Retrofit Options");
  const strategy = append(el("section",null,"report-section"),el("h3",strategyTitle));
  if (plan?.candidate?.labels) {
    const {labels, type, parameter} = plan.candidate;
    const verified = plan.submitted_input?.actual_idf || plan.build?.verification?.measures?.[type]?.solver;
    const actual = verified?.value ?? parameter.value;
    const scale = parameter.name === "thickness" ? 1000 : 1;
    const unit = scale === 1000 ? "mm" : parameter.unit === "1" ? "" : parameter.unit;
    const before = parameter.baseline == null ? t("无统一控制", "No common control") : Number.isFinite(parameter.baseline_max)
      ? `${format(parameter.baseline * scale)}–${format(parameter.baseline_max * scale)}`
      : format(parameter.baseline * scale);
    const values = `${before} → ${format(actual * scale)} ${unit}`.trim();
    const {name,zone,count,represented_count:represented} = plan.candidate.target;
    const coverage = count ? t(`${verified?.target_count ?? count} 个模型对象`, `${verified?.target_count ?? count} modeled objects`) : "";
    strategy.append(el("strong", [t(...labels),localizeMeasure(name || plan.target),localizeMeasure(zone),coverage,values].filter(Boolean).join(" · ")));
    if (represented && represented !== count) {
      strategy.append(el("p",t(`按登记模型的楼层倍率，代表 ${represented} 个阳台。`, `Represents ${represented} balconies across all floors.`),"evidence"));
    }
    if (verified?.construction) {
      strategy.append(el("p", t(`IDF 构造 ${verified.construction}。`, `IDF construction: ${verified.construction}.`), "evidence"));
    }
    for (const row of plan.physical_evidence?.outputs || []) {
      const measurement = row.status === "measured"
        ? `${format(row.baseline.mean)} → ${format(row.candidate.mean)} ${row.unit}`.trim()
        : t("输出不可用", "Output unavailable");
      strategy.append(el("p", `${row.key} · ${row.variable} · ${row.window} · ${measurement}`, "evidence"));
    }
  } else if (plan?.measure_type === "roof_insulation") {
    const verified = plan.build?.verification?.roof_insulation;
    const thickness = verified?.solver?.thickness_m ?? plan.parameter.value;
    strategy.append(el("strong",`${t("屋面保温","Roof insulation")} · ${localizeMeasure(plan.target)} · ${format(plan.parameter.baseline * 1000)} → ${format(thickness * 1000)} mm`));
    if (verified?.solver) {
      const {construction,previous_construction_users_unchanged:otherSurfaces} = verified.solver;
      strategy.append(el("p",t(`IDF 构造 ${construction}。原构造的其他 ${otherSurfaces} 个表面保持原样。`,
        `IDF construction: ${construction}. The other ${otherSurfaces} surfaces retain their original construction.`),"evidence"));
    }
  } else if (plan?.measure_type === "window_glazing") {
    const actual = plan.build?.verification?.glazing?.[0]?.after?.shgc ?? plan.parameter.value;
    strategy.append(el("strong",`${t("外窗改造","Window retrofit")} · ${localizeMeasure(plan.target)} · SHGC ${format(plan.parameter.baseline)} → ${format(actual)}`));
  } else if (typeof shgc === "number") {
    strategy.append(el("strong",`${step ? "" : t("首轮假设 · ","First-round hypothesis · ")}${localizeMeasure(target) || t("外窗玻璃","Exterior glazing")} · SHGC ${format(shgc)}`));
  }
  if (plan?.test) {
    const v = plan.verification_result;
    const forecast = plan.test.expected_delta;
    const proof = [t("预登记检验 · 断电综合分高于基准","Registered test · Outage score above baseline")];
    if (Number.isFinite(forecast)) proof.push(t("预测","Predicted")+" "+delta(forecast));
    if (v) {
      proof.push(t("实测","Observed")+" "+delta(v.delta));
      if (Number.isFinite(v.prediction_error)) proof.push(t("误差","Error")+" "+delta(v.prediction_error));
      proof.push(t(`${v.regressions} 项退步`,`${v.regressions} regressions`));
    }
    strategy.append(el("p", proof.join(" · "), "test-result"));
  }
  if (plan?.hypothesis) strategy.append(markdownBlock(localizedNarrative(plan.hypothesis)));
  if (plan?.reason) strategy.append(markdownBlock(localizedNarrative(plan.reason)));
  if (!plan?.reason && !plan?.measure_type && typeof shgc !== "number") {
    const hasOptions = contract.candidates?.length || contract.strategies?.length || contract.variants?.length;
    strategy.append(el("p",!step && baselineReady && hasOptions ? initialHypothesis(state.baseline,contract) : t("等待实验方案。","Waiting for an experiment plan.")));
  }
  if (!step && contract.capabilities?.length) {
    const list = el("details");
    list.append(el("summary", t("整栋措施与适用条件", "Whole-building eligibility")));
    for (const row of contract.capabilities) {
      const result = row.enabled ? t(`${row.option_ids.length} 档`, `${row.option_ids.length} settings`) : row.reason;
      list.append(el("p", [t(...row.labels),result,row.caution].filter(Boolean).join(" · "), "evidence"));
    }
    strategy.append(list);
  } else if (!step && contract.unavailable_building_measures?.length) {
    const labels = {"window_glazing":t("全楼外窗","All exterior windows"),
                    "roof_insulation":t("全楼屋面保温","Whole-building roof insulation"),
                    "balcony_shading":t("全楼阳台遮阳","Whole-building balcony shading")};
    const unavailable = contract.unavailable_building_measures.map(kind=>labels[kind] || kind).join(t("、",", "));
    strategy.append(el("p",t(`当前模型缺少全范围核验依据：${unavailable}。`,
      `Whole-building evidence is incomplete for: ${unavailable}.`),"evidence"));
  }
  if (step?.replay_of) strategy.append(el("small",t(`复跑第 ${step.replay_of} 轮方案`,`Rerun of round ${step.replay_of}`),"evidence"));
  if (step) for (const [label,path] of [
    [t("候选记录","Candidate record"),step.build?.candidate_record],[t("仿真结果","Simulation results"),step.run_result?.result],
    [t("实际求解输入","Actual solver input"),step.physical_evidence?.candidate_idf],
    [t("原始输出 SQL","Raw output SQL"),step.physical_evidence?.candidate_sql],
    [t("指标","Metrics"),step.metrics_record],[t("评价","Evaluation"),step.evaluation],
  ]) if (path) strategy.append(el("p",`${label} · ${path}`,"evidence"));
  $("round-details").replaceChildren(analysis,strategy);
}

const activityContainer = $("activities");
const activities = [];
const streamedKinds = new Set(["reasoning","summary","answer_delta"]);
const activityClock = new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
let activitySource, activityBatch, activityPaint;
let preparingBaseline = false;
let queuedActivity = [], latestActivityRound = 1, activityRound = 1, paintedEntries = 0;
let activeSection, activeStep, activeEvent, openTrail = [];
const eventContent = new WeakMap();
const baselineStages = new Set(["baseline","annual_baseline"]);
const baselineTitles = new Set(["正在准备基准","基准已就绪"]);

const isToolCall = (event) => event.kind === "tool" && (event.action === "call" || (!event.action && event.status === "running"));

function activityLabel(event) {
  if (event.kind === "tool") return isToolCall(event) ? t("Execute · 执行","Execute") : t("Observe · 观察","Observe");
  const kind = event.kind === "reasoning" && event.stream === "summary" ? "summary" : event.kind;
  return translated(activityText,kind);
}

function activityDisclosure(label, type, meta) {
  const details = el("details",null,`activity-disclosure ${type}`);
  const summary = append(el("summary"),el("span",label,"activity-label"),meta);
  summary.onclick = () => {details.dataset.manual = "true";};
  return append(details,summary,el("div",null,"activity-body"));
}

function paintActivityEvent(details) {
  if (!details.open) return;
  const record = eventContent.get(details);
  const {event} = record;
  const summary = language === "en" && event.title === "读取 Baseline 结果" ?
    baselineSummaryEn(event.payload,current?.contract.case || {}) : "";
  const text = summary || (streamedKinds.has(event.kind) ? localizedNarrative(event.text) : localizeProgramText(event.text)) || "";
  if (record.text === text) return;
  record.text = text;
  const body = details.lastElementChild;
  body.replaceChildren();
  if (text) body.append(markdownBlock(text));
  if (event.payload !== undefined) {
    body.append(el("pre",JSON.stringify(event.payload,(_,value)=>localizeMeasure(value),2),"activity-data"));
  }
}

function activityEntry(event) {
  const time = el("time",activityClock.format(new Date(event.time)));
  time.dateTime = event.time;
  const duration = Number.isFinite(event.duration_ms) ? format(event.duration_ms / 1000,t("秒","s")) : "";
  const label = [activityLabel(event),phaseLabel(event.job_phase),event.status && status(event.status),duration]
    .filter(Boolean).join(" · ");
  const details = activityDisclosure(label,`activity-event ${event.kind}`,time);
  eventContent.set(details,{event});
  details.addEventListener("toggle",()=>paintActivityEvent(details));
  return details;
}

function activityStepKey(event) {
  if (event.request_id) return `model:${event.request_id}`;
  if (event.kind === "tool") return `tool:${event.call_id || event.title}`;
  return `${event.kind}:${event.title}`;
}

function appendActivityEvent(event) {
  if (activeSection?.key !== event.section) {
    const label = event.section === 0 ? t("基准准备","Baseline preparation") : roundLabel(event.section);
    const count = el("span",null,"activity-meta");
    const details = activityDisclosure(label,"activity-round",count);
    activityContainer.append(details);
    activeSection = {key:event.section,details,count,steps:0};
    activeStep = undefined;
  }
  const key = activityStepKey(event);
  if (activeStep?.key !== key || (isToolCall(event) && !event.call_id)) {
    const category = event.request_id ? translated(activityText,"thinking") : event.kind === "tool" ?
      t("工具调用","Tool call") : activityLabel(event);
    const meta = el("span",null,"activity-meta");
    const details = activityDisclosure(`${category} · ${localizeProgramText(event.title)}`,"activity-step",meta);
    activeSection.details.lastElementChild.append(details);
    activeStep = {key,details,meta,count:0,status:""};
    const count = ++activeSection.steps;
    activeSection.count.textContent = t(`${count} 步`,`${count} ${count === 1 ? "step" : "steps"}`);
  }
  activeEvent = activityEntry(event);
  activeStep.details.lastElementChild.append(activeEvent);
  if (event.status) activeStep.status = status(event.status);
  const count = ++activeStep.count;
  activeStep.meta.textContent = [activeStep.status,t(`${count} 条`,`${count} ${count === 1 ? "event" : "events"}`)].filter(Boolean).join(" · ");
}

function followActivity(force=false) {
  if (!activeEvent) return;
  const trail = [activeSection.details,activeStep.details];
  const kind = eventContent.get(activeEvent).event.kind;
  if (force || streamedKinds.has(kind) || kind === "model_retry") trail.push(activeEvent);
  for (const details of openTrail) {
    if (!trail.includes(details) && !details.dataset.manual) details.open = false;
  }
  for (const details of trail) {
    if (force || !details.dataset.manual) details.open = true;
  }
  openTrail = trail;
  paintActivityEvent(activeEvent);
}

function atActivityTail() {
  return activityContainer.scrollHeight - activityContainer.clientHeight - activityContainer.scrollTop < 24;
}

function updateJump() {
  $("jump-activity").disabled = !activeEvent || (atActivityTail() && activeSection.details.open && activeStep.details.open && activeEvent.open);
}

function syncActivity() {
  if (!current) return;
  const follow = !paintedEntries || atActivityTail();
  if (!activities.length) {
    if (!activityContainer.firstChild) activityContainer.append(el("p",t("该批次暂无活动记录。","No activity has been recorded for this batch."),"empty-copy"));
  } else {
    if (!paintedEntries) activityContainer.replaceChildren();
    if (activeEvent) paintActivityEvent(activeEvent);
    for (let index = paintedEntries; index < activities.length; index++) {
      appendActivityEvent(activities[index]);
    }
    paintedEntries = activities.length;
    if (follow) followActivity();
  }
  if (follow) activityContainer.scrollTop = activityContainer.scrollHeight;
  updateJump();
}

function relabelActivity() {
  const disclosures = Array.from(activityContainer.querySelectorAll(".activity-disclosure"));
  const previous = disclosures.map(node=>({open:node.open,manual:node.dataset.manual}));
  const trail = openTrail.map(node=>disclosures.indexOf(node));
  const atTail = atActivityTail();
  const scroll = activityContainer.scrollTop;
  paintedEntries = 0;
  activeSection = activeStep = activeEvent = undefined;
  openTrail = [];
  activityContainer.replaceChildren();
  syncActivity();
  const rebuilt = Array.from(activityContainer.querySelectorAll(".activity-disclosure"));
  rebuilt.forEach((node,index)=>{
    if (!previous[index]) return;
    node.open = previous[index].open;
    if (previous[index].manual) node.dataset.manual = "true";
    if (node.open && eventContent.has(node)) paintActivityEvent(node);
  });
  openTrail = trail.map(index=>rebuilt[index]).filter(Boolean);
  activityContainer.scrollTop = atTail ? activityContainer.scrollHeight : scroll;
  updateJump();
}

function flushActivity() {
  activityPaint = undefined;
  const previousLatest = latestActivityRound;
  for (const event of queuedActivity) {
    const historical = event.kind === "plan" || event.kind === "observe" ? /^第 (\d+) 轮/.exec(event.title) : null;
    activityRound = event.round ?? (historical ? Number(historical[1]) : activityRound);
    latestActivityRound = Math.max(latestActivityRound,activityRound);
    // Stop/pause events can carry stage "queued" even while preparing the baseline.
    if (event.kind === "status" && event.status === "running") preparingBaseline = false;
    if (event.kind === "status" && event.status === "preparing") preparingBaseline = true;
    const section = preparingBaseline || baselineStages.has(event.stage) || baselineTitles.has(event.title) ? 0 : activityRound;
    if (event.kind === "status" && ["ready","paused","cancelled","failed"].includes(event.status)) preparingBaseline = false;
    const last = activities.at(-1);
    if (last && streamedKinds.has(event.kind) && last.kind === event.kind && last.title === event.title &&
        last.section === section && last.request_id === event.request_id && last.stream === event.stream) last.text += event.text;
    else activities.push({...event,section});
  }
  queuedActivity = [];
  if (current && previousLatest !== latestActivityRound) {
    renderActivityStatus();
    refresh();
  }
  syncActivity();
}

function connectActivity(id) {
  if (id === activityBatch) return;
  activitySource?.close();
  if (activityPaint !== undefined) cancelAnimationFrame(activityPaint);
  activitySource = activityPaint = undefined;
  activityBatch = id;
  preparingBaseline = false;
  activityRound = latestActivityRound = 1;
  activities.length = 0;
  paintedEntries = 0;
  activeSection = activeStep = activeEvent = undefined;
  openTrail = [];
  activityContainer.replaceChildren();
  queuedActivity = [];
  updateJump();
  if (!id) return;
  const source = new EventSource(`/api/batches/${id}/activity`);
  activitySource = source;
  source.addEventListener("activity", message => {
    if (source !== activitySource) return;
    try {
      queuedActivity.push(JSON.parse(message.data));
    } catch {
      return;
    }
    if (activityPaint === undefined) activityPaint = requestAnimationFrame(flushActivity);
  });
}

const form = $("create-form");
const field = (name) => form.elements.namedItem(name);
let modelRequest = 0;

async function getOptions() {
  if (!options) options = await api("/api/options");
  return options;
}

function supportedSearchGoal(view) {
  const goal = field("search_goal").value;
  if (!view.search_goals?.includes(goal)) {
    throw new Error(t("当前工作台后端版本较旧。请重启工作台服务并刷新页面后再创建批次。",
      "The workbench server is out of date. Restart it and refresh this page before creating a batch."));
  }
  return goal;
}

function setOptions(select, rows, selectedValue) {
  select.replaceChildren(...rows.map(([value,label]) => new Option(label,value)));
  if (rows.some(([value])=>value===selectedValue)) select.value=selectedValue;
  syncSelect(select);
}

function checked(name) {
  return [...form.querySelectorAll(`input[name="${name}"]:checked`)].map(input=>input.value);
}

function checkbox(name, value, label, isChecked=false) {
  const input = el("input");
  Object.assign(input,{type:"checkbox",name,value,checked:isChecked});
  return append(el("label"),input,document.createTextNode(label));
}

function showMetricOptions() {
  const choices = resilienceMetrics.map(metric=>checkbox("report_metric",metric.id,metricLabel(metric),true));
  const score = checkbox("report_metric",resilienceScoreMetric.id,metricLabel(resilienceScoreMetric),true);
  score.querySelector("input").setAttribute("aria-describedby","resilience-formula");
  const formula = append(el("span",null,"metric-formula"),
    el("strong",t("综合指数 = 100 / (1 + 平均热负担)","Score = 100 / (1 + mean heat burden)")),
    el("span",t("各热区等权。单区热负担为以下五项的平均值：",
      "Zones are weighted equally. Each zone’s heat burden is the mean of these five terms:")),
    el("span",t("超限度时 / (10 × H)；超限时长 / H；max(0, 断电峰值 − 阈值) / 10；max(0, H − 首次超限时间) / H；复电后恢复时间 / 72。",
      "Degree-hours / (10 × H); exceedance duration / H; max(0, peak − threshold) / 10; max(0, H − time to first exceedance) / H; recovery time / 72.")),
    el("span",t("H 是断电小时数。SET 阈值为 30 °C。观测窗内未超限按 H 计，复电后 72 小时内未恢复按 72 小时计。",
      "H is the outage duration in hours. The SET threshold is 30 °C. No exceedance is counted at H, and no recovery within 72 h is counted at 72 h.")));
  formula.id = "resilience-formula";
  formula.setAttribute("role","tooltip");
  $("metric-options").replaceChildren(...choices,append(el("span",null,"metric-with-formula"),score,formula));
}

function filterZones() {
  const filter = $("zone-filter").value.trim().toLowerCase();
  for (const label of $("zone-options").querySelectorAll("label")) {
    label.hidden = !label.textContent.toLowerCase().includes(filter);
  }
}

function selectedZonesChanged() {
  const selectedZones = checked("zone");
  const count = selectedZones.length;
  $("zone-count").textContent = count ? t(`已选 ${count} 个 · ${selectedZones.join("、")}`,
    `${count} ${count === 1 ? "zone" : "zones"} selected · ${selectedZones.join(", ")}`) :
    t("请选择至少一个热区。","Select at least one zone.");
  const bedrooms = new Set(checked("bedroom"));
  $("bedroom-options").replaceChildren(...selectedZones.map(zone=>checkbox("bedroom",zone,zone,bedrooms.has(zone))));
}

function updateAnnual() {
  const groups = checked("annual_group");
  const occupied = groups.includes("occupied_overheat");
  $("annual-settings").hidden = !groups.length;
  $("annual-cooling").hidden = !groups.some(group=>["cooling_demand","peak_cooling_load"].includes(group));
  $("annual-hvac").hidden = !groups.includes("hvac_electricity");
  $("annual-occupied").hidden = !occupied;
  field("annual_weather").required = Boolean(groups.length);
  field("threshold_c").required = field("threshold_basis").required = occupied;
}

function lines(name) {
  return field(name).value.split("\n").map(line=>line.trim()).filter(Boolean);
}

function makeAnnualSettings() {
  const groups = checked("annual_group");
  if (!groups.length) return undefined;
  const annual = {groups,weather_id:field("annual_weather").value};
  if (groups.includes("occupied_overheat")) Object.assign(annual,{
    threshold_c:Number(field("threshold_c").value),threshold_basis:field("threshold_basis").value.trim(),
    bedroom_zones:checked("bedroom"),
  });
  if (!$("annual-cooling").hidden) {
    const sources = lines("cooling_sources").map(line=>{
      const [key,weight,...rest] = line.split("|").map(part=>part.trim());
      if (!key || !Number.isFinite(Number(weight)) || Number(weight) <= 0 || rest.length) {
        throw new Error(t("供冷输出须每行填写一个键及正权重，中间用 | 分隔。","Enter one cooling output key and positive weight per line, separated by |."));
      }
      return {key,weight:Number(weight)};
    });
    if (sources.length) annual.cooling_sources = sources;
    if (field("cooling_scope").value.trim()) annual.cooling_scope = field("cooling_scope").value.trim();
    if (field("conditioned_area_m2").value) annual.conditioned_area_m2 = Number(field("conditioned_area_m2").value);
    if (field("conditioned_area_basis").value.trim()) annual.conditioned_area_basis = field("conditioned_area_basis").value.trim();
  }
  if (groups.includes("hvac_electricity")) {
    const meters = lines("hvac_meters");
    if (meters.length) annual.hvac_meters = meters;
    if (field("hvac_scope").value.trim()) annual.hvac_scope = field("hvac_scope").value.trim();
  }
  return annual;
}

function formError(error) {
  $("form-error").textContent = error?.message || "";
  $("form-error").hidden = !error;
}

let modelOptions = [];
function showApplicableOptions() {
  const scenario = {scenario:"outage", outage_date:field("outage_date").value,
                    start_hour:Number(field("start_hour").value), outage_hours:Number(field("outage_hours").value)};
  const applicable = modelOptions.filter(o => !o.required || (!checked("annual_group").length &&
    Object.entries(o.required).every(([k,v])=>scenario[k]===v)));
  $("manual-options").replaceChildren(...applicable.map(({id,parameter:p,labels}) =>
    el("p", [labels ? t(...labels) : "",id,p.name + " " + p.value + (p.unit === "1" ? "" : " " + p.unit)]
       .filter(Boolean).join(" · "))));
}

async function loadTargets() {
  modelOptions = [];
  $("manual-options").replaceChildren();
  const request = ++modelRequest;
  const model = options.models.find(item=>item.id===field("baseline").value);
  if (!model) return;
  setOptions(field("weather_id"),options.weather.map(item=>[item.id,`${localizeMeasure(item.model_title)} · ${item.name}`]),model.weather_id);
  const weather = options.annual_weather;
  setOptions(field("annual_weather"),weather.map(item=>[item.id,`${localizeMeasure(item.model_title)} · ${item.name}`]),
             weather.find(item=>item.id.startsWith(`annual/${model.model_id}/`))?.id);
  field("outage_date").value = model.model_id.startsWith("taoyuan") ? "2026-08-09" : model.model_id.startsWith("liyuan") ? "2023-07-26" : "";
  $("zone-options").replaceChildren();
  $("zone-count").classList.add("loading-label");
  $("zone-count").textContent = t("正在读取模型热区…","Loading model zones…");
  $("zone-filter").value = "";
  $("create-submit").disabled = true;
  try {
    const query = new URLSearchParams({model_id:model.model_id, revision:model.revision});
    const data = await api(`/api/targets?${query}`);
    if (request !== modelRequest) return;
    modelOptions = data.options || [];
    showApplicableOptions();
    const preferred = data.zones.find(zone=>zone === "TZ_F05_B518" || zone === "TZ_F09_R03");
    const sorted = preferred ? [preferred, ...data.zones.filter(zone=>zone !== preferred)] : data.zones;
    $("bedroom-options").replaceChildren();
    $("zone-options").replaceChildren(...sorted.map(zone=>checkbox("zone",zone,zone,zone === preferred)));
    selectedZonesChanged();
    $("create-submit").disabled = !data.zones.length;
    formError(data.zones.length ? null : new Error(t("该模型中没有可用的评价热区。","This model has no available evaluation zones.")));
  } catch(error) {
    if (request === modelRequest) {
      $("zone-count").textContent = "";
      formError(error);
    }
  } finally {
    if (request === modelRequest) $("zone-count").classList.remove("loading-label");
  }
}

async function openCreate(seed=null) {
  field("memory_keys").value = seed?.key || "";
  field("manual_order").value = "";
  field("memory_keys").closest("details").open = Boolean(seed);
  const c = seed?.case;
  if (seed) {
    field("feedback").value = "full";
    syncSelect(field("feedback"));
    field("max_rounds").value = "1";
  }
  formError(null);
  $("create-submit").disabled = true;
  showMetricOptions();
  field("description").value = "";
  $("create-dialog").showModal();
  try {
    options = await api("/api/options");
    const view = options;
    supportedSearchGoal(view);
    const pinned = c && view.models.find(m=>m.model_id===c.model_id && m.revision===c.revision);
    if (seed && !pinned) throw new Error(t("找不到来源模型版本。","Source model revision is unavailable."));
    setOptions(field("baseline"),view.models.map(row=>[row.id,`${localizeMeasure(row.title)} · ${row.revision}`]),
               pinned?.id || view.models.findLast(row=>row.model_id.startsWith("taoyuan"))?.id);
    setOptions(field("planner"),[["reference",referenceStrategy()],...view.planners.map((m,i)=>[String(i),`${m.model} · ${m.profile}`])]);
    const existing = seed ? [] : checked("annual_group");
    $("annual-groups").replaceChildren(...Object.entries(view.annual_groups)
      .map(([key,label])=>checkbox("annual_group",key,t(label,annualGroupLabels[key] || label),existing.includes(key))));
    updateAnnual();
    if (!view.models.length) formError(new Error(t("没有可用的 OpenStudio 基准与 EPW 天气。","No OpenStudio baselines with EPW weather are available.")));
    await loadTargets();
    if (seed && $("create-dialog").open && field("memory_keys").value===seed.key) {
      for (const name of ["weather_id","start_hour","outage_hours"]) {
        field(name).value = String(c[name] ?? (name==="outage_hours"?24:"00"));
        syncSelect(field(name));
      }
      field("outage_date").value = c.outage_date;
      showApplicableOptions();
      for (const zone of form.querySelectorAll('input[name="zone"]')) zone.checked=c.zones.includes(zone.value);
      selectedZonesChanged();
      if (checked("zone").length!==c.zones.length || !field("weather_id").value) {
        $("create-submit").disabled=true;
        formError(new Error(t("来源气象或热区已变更。","The source weather or zone set changed.")));
      }
    }
  } catch(error) {formError(error);}
}

form.onsubmit = async (event) => {
  event.preventDefault();
  const model = options.models.find(item=>item.id===field("baseline").value);
  const modelOption = options.planners[Number(field("planner").value)];
  const button = $("create-submit");
  button.disabled = true;
  button.textContent = t("正在创建…","Creating…");
  formError(null);
  try {
    const zones = checked("zone");
    if (!zones.length) throw new Error(t("请选择至少一个评价热区。","Select at least one evaluation zone."));
    const payload = {description:field("description").value.trim(),model_id:model.model_id,revision:model.revision,weather_id:field("weather_id").value,
                     outage_date:field("outage_date").value,start_hour:field("start_hour").value,
                     outage_hours:Number(field("outage_hours").value),zones,
                     feedback:field("feedback").value, search_goal:supportedSearchGoal(options),
                     planner_failure:field("planner_failure").value,
                     memory_keys:field("memory_keys").value.trim().split(/\s+/).filter(Boolean),
                     manual_order:field("manual_order").value.trim().split(/\s+/).filter(Boolean),
                     max_rounds:Number(field("max_rounds").value),resilience_index:"SET",
                     report_metrics:checked("report_metric"),
                     policy:modelOption?"model":"reference",...modelOption,annual:makeAnnualSettings()};
    const result = await api("/api/batches",payload);
    $("create-dialog").close();
    choose(result.id);
  } catch(error) {formError(error);}
  finally {button.disabled = false;button.textContent = t("创建批次","Create Batch");}
};

async function control(action, id) {
  showError("action-error");
  try {
    await api(`/api/batches/${id}/${action}`,{});
    refresh();
  } catch(error) {
    if (id === selected) showError("action-error",error.message);
  }
}

// Reuse the standalone, server-rendered usage report without leaking table styles.
const usageDialog = $("usage-dialog");
const usageRoot = $("usage-body").attachShadow({mode:"open"});
for (const href of ["/style.css","/usage.css"]) {
  const sheet = document.createElement("link");
  sheet.rel = "stylesheet";
  sheet.href = href;
  usageRoot.append(sheet);
}
const report = document.createElement("div");
usageRoot.append(report);
let usageRequest;
async function loadUsage() {
  usageRequest?.abort();
  const request = usageRequest = new AbortController();
  report.textContent = "Loading usage…";
  try {
    const response = await fetch("/usage?batch="+encodeURIComponent(selected || ""),{signal:request.signal});
    if (!response.ok) throw new Error();
    const page = new DOMParser().parseFromString(await response.text(),"text/html");
    const content = page.querySelector(".usage-report");
    if (!content) throw new Error();
    if (!request.signal.aborted) report.replaceChildren(content);
  } catch {
    if (!request.signal.aborted) report.textContent = "Usage unavailable. Select Refresh to retry.";
  }
}
$("usage-link").onclick = () => { usageDialog.showModal(); loadUsage(); };
$("usage-refresh").onclick = loadUsage;
usageDialog.onclose = () => usageRequest?.abort();

const manageDialog = $("manage-dialog");
const deleteDialog = $("delete-batch-dialog");
const confirmDeleteDialog = $("confirm-delete-dialog");
let deleteTarget;

function managementRow(batch) {
  const title = append(el(batch.deleted ? "div" : "button",null,"managed-batch-name"),el("strong",batch.title),pill(batch.status));
  if (batch.deleted) {
    title.append(el("small",t("旧归档","Legacy archive"),"evidence"));
  } else {
    title.type = "button";
    if (batch.id === selected) {
      title.setAttribute("aria-current","true");
      title.append(el("small",t("当前批次","Current"),"managed-batch-current"));
    }
    title.onclick = () => {
      manageDialog.close();
      if (batch.id !== selected) choose(batch.id);
    };
  }
  const button = el("button",t("删除","Delete"),"danger");
  button.setAttribute("aria-label",t(`删除批次 ${batch.title}`,`Delete batch ${batch.title}`));
  button.onclick = () => {
    deleteTarget = batch;
    $("delete-batch-context").textContent = t(`将永久删除「${batch.title}」的批次配置、轮次记录、活动日志和模型快照。模型库与独立保存的仿真证据会保留。`,
      `This will permanently delete the configuration, round records, activity logs, and model snapshot for “${batch.title}”. The model library and separately saved simulation evidence will be kept.`);
    deleteDialog.returnValue = "cancel";
    deleteDialog.showModal();
  };
  if (batch.description) title.append(el("small",batch.description,"batch-description"));
  return append(el("li"),title,button);
}

async function loadManagement() {
  showError("manage-feedback");
  $("manage-list").replaceChildren(el("li",t("正在加载批次…","Loading batches…"),"loading-label"));
  try {
    const {batches} = await api("/api/batches?include_deleted=1");
    $("manage-list").replaceChildren(...(batches.length ? batches.map(managementRow) : [el("li",t("暂无实验批次。","No research batches yet."),"empty-copy")]));
  } catch(error) {
    $("manage-list").replaceChildren();
    showError("manage-feedback",error.message);
  }
}

$("manage-batches").onclick = () => {
  manageDialog.showModal();
  loadManagement();
};
$("new-batch").onclick = $("manage-new").onclick = () => {
  if (manageDialog.open) manageDialog.close();
  openCreate();
};
deleteDialog.onclose = () => {
  if (deleteDialog.returnValue !== "next") return;
  $("confirm-delete-context").textContent = t(`确定永久删除「${deleteTarget.title}」？此操作无法撤销。`,
    `Permanently delete “${deleteTarget.title}”? This action cannot be undone.`);
  showError("delete-batch-error");
  confirmDeleteDialog.showModal();
};
$("cancel-delete-batch").onclick = () => confirmDeleteDialog.close();
confirmDeleteDialog.oncancel = event => {
  if ($("cancel-delete-batch").disabled) event.preventDefault();
};
$("delete-batch-form").onsubmit = async event => {
  event.preventDefault();
  const submit = event.currentTarget.querySelector('[type="submit"]');
  const batch = deleteTarget;
  submit.disabled = $("cancel-delete-batch").disabled = true;
  showError("delete-batch-error");
  try {
    await api(`/api/batches/${batch.id}/delete`,{confirm:batch.id});
    confirmDeleteDialog.close();
    if (selected === batch.id) choose(undefined);
    else refresh();
    await loadManagement();
  } catch(error) {
    showError("delete-batch-error",error.message);
  } finally {
    submit.disabled = $("cancel-delete-batch").disabled = false;
  }
};
for (const id of ["close-create","cancel-create"]) $(id).onclick = () => $("create-dialog").close();
field("baseline").onchange = loadTargets;
$("zone-filter").oninput = filterZones;
$("zone-options").onchange = selectedZonesChanged;
$("annual-groups").onchange = () => {updateAnnual(); showApplicableOptions();};
for (const name of ["outage_date","start_hour","outage_hours"]) {
  field(name).addEventListener("change",showApplicableOptions);
}
activityContainer.onscroll = updateJump;
activityContainer.addEventListener("toggle",updateJump,true);
new ResizeObserver(updateJump).observe(activityContainer);
$("jump-activity").onclick = () => {
  followActivity(true);
  activityContainer.scrollTop = activityContainer.scrollHeight;
  updateJump();
};
$("report-round").onchange = (event) => selectRound(Number(event.target.value));
$("report-zone").onchange = (event) => {reportZone = event.target.value; renderRoundReport();};
$("curve-index").onchange = event => {curveIndex = event.target.value; renderRoundReport();};
$("annual-report-zone").onchange = (event) => {annualReportZone = event.target.value; renderRoundReport();};
$("prepare").onclick = () => control("prepare",selected);
const stopDialog = $("stop-dialog");
stopDialog.onclose = () => {
  if (stopDialog.returnValue === "stop") control("stop",stopDialog.dataset.batch);
};
const extendForm = $("extend-form");
$("experiment-action").onclick = event => {
  const action = event.currentTarget.dataset.action;
  if (action === "resume") {
    control("resume",selected);
    return;
  }
  if (action === "stop") {
    stopDialog.dataset.batch = selected;
    stopDialog.returnValue = "back";
    stopDialog.showModal();
    return;
  }
  extendForm.dataset.batch = selected;
  const field = extendForm.elements.namedItem("rounds");
  field.max = current.remaining_strategies;
  field.value = "1";
  $("extend-context").textContent = t(`「${titleFor(current)}」本次可追加 1–${field.max} 轮，已完成的轮次和基线会保留。`,
    `Add 1–${field.max} rounds to “${titleFor(current)}”. Completed rounds and the baseline will be kept.`);
  $("extend-error").hidden = true;
  $("extend-dialog").showModal();
};
$("cancel-extend").onclick = () => $("extend-dialog").close();
extendForm.onsubmit = async event => {
  event.preventDefault();
  const submit = extendForm.querySelector('[type="submit"]');
  submit.disabled = true;
  $("extend-error").hidden = true;
  const rounds = Number(extendForm.elements.namedItem("rounds").value);
  try {
    await api(`/api/batches/${extendForm.dataset.batch}/extend`,{rounds});
    $("extend-dialog").close();
    refresh();
  } catch(error) {
    $("extend-error").textContent = error.message;
    $("extend-error").hidden = false;
  } finally {
    submit.disabled = false;
  }
};
$("replay-round").onclick = () => {
  const form = $("replay-form");
  form.dataset.batch = selected;
  form.dataset.round = String(roundNumber());
  $("replay-context").textContent = t(`复跑第 ${roundNumber()} 轮的已保存方案。新轮次将使用本批次基线，并生成独立的结果。`,
    `Rerun the saved plan for round ${roundNumber()}. The new round uses this batch’s baseline and produces separate results.`);
  $("replay-error").hidden = true;
  $("replay-dialog").showModal();
};
$("cancel-replay").onclick = () => $("replay-dialog").close();
$("replay-form").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    await api(`/api/batches/${form.dataset.batch}/replay`, {round:Number(form.dataset.round)});
    $("replay-dialog").close();
    selectRound(undefined);
    refresh();
  } catch(error) {
    $("replay-error").textContent = error.message;
    $("replay-error").hidden = false;
  } finally {
    submit.disabled = false;
  }
};
const plannerForm = $("planner-form");
$("change-planner").onclick = async () => {
  $("planner-error").hidden = true;
  plannerForm.dataset.batch = selected;
  const active = current.state.planner || current.contract.planner;
  const select = plannerForm.elements.namedItem("planner");
  const submit = plannerForm.querySelector('[type="submit"]');
  submit.disabled = true;
  $("planner-dialog").showModal();
  try {
    const view = await getOptions();
    const index = view.planners.findIndex(model => model.profile === active?.profile && model.model === active?.model);
    setOptions(select,[["reference",referenceStrategy()],...view.planners.map((model,i)=>[String(i),`${model.model} · ${model.profile}`])],
      index === -1 ? "reference" : String(index));
    submit.disabled = false;
  } catch(error) {
    $("planner-error").textContent = error.message;
    $("planner-error").hidden = false;
  }
};
$("cancel-planner").onclick = () => $("planner-dialog").close();
plannerForm.onsubmit = async event => {
  event.preventDefault();
  const submit = plannerForm.querySelector('[type="submit"]');
  submit.disabled = true;
  const choice = options.planners[Number(plannerForm.elements.namedItem("planner").value)];
  try {
    await api(`/api/batches/${plannerForm.dataset.batch}/planner`,choice ? {policy:"model",...choice} : {policy:"reference"});
    $("planner-dialog").close();
    refresh();
  } catch(error) {
    $("planner-error").textContent = error.message;
    $("planner-error").hidden = false;
  } finally {
    submit.disabled = false;
  }
};
for (const select of document.querySelectorAll("select")) enhanceSelect(select);
applyLanguage();
$("language-toggle").onclick = () => {
  language = t("en","zh-CN");
  localStorage.setItem(languageKey,language);
  applyLanguage();
  relabelActivity();
  render();
  refresh();
};
refresh();
// Keep SSE connected, but skip expensive report polling while the tab is hidden.
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
setInterval(() => { if (!document.hidden) refresh(); },1600);

$("archive-episodes").onclick = async () => {
  const id = selected, note = $("evidence-note");
  note.textContent = t("正在审计批次…","Checking study…");
  try {
    const {key} = await api(`/api/batches/${id}/memory`,{confirm:id});
    if (selected === id) note.textContent = t("新建批次时可填入此记忆哈希 ","Use this hash in a new batch ") + key;
  } catch (error) { if (selected === id) note.textContent = error.message; }
};
$("read-confirmation").onclick = async () => {
  const id = selected, note = $("evidence-note");
  note.textContent = t("正在核验 IDF 和 SQL…","Checking IDF and SQL…");
  try {
    const data = await api(`/api/batches/${id}/confirmation`);
    if (selected !== id) return;
    note.replaceChildren(el("p",t(
      `最近完成 · ${data.criterion} · 初筛 ${data.screened} 组（复用 ${data.screened_reused}） · 以下为 1 分钟复核（复用 ${data.confirmed_reused}）`,
      `Latest · ${data.criterion} · ${data.screened} screened (${data.screened_reused} reused) · 1 min confirmation (${data.confirmed_reused} reused)`)));
    const base = data.rows.find(row => !row.parameters.length);
    for (const row of data.rows) {
      const name = row.parameters.map(p=>p.unit === "m" ? format(p.value*1000, "mm") : "SHGC "+format(p.value)).join(" + ") || t("基准","Baseline");
      const score = format(row.scores.SET) + (row === base ? "" : " ("+delta(row.scores.SET-base.scores.SET)+")");
      note.append(el("p",`${name} · SET ${score} · ${t("最高室温","Peak air")} ${format(row.air_peak_c)} °C`));
    }
    note.append(el("p",data.path));
  } catch (error) { if (id === selected) note.textContent = error.message; }
};

function renderMatrix(state,contract,job,active) {
  const panel = $("matrix-panel"), list = $("matrix-options");
  const kinds = ["window_glazing","roof_insulation"];
  const options = (contract.candidates || []).filter(c=>kinds.includes(c.type));
  panel.hidden = state.status !== "completed" || contract.case.feedback === "masked" ||
    !kinds.every(kind=>options.some(c=>c.type===kind));
  $("read-confirmation").disabled = active;
  if (panel.hidden) return;
  const key = [state.study_id,job?.job_id,document.documentElement.lang].join("/");
  if (panel.dataset.key !== key) {
    panel.dataset.key = key;
    list.replaceChildren();
    for (const kind of kinds) {
      const group = el("fieldset");
      group.append(el("legend",kind === kinds[0] ? t("全楼外窗 SHGC","All windows · SHGC") : t("全楼屋面保温","All roofs · insulation")));
      for (const c of options.filter(c=>c.type===kind)) {
        const p = c.parameter, label = p.unit==="m" ? format(p.value*1000,"mm") : format(p.value);
        group.append(checkbox("matrix-value",c.id,label,job?.ids.includes(c.id) || false));
      }
      list.append(group);
    }
  }
  if (active) panel.open = true;
  for (const input of list.querySelectorAll("input")) input.disabled = active;
  const selectedIds = () => [...list.querySelectorAll("input:checked")].map(c=>c.value);
  const update = () => {
    const ids = selectedIds();
    const [a,b] = kinds.map(kind=>options.filter(c=>c.type===kind && ids.includes(c.id)).length);
    const count = (a+1)*(b+1);
    $("matrix-count").textContent = t(`${count} 组初筛，含基准 · 4 组原步长复核`,`${count} screening cases including baseline · 4 confirmations`);
    $("matrix-submit").disabled = active || !a || !b;
  };
  list.onchange = update;
  update();
  $("matrix-resume").hidden = !["interrupted","failed","cancelled"].includes(job?.status);
  $("matrix-stop").hidden = !active || job?.status === "stopping";
  const phase = job?.phase === "confirming" ? t("1 分钟复核","1 min confirmation") : t("10 分钟筛选","10 min screening");
  $("matrix-status").textContent = job ? [status(job.status),active && phase,job.error].filter(Boolean).join(" · ") : "";
  const send = async payload => {
    const id = state.study_id;
    try {
      await api(`/api/batches/${id}/matrix`,payload);
      if (selected === id) {
        $("evidence-note").replaceChildren();
        refresh();
      }
    } catch(error) { if (selected === id) $("evidence-note").textContent = error.message; }
  };
  $("matrix-submit").onclick = () => send({ids:selectedIds()});
  $("matrix-resume").onclick = () => send({resume:job.job_id});
  $("matrix-stop").onclick = () => send({stop:job.job_id});
  if (job?.status === "completed" && panel.dataset.report !== key) {
    panel.dataset.report = key;
    $("read-confirmation").click();
  }
}

installContext({api, t, el, selected:()=>selected, navigate:(id,round)=>{
  choose(id);
  roundsSelected = round;
}, transfer:async (key,conditions)=>{
  await openCreate({key,case:conditions});
}});
