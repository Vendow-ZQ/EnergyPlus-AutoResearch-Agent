import {$,esc,t,api,metrics,metricName,num,option,toolName,optionsLabel,badge,json,enhance} from "./campaign_ui.js"
import {outageChart} from "./outage_chart.js"

const controlText=()=>t("原状对照","Control")
let selection="",zone="",index="SET",owner,chartKey="",curve,latest
function unit(key){return key==="resilience_score"?t("分","pts"):metrics[key][2]}
function value(task,key){
  if(key==="resilience_score")return zone?task.metrics[zone]?.score:task.set_score
  const rows=zone?[task.metrics[zone]]:Object.values(task.metrics)
  const values=rows.map(r=>(r?.SET||r)?.[key])
  if(!values.length||!values.every(Number.isFinite))return null
  return values.reduce((sum,n)=>sum+n,0)/values.length
}
function format(n,key){
  if(Number.isFinite(n))return num(n)+" "+unit(key)
  if(!zone)return "—"
  if(key==="time_to_first_exceedance_h")return t("未超限","No exceedance")
  if(key==="recovery_time_h")return t("未恢复","Not recovered")
  return "—"
}
function change(a,b,key){
  if(!Number.isFinite(a)||!Number.isFinite(b))return ""
  const delta=a-b, better=delta*metrics[key][3]>0
  const label=!delta?t("持平","Unchanged"):better?t("改善","Improved"):t("变差","Worsened")
  const pct=b===0?"":(delta>0?"+":"")+num(100*delta/Math.abs(b))+"% · "
  return `<span class="metric-change ${!delta?"":better?"improved":"worsened"}">${pct}${label}</span>`
}
function card(task,control,key){
  const n=value(task,key),base=control?value(control,key):null
  return `<div class="result-card ${key==="resilience_score"?"score-card":""}"><h4>${metricName(key)}</h4>
    <div class="metric-value">${Number.isFinite(n)?num(n)+'<span class="metric-unit"> '+unit(key)+'</span>':`<span class="metric-text">${format(n,key)}</span>`}</div>
    <div class="baseline-value">${controlText()} ${control?format(base,key):"—"}</div>
    ${control&&task!==control?change(n,base,key):""}</div>`
}
export function metricsTable(rows){
  const keys=Object.keys(metrics)
  return `<div class="scroll-table"><table><thead><tr><th>${t("热区","Zone")}</th>${keys.map(k=>`<th>${metricName(k)}</th>`).join("")}</tr></thead>
    <tbody>${Object.entries(rows).map(([name,row])=>`<tr><td>${esc(name)}</td>${keys.map(k=>{
      const n=k==="resilience_score"?row.score:(row.SET||row)[k]
      return `<td>${num(n)} ${Number.isFinite(n)?unit(k):""}</td>`
    }).join("")}</tr>`).join("")}</tbody></table></div>`
}
function round(r,item,mem){
  return `<div class="round"><h4>${t("第 "+r.number+" 轮","Round "+r.number)} · ${esc(r.method==="replay"?t("重跑","Replay"):toolName(r.method))} ${badge(r.settled?"settled":r.status||"running")}</h4>
    ${!mem&&r.tasks.length&&["completed","failed","interrupted","cancelled"].includes(item.status)?
      `<button type="button" class="link" data-act="replay" data-round="${r.number}">${t("重跑第 "+r.number+" 轮","Rerun round "+r.number)}</button>`:""}
    ${r.rejection?`<p class="error">${esc(r.rejection)}</p>`:""}
    ${r.tasks.map((task,i)=>`<details><summary>${esc(task.design||"D"+(i+1))} · ${esc(optionsLabel(item,task.options))} ${badge(task.status)}
      ${task.set_score!=null?num(task.set_score)+"&nbsp;"+unit("resilience_score"):""}${task.control_ref?t(" · 复用基准"," · Shared baseline"):""}</summary>
      <p>Run ${esc(task.id)} ${task.control_ref?esc(task.control_ref.run_id):task.elapsed?num(task.elapsed,1)+" s":""}</p>
      ${task.error?`<p class="error">${esc(task.error)}</p>`:""}
      ${task.metrics?metricsTable(task.metrics):""}
      ${task.audit?`<p>${task.audit.interval_minutes} min · ${task.audit.outage_intervals} ${t("断电时步","outage intervals")} · ${task.audit.audited_cooling_proxy_zones} ${t("核验热区","audited zones")}</p>`:""}
      ${mem?json(task):esc(task.artifact)}</details>`).join("")}
    ${mem&&r.interaction!=null?`<p>${t("评分交互量","Score interaction")} ${num(r.interaction,4)}</p>`:""}</div>`
}
export const sessionRounds = data=>data.rounds.map(r=>round(r,null,true)).join("")
export function batchResults(item,b,mem=false){
  const tasks=b.rounds.flatMap(r=>r.tasks)
  return `<section class="report-section"><h3>${esc(b.id)} · H${b.spec.hypothesis} · ${esc(toolName(b.spec.tool))} ${badge(b.status)}</h3>
    <p>${esc(b.spec.purpose)}</p><p>${t("预期","Expected")} · ${esc(b.spec.expected)}</p>
    <p class="muted">${tasks.filter(x=>x.status==="verified").length} / ${b.budget} ${t("项已核验","verified")} · ${tasks.filter(x=>x.status==="failed").length} ${t("失败","failed")}</p>
    ${b.rounds.length?b.rounds.map(r=>round(r,item,mem)).join(""):b.preview.map((ids,i)=>`<p>D${i+1} · ${esc(optionsLabel(item,ids))}</p>`).join("")}
    ${b.contrasts?.length?`<details open><summary>${t("交互证据","Interaction evidence")} · AB − A − B + ${controlText()}</summary>
      ${b.contrasts.map(x=>`<p>${esc(x.run)} · ${x.missing.length?t("缺少对照","Missing controls")+" · "+esc(x.missing.map(ids=>optionsLabel(item,ids)).join(", ")):num(x.interaction,4)+" · "+esc(x.controls.join(", "))}</p>`).join("")}</details>`:""}
    ${mem?`<details><summary>${t("批次契约","Batch contract")}</summary>${json({session:b.session,seed:b.seed,spec:b.spec,preview:b.preview})}</details>`:""}</section>`
}
function available(item){
  return item.batches.flatMap(b=>b.rounds.flatMap(r=>r.tasks.filter(task=>task.status==="verified"&&task.metrics).map(task=>({
    task,b,key:b.id+"/"+task.id,label:[b.id,"R"+r.number,task.design,optionsLabel(item,task.options)].join(" · ")
  }))))
}
function overview(){
  const item=latest, rows=available(item)
  const row=rows.find(r=>r.key===selection)||rows.at(-1)
  if(!row)return ""
  const {task,b}=row
  const control=rows.find(r=>r.b.id===b.id&&!r.task.options.length)?.task
  const zones=Object.keys(task.metrics)
  if(!zones.includes(zone))zone=""
  return `<section class="report-section">
    <div class="split"><label>${t("已核验方案","Verified run")}<select id="run-picker">${rows.map(r=>option(r.key,r.label,r===row)).join("")}</select></label>
    <label>${t("评价热区","Evaluation zones")}<select id="zone-picker">${option("",t("等权汇总","Equal-weight zones")+" ("+zones.length+")",!zone)}${zones.map(z=>option(z,z,z===zone)).join("")}</select></label></div>
    <p class="run-label">${esc(optionsLabel(item,task.options))}</p>
    <div id="result-metrics"><div class="result-grid">${(item.request.report_metrics||Object.keys(metrics)).map(k=>card(task,control,k)).join("")}</div></div>
    ${control?`<div class="outage-curve"><div class="row"><h4>${t("断电温度曲线","Outage temperature")}</h4><select id="curve-index" aria-label="${t("温度指标","Temperature index")}">${option("SET","SET",index==="SET")}${option("air","T",index==="air")}</select></div>
    <div class="curve-legend"><span class="curve-key baseline">${controlText()}</span>${task===control?"":`<span class="curve-key">${esc(task.id)}</span>`}${index==="SET"?`<span class="curve-key threshold">30 °C</span>`:""}</div>
    <p id="curve-status" class="muted">${t("正在读取曲线…","Loading curve…")}</p>
    <canvas hidden id="curve-canvas" tabindex="0" aria-describedby="curve-readout"></canvas><p class="curve-readout" id="curve-readout"></p></div>`:
    `<p class="muted">${t("本批尚无已核验的原状对照","No verified control in this batch yet")}</p>`}
  </section>`
}
export function execution(item,active,batch){
  if(owner!==item.id||latest?.batches[0]?.id!==batch.id){owner=item.id;selection=zone="";index="SET"}
  latest={...item,batches:[batch]}
  const paused=item.status==="paused"
  return `<div class="row"><h3>${esc(item.request.goal)}</h3>
    ${item.status==="designed"?`<button class="primary" data-act="execute">${t("开始实验执行","Start execution")}</button>`:active?
    `<div class="actions"><button class="primary" data-act="${paused?"resume":"pause"}" ${item.status==="stopping"?"disabled":""}>${paused?t("继续执行","Resume"):t("暂停执行","Pause")}</button>
    <button class="danger" data-act="stop" ${item.status==="stopping"?"disabled":""}>${t("停止执行","Stop")}</button></div>`:
    `<button data-act="replay">${t("重跑批次","Rerun batch")} · ${batch.id}</button>`}</div>
    <div class="batch-queue">${item.batches.map(b=>`<button data-act="batch" data-batch="${b.id}" aria-pressed="${b===batch}">${b.id} ${badge(b.status)}</button>`).join("")}</div>
    <p class="muted">${available(latest).length} / ${batch.budget} ${t("项已核验","verified")} · ${item.limits.minutes} min · ${item.limits.parallel} ${t("批并行",item.limits.parallel===1?"batch":"parallel batches")} · ${item.limits.workers} ${t("个工作进程",item.limits.workers===1?"worker":"workers")}</p>
    ${item.error?`<p class="error">${esc(item.error)}</p>`:""}
    <div id="overview">${overview()}</div>${batchResults(latest,batch)}`
}
export async function showCurve(){
  const box=$("overview")
  if(!box)return
  box.onchange=e=>{
    if(e.target.id==="zone-picker")zone=e.target.value
    if(e.target.id==="run-picker")selection=e.target.value
    if(e.target.id==="curve-index")index=e.target.value
    box.innerHTML=overview()
    enhance(box)
    showCurve()
  }
  const canvas=$("curve-canvas")
  if(!canvas)return
  const [batch,run]=$("run-picker").value.split("/")
  const query=new URLSearchParams({batch,run,index,zone,campaign:owner})
  const url="/api/batches/"+latest.study+"/outage-curve?"+query
  if(chartKey!==url){
    chartKey=url
    curve=api(url)
  }
  try{
    const data=await curve
    if(!canvas.isConnected)return
    $("curve-status").hidden=true
    canvas.hidden=false
    outageChart(canvas,$("curve-readout"))(data,{
      pre:t("断电前","Before outage"),outage:t("断电","Outage"),post:t("复电后","After outage"),
      axis:t("距断电开始 (h)","Hours from outage start"),resolution:data.interval_minutes+" min",
      reading:(h,a,b)=>num(h)+" h · "+controlText()+" "+num(a)+" °C"+(b==null?"":" · "+run+" "+num(b)+" °C")
    })
  }catch{
    if(canvas.isConnected){chartKey="";$("curve-status").textContent=t("曲线暂不可用","Curve unavailable")}
  }
}
