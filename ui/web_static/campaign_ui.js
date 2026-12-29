import {enhanceSelect} from "./select.js"

export const $ = id => document.getElementById(id)
const key = "autoresearch.language"
document.documentElement.lang = localStorage.getItem(key)==="en" ? "en" : "zh-CN"
export const lang = () => document.documentElement.lang
export const t = (zh,en) => lang()==="en" ? en : zh
export function toggleLanguage(){
  document.documentElement.lang = t("en","zh-CN")
  localStorage.setItem(key,lang())
}
export const esc = x => String(x ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))
export const num = (x,n=2)=>Number.isFinite(x)?x.toFixed(n):"—"
export const option = (v,s,picked=false)=>`<option value="${esc(v)}" ${picked?"selected":""}>${esc(s)}</option>`
export const json = data=>`<pre>${esc(JSON.stringify(data,null,2))}</pre>`
export const enhance = node=>node.querySelectorAll("select:not(.select-source)").forEach(enhanceSelect)
export const when = time=>new Date(time).toLocaleString(lang(),{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false})
export const stageNames = {
  planner:["研究计划","Research Plan"],orchestrator:["实验设计","Experiment Design"],
  usage:["资源消耗","Time & Tokens"],executor:["实验结果","Experiment Results"],memory:["研究记忆","Research Memory"],
}
export const methods = {auto:["自主选择","Automatic"],ablation:["消融对照","Ablation"],lhs:["拉丁超立方","Latin hypercube"],bayes:["贝叶斯优化","Bayesian optimization"],beam:["束搜索","Beam search"]}
export const toolName = k=>k==="factorial"?t("全因子设计","Factorial"):methods[k]?t(...methods[k]):k
const states = {
  planning:["规划中","Planning"],designing:["设计中","Designing"],resumed:["已继续","Resumed"],
  ready:["已就绪","Ready"],preparing:["准备中","Preparing"],planned:["已规划","Planned"],designed:["待执行","Designed"],
  running:["执行中","Running"],queued:["排队中","Queued"],pending:["待执行","Pending"],settled:["已结算","Settled"],
  verified:["已核验","Verified"],completed:["已完成","Completed"],cancelled:["已取消","Cancelled"],
  stopping:["停止中","Stopping"],interrupted:["已中断","Interrupted"],failed:["失败","Failed"],budget_exhausted:["预算用完","Budget reached"],
  round_limit:["轮次结束","Round limit"],computed:["已计算","Computed"],simulating:["仿真中","Simulating"],
  checking_inputs:["检查输入","Checking inputs"],paused:["已暂停","Paused"],saved:["已保存","Saved"],
  auditing:["核验中","Auditing"],finished:["已完成","Finished"],preparing_baseline:["准备基准","Preparing baseline"]
}
export const status = k=>states[k]?t(...states[k]):k||""
export const badge = k=>`<span class="pill ${esc(k)}">${esc(status(k))}</span>`
const translations = {
  "请选择完整的研究条件。":"Complete the research settings.",
  "采样种子与已确认契约不符。":"The seed differs from the approved design.",
  "请选择有效的实验批次。":"Select an available batch.",
  "仅窗和屋面支持组合。其他措施请独立分批，使用基准原步长。":"Only windows and roofs can be combined. Run other measures separately at the baseline timestep.",
  "请选择已完成的研究计划。":"Select a completed plan.",
  "请等待实验执行结束再重跑。":"Wait for execution to finish before rerunning.",
  "任务状态已变化，请刷新。":"Task status changed. Refresh to continue.",
  "请使用 96 字以内的研究名称。":"Use at most 96 characters for the research name.",
  "请选择有方案记录的轮次。":"Choose a round with recorded designs.",
  "设计或计划已变化。":"The design or plan has changed.",
  "基准准备失败。":"Baseline preparation failed.",
  "桃源 11A 栋 B 座":"Taoyuan 11A Block B","荔园 2 栋":"Liyuan Block 2","校准版":"Calibrated",
  "全楼屋面":"All roofs","全楼外墙新增":"Added wall insulation","全楼外露屋面":"Exposed roofs","全楼外窗":"All windows",
  "高反射屋面":"Reflective roof","外遮阳":"Shading","内玻璃门":"Inner glass doors · ","外窗固定":"Fixed window opening",
  "全天关闭":"Closed all day","全天开启":"Open all day","夜间开启":"Night opening ",
  "阳台较凉时开启":"Open when the balcony is cooler","阳台比焓较低时开启":"Open at lower balcony enthalpy",
  "阳台较凉且含湿量较低时开启":"Open when the balcony is cooler and drier",
  "卧室与阳台温差（卧室减阳台）超过":"Open when bedroom minus balcony temperature exceeds","°C 时开启":"°C",
  "白色模塑聚苯板 EPS":"White EPS","带表皮挤塑聚苯板 XPS":"Skinned XPS",
  "屋面岩棉板":"Rock wool board","外墙岩棉板":"Rock wool board","岩棉带":"Rock wool strip","泡沫玻璃板":"Foam glass board",
  "水平挑檐加双侧竖板":"Overhang and side fins","双侧竖板":"Side fins","水平挑檐":"Overhang",
  "请重新选择已配置的模型。":"Select an available model.",
  "研究基准已变化，请重新规划。":"The baseline has changed. Generate a new research plan.",
  "共享原状与本次研究的基准不匹配。":"The shared control does not match this study’s verified baseline.",
  "该计划已锁定设计，请新建研究计划。":"This design is locked. Start a new research plan.",
  "仅窗和屋面支持组合。其他措施请独立分批，使用基准原步长。":"Only windows and roofs can be combined. Run other measures separately at the baseline timestep.",
  "设计工具与指定方法不符。":"The proposed method differs from your selection.",
  "设计参数超出冻结候选范围。":"The design uses unavailable options.",
  "消融对照首轮需容纳原状、各单项和组合。":"Increase the run limit to include the control, individual measures and their combination.",
  "批次设计超过授权的轮数或每轮方案上限。":"The design exceeds the round or run limit.",
  "批次引用的假设不存在。":"The design references an unknown hypothesis.",
  "模型返回的结构不符合研究契约，请重新生成。":"The model response did not match the research schema. Try again.",
  "模型未调用指定工具，未保存或派发实验。请重试或更换模型。":"Required tool call missing. Retry or change the model.",
  "该基准已有任务运行，请等待当前操作结束。":"This baseline is busy. Wait for the current job to finish.",
  "模型返回的批次数与预算不符。":"The model returned a different number of batches.",
  "措施重复、未开放或超出本次研究范围。":"Duplicate or unauthorized measure.",
  "研究授权 · ":"Research permissions · ","模型假设 H":"Model hypothesis H","实验设计 H":"Experiment design H",
  "缺少措施。":"No measures provided.","措施重复 · ":"Duplicate measure · ",
  "措施未获授权 · ":"Unauthorized measure · ","可用 ID · ":"Allowed IDs · "
}
export function local(text){
  let label=String(text??"")
  if(lang()==="en"){
    label=label.replace(/同一年度的天气须覆盖断电前 14 天、(\d+) 小时断电及复电后 72 小时。/g,
      "Weather must cover 14 days before the $1 h outage through 72 h after it, within one year.")
    for(const [zh,en] of Object.entries(translations))label=label.replaceAll(zh,en)
  }
  return label
}
export async function api(path,body){
  const response=await fetch(path,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})
  const data=await response.json()
  if(!response.ok)throw new Error(data.error||t("请求失败","Request failed"))
  return data
}
export const metrics = {
  resilience_score:["热韧性综合指数","Resilience score","pts",1],
  degree_hours_c_h:["超限度时","Degree-hours above threshold","°C·h",-1],
  exceedance_duration_h:["超限时长","Exceedance duration","h",-1],
  peak_index_c:["断电峰值","Outage peak","°C",-1],
  time_to_first_exceedance_h:["首次超限时间","Time to first exceedance","h",1],
  recovery_time_h:["复电后恢复时间","Post-outage recovery time","h",-1]
}
export const metricName = k=>t(...metrics[k])
export const factorName = m=>m.labels[t(0,1)]||m.labels[0]
export function optionsLabel(item,ids){
  if(!ids.length)return t("原状对照","Control")
  return ids.map(id=>{
    const o=item?.options?.[id]
    if(!o)return id
    const label=local(o.label).replace(/solar_absorptance ([\d.]+) 1$/,t("太阳吸收率","Solar absorptance")+" $1")
    if(lang()==="en"&&o.factor==="window_glazing"&&label.includes(" · U ")){
      return "Glazing "+label.split(" ")[0]+" · U "+label.split(" · U ")[1]
    }
    if(lang()==="en"&&/[\u4e00-\u9fff]/.test(label)){
      const m=item.baseline.measures.find(m=>m.type===o.factor)
      return (m?factorName(m):o.factor)+" · "+label.replace(/[\u4e00-\u9fff]+/g," ").trim()+" · "+id
    }
    return label
  }).join(" + ")
}
