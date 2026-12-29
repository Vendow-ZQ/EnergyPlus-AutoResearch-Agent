import {api,t,esc,lang,when,badge,stageNames,num,toolName,optionsLabel} from "./campaign_ui.js"

import {metricsTable} from "./campaign_results.js"

let data, selected="", generation=0
export async function loadUsage(family){
  const stamp=++generation
  const next=await api("/api/research-tree"+(family?"?family="+encodeURIComponent(family):""))
  if(stamp!==generation)return false
  data=next
  return [...data.roots,...data.studies].some(r=>["running","planning","designing","preparing","queued","stopping","paused"].includes(r.status))
}
export function selectNode(key){selected=key}
function duration(value){
  if(value==null)return "—"
  if(value<60)return value.toFixed(2)+" s"
  const time=Math.round(value)
  return Math.floor(time/60)+" m "+String(time%60).padStart(2,"0")+" s"
}
function tokens(row,key="total"){
  if(!row.requests)return row.elapsed_s==null?"—":"0"
  const estimated=row.estimated_totals&&key!=="cached_input"
  const count=estimated?row.estimated_totals[key]:row[key]
  if(count==null)return "—"
  const partial=row.coverage+row.estimated_calls<row.requests
  return (estimated?"≈":"")+count.toLocaleString(lang())+(partial?t("（部分）"," (partial)"):"")
}
function cells(r){
  const values=[duration(r.elapsed_s),duration(r.model_s),duration(r.simulation_s),tokens(r),
    tokens(r,"input"),tokens(r,"output"),tokens(r,"cached_input"),r.coverage+" / "+r.requests,r.estimated_calls,r.retries]
  return values.map(x=>`<td>${esc(x)}</td>`).join("")
}
function line(label,r,style=""){
  return `<tr class="${style}"><td>${esc(label)}</td>${cells(r)}</tr>`
}
function stage(row){
  if(row.round>0)return (row.batch?row.batch+" · ":"")+t("第 "+row.round+" 轮","Round "+row.round)
  if(row.batch)return row.batch
  if(row.reused)return t("基准（复用）","Baseline (reused)")
  if(row.stage==="executor")return t("实验执行","Execution")
  if(stageNames[row.stage])return t(...stageNames[row.stage])
  return row.round===-2?t("记忆反思","Reflection"):row.round===-1?t("下一轮提案","Next proposal"):t("基准","Baseline")
}
function headers(){
  return t(["阶段","有效耗时","模型","累计仿真","Token 总量","输入","输出","缓存","实报 / 调用","估算","重试"],
    ["Stage","Active","Model","Simulation","Tokens","Input","Output","Cached","Reported / Calls","Estimated","Retries"])
}
function card(r){
  const label=r.study
  return `<details class="usage-card"><summary>
    <span>${esc(label)}</span>
    ${badge(r.status)}<span>${duration(r.elapsed_s)}</span><span>${tokens(r)} Token${t("","s")}</span></summary>
    <div class="scroll-table"><table><thead><tr>${headers().map(k=>`<th>${k}</th>`).join("")}</tr></thead><tbody>
    ${line(t("合计","Total"),r,"usage-total")}
    ${r.rounds.map(row=>line(stage(row),row,row.round>0||row.stage==="baseline"?"usage-child":"")).join("")}
    </tbody></table></div></details>`
}
function title(n){
  if(n.replay)return t("重跑","Rerun")+" "+n.source_batch+(n.source_round?" R"+n.source_round:"")+" · "+n.number
  if(n.level==="research")return n.label
  if(n.level==="batch")return n.label+" · "+toolName(n.spec.tool)
  if(n.level==="run")return "Run "+n.label
  if(n.level==="round")return t("第 "+n.number+" 轮","Round "+n.number)
  return (n.level==="plan"?t("研究计划","Plan"):t("实验设计","Design"))+" "+String(n.number).padStart(2,"0")
}
function button(n,cls="",label=title(n)){
  return `<button class="${cls}" data-node="${esc(n.key)}" aria-pressed="${selected===n.key}">${esc(label)}</button>`
}
function branch(n){
  const active=selected===n.key, expanded=selected.startsWith(n.key+"/")||active
  const text=n.level==="run"&&n.score!=null?num(n.score):n.children.length||""
  return `<div class="tree-level">
    <button class="memory-row ${active?"selected":""}" data-node="${esc(n.key)}" aria-pressed="${active}">
    <span>${esc(title(n))}</span><small>${text} ${n.children.length?(expanded?"⌄":"›"):""}</small></button>
    ${expanded&&n.children.length?`<div class="branches">${n.children.map(branch).join("")}</div>`:""}</div>`
}
function counters(n){
  const u=n.usage
  const tiles=[[t("有效耗时","Active time"),duration(u?.elapsed_s)],["Tokens",u?tokens(u):"—"],
    [t("模型耗时","Model time"),duration(u?.model_s)],[t("累计仿真","Simulation"),duration(u?.simulation_s)]]
  const breakdown=[[t("制定计划","Planning"),n.level==="plan"?n.planning:null],
    [t("其中 · 基准","Of which · Baseline"),n.baseline],
    [t("生成设计","Design generation"),n.level==="design"?n.planning:null],
    [t("实验执行","Execution"),n.execution],[t("其中 · 记忆反思","Of which · Reflection"),n.reflection]]
  return `<div class="resource-tiles">${tiles.map(([k,v])=>`<div><span>${k}</span><strong>${v}</strong></div>`).join("")}</div>
    <div class="scroll-table cost-grid"><table><thead><tr>${headers().map(k=>`<th>${k}</th>`).join("")}</tr></thead><tbody>
    ${u?line(t("合计","Total"),u,"usage-total"):""}
    ${breakdown.map(([label,r])=>r?line(r.reused?stage(r):label,r,"usage-child"):"").join("")}
    ${n.children.map(c=>`<tr><td>${button(c,"link")}</td>${c.usage?cells(c.usage):'<td colspan="10">—</td>'}</tr>`).join("")}
    </tbody></table></div>
    <p class="muted">${t("≈ 为估算，— 为无记录。有效耗时扣除暂停，并行仿真分别累计。","≈ estimated · — unavailable. Active time excludes pauses. Parallel simulations are summed.")}</p>`
}
function block(title,value){
  return value?`<section class="insight"><h4>${title}</h4><p>${esc(value)}</p></section>`:""
}
function memory(n,path,agenda){
  const note=n.note
  const assessments={supported:t("支持","Supported"),mixed:t("部分支持","Mixed"),contradicted:t("不支持","Contradicted"),inconclusive:t("尚无定论","Inconclusive")}
  const design=path.find(x=>x.level==="design")
  const revisions=path[0].children.flatMap(p=>p.children)
  const origin=revisions.find(d=>d.campaign===n.revision)||design
  const batch=path.find(x=>x.level==="batch")
  const candidates=batch?batch.children.flatMap(r=>r.children):origin?.children||[]
  const refs=note?.sources?.map(id=>candidates.find(c=>c.label===id)).filter(Boolean)||[]
  const tasks=n.level==="round"?n.children:[]
  const sourceLinks=(n.sources||[]).map(id=>revisions.find(d=>d.campaign===id)||path[0].children.find(p=>p.campaign===id)).filter(Boolean)
  return `${block(t("研究目标","Objective"),n.goal)}
    ${n.control_ref?block(t("共享原状（未新增求解）","Shared control (no new solve)"),n.control_ref.run_id):""}
    ${n.unavailable?block(t("记录不可用","Unavailable"),t("实验记录未通过核验。","Evidence could not be verified.")):""}
    ${n.replay?block(t("重跑","Rerun"),t("仅供复核，不增加独立证据。","For verification only. Excluded from independent evidence.")):""}
    ${n.mode==="fallback"?`<p class="muted">${t("模型反思未完成，以下为本地统计。","Reflection unavailable. Showing local statistics.")}</p>`:""}
    ${n.mode==="local"?`<p class="muted">${t("本地统计","Local statistics")}</p>`:""}
    ${n.mode==="model"&&note?.assessment?`<strong class="assessment">${t("模型判断","Model assessment")} · ${assessments[note.assessment]}</strong>`:""}
    ${block(t("实验结论","Findings"),note?.conclusion)}${block(t("经验与限制","Lessons and limits"),note?.lesson)}
    ${block(t("待验证","Open questions"),note?.pending)}
    ${refs.length?`<div class="source-links">${t("依据","Evidence")} ${origin&&origin!==n&& !batch?button(origin,"link"):""}${refs.map(c=>button(c,"link")).join("")}</div>`:""}
    ${sourceLinks.length?`<div class="source-links">${t("继承自","Inherited from")} ${sourceLinks.map(c=>button(c,"link",title(c)+" · "+when(c.created))).join("")}</div>`:""}
    ${n.agenda?`<details open><summary>${t("研究假设","Hypotheses")}</summary>${agenda({agenda:n.agenda,request:{goal:n.goal}})}</details>`:""}
    ${n.spec?block(t("批次目的","Batch objective"),n.spec.purpose)+block(t("预期","Expected"),n.spec.expected):""}
    ${block(t("本轮假设","Round hypothesis"),n.intent?.hypothesis)}
    ${n.interaction!=null?block(t("评分交互量","Score interaction"),num(n.interaction,4)):""}
    ${n.contrasts?.length?`<details><summary>${t("交互证据","Interaction evidence")}</summary>${n.contrasts.map(c=>`<p>${esc(c.run)} · ${c.missing.length?t("缺少对照","Missing controls"):num(c.interaction,4)+" · "+esc(c.controls.join(", "))}</p>`).join("")}</details>`:""}
    ${n.level==="run"?block(t("措施","Measures"),levels(n))+block("SET",num(n.score))+block(t("错误","Error"),n.error)+
      (n.metrics&&Object.keys(n.metrics).length?metricsTable(n.metrics):"")+block(t("原始记录","Artifact"),n.artifact):""}
    ${n.children.length?`<div class="tree-list">${n.children.map(c=>`<button data-node="${esc(c.key)}"><strong>${esc(title(c))}</strong>
      <span>${esc(tasks.length?levels(c):c.note?.conclusion||c.spec?.purpose||c.goal||when(c.created))}</span>
      ${c.score!=null?num(c.score):badge(c.status)}</button>`).join("")}</div>`:""}
    ${n.level==="plan"||n.level==="design"?`<button class="link" data-continue="${esc(n.campaign)}">${t("继续此研究","Continue research")} →</button>`:""}`
}
function levels(n){
  return optionsLabel({baseline:{measures:[]},options:n.levels},n.levels.map((_,i)=>i))
}
export function explorer(route,family,agenda){
  const root=data?.roots.find(r=>!family||r.key===family)
  const costs=route==="usage"
  if(!data||family&&!root)return `<p class="loading-label">${t("加载研究…","Loading research…")}</p>`
  const path=[]
  let n=root
  while(n){
    path.push(n)
    n=n.children.find(c=>selected===c.key||selected.startsWith(c.key+"/"))
  }
  n=path.at(-1)
  selected=n?.key||""
  const legacy=costs&&data.studies.length?`<details class="historic"><summary>${t("基准与历史批次","Baselines & historical batches")} · ${data.studies.length}</summary>
    ${data.studies.map(card).join("")}</details>`:""
  return (n?`<div class="memory-layout"><nav class="research-tree" aria-label="${t("研究层级","Research hierarchy")}">${branch(root)}</nav>
    <div class="node-content">
    <div class="crumbs">${path.slice(0,-1).map(c=>button(c,"link")+" › ").join("")}</div>
    <div class="node-title"><h3>${esc(title(n))}</h3>${badge(n.status)}<span class="muted">${["research","plan","design"].includes(n.level)?when(n.created):""} ${n.minutes?" · "+n.minutes+" min":""}</span></div>
    ${costs?counters(n):memory(n,path,agenda)}
    </div></div>`:`<p class="muted">${t("暂无研究记录","No research yet")}</p>`)+legacy+
    (costs&&data.errors.length?`<p class="error">${esc(data.errors.join(", "))}</p>`:"")
}
