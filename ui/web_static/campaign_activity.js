import createMarkdown from "./markdown-it-15.0.3.mjs"
import {$,t,lang,esc,local,status,stageNames,json} from "./campaign_ui.js"

const md=createMarkdown({html:false,breaks:true}).disable("image")
const titles={
  reflection_failed:["反思未完成","Reflection unavailable"],memory_saved:["保存研究记忆","Save research memory"],
  batch_end:["批次结束","Batch finished"],replay:["重跑实验","Rerun experiment"],
  model_start:["请求模型","Request model"],model_end:["模型请求结束","Model request finished"],
  normalize_factors:["核对措施名称与重复项","Resolved measure names and duplicates"],
  verify_baseline:["核验基准","Verify baseline"], baseline_ready:["读取基准指标","Read baseline metrics"],
  recall:["读取研究记忆","Recall research memory"], plan:["生成研究假设","Generate hypotheses"],
  validate_agenda:["核验计划与预算","Check plan and budget"], design:["设计实验方案","Design experiments"],
  save_research_agenda:["保存研究计划","Save research plan"], design_experiments:["锁定实验契约","Lock experiment design"],
  batch_start:["派发批次","Dispatch batch"], simulate:["运行 EnergyPlus","Run EnergyPlus"],round_complete:["轮次结算","Round settled"],
  reuse_control:["复核共享原状","Verify shared control"],
  reasoning:["模型推理","Model reasoning"],summary:["推理摘要","Reasoning summary"],answer_delta:["模型输出","Model output"],
  model_retry:["模型重试","Retrying model"],status:["模型状态","Model status"],
  load_model:["读取建筑模型","Read building model"],zones:["获取热区","Load evaluation zones"],
  run_experiment_simulation:["运行 EnergyPlus","Run EnergyPlus"],compute_experiment_metrics:["计算 SET 指标","Calculate SET metrics"],
  prepare:["准备基准","Prepare baseline"],"断电基准仿真":["断电基准仿真","Baseline simulation"],
  "基准已就绪":["基准已就绪","Baseline ready"],"正在准备基准":["正在准备基准","Preparing baseline"]
}
const kinds={plan:["计划","Plan"],tool:["工具调用","Tool call"],observe:["观察","Observe"]}
const live=$("activities")
const streamed=new Set(["reasoning","summary","answer_delta"])
let events=[],stream,sourceKey="",atEnd=true,frame
export function connect(study,id){
  const next=study?study+"/"+(id||""):""
  if(next===sourceKey)return false
  sourceKey=next
  stream?.close()
  events=[]
  atEnd=true
  renderActivity()
  if(!study)return true
  const url="/api/batches/"+encodeURIComponent(study)+"/activity"+(id?"?campaign="+encodeURIComponent(id):"")
  stream=new EventSource(url)
  stream.addEventListener("activity",e=>{
    if(sourceKey!==next)return
    const event=JSON.parse(e.data)
    if(!id&&!["baseline","baseline_ready"].includes(event.stage))return
    append(event)
  })
  return true
}
export function append(event){
  const last=events.at(-1)
  if(streamed.has(event.kind)&&last?.kind===event.kind&&last.stage===event.stage)last.text+=event.text
  else events.push(event)
  if(!frame)frame=setTimeout(()=>{frame=null;renderActivity()},100)
}
export function note(title,detail={}){
  append({title,stage:"planner",time:new Date().toISOString(),...detail})
}
function label(e){
  if(titles[e.title])return t(...titles[e.title])
  if(lang()==="en"&&/[\u4e00-\u9fff]/.test(e.title))return status(e.job_phase||e.status)||"Baseline"
  return local(status(e.title))
}
function entry(e,i){
  const time=new Date(e.time).toLocaleTimeString(lang(),{hour12:false})
  const prefix=e.action==="result"?"observe":e.kind
  const name=[e.run,kinds[prefix]?t(...kinds[prefix]):"",label(e)].filter(Boolean).join(" · ")
  const text=e.stage?.startsWith("baseline")&&lang()==="en"&&/[\u4e00-\u9fff]/.test(e.text)?"":e.text
  const meta=[status(e.status==="running"&&e.job_phase?e.job_phase:e.status),time].filter(Boolean).join(" · ")
  const body=(text?`<div class="markdown">${md.render(local(text))}</div>`:"")+(e.payload?json(e.payload):"")
  if(!body)return `<div class="flat-event"><span>${esc(name)}</span><small>${esc(meta)}</small></div>`
  return `<details data-event="${i}" class="activity-disclosure activity-step" ${streamed.has(e.kind)?"open":""}>
    <summary><span>${esc(name)}</span><span class="activity-meta">${esc(meta)}</span></summary>
    <div class="activity-body">${body}</div></details>`
}
// Pair each call with its return, and parallel solver starts with their own receipts.
function steps(rows){
  const groups=[],runs=new Map()
  for(const i of rows){
    const e=events[i],last=groups.at(-1)
    if(e.run&&runs.has(e.run))runs.get(e.run).push(i)
    else if(last&&((e.kind==="simulation"&&events[last[0]].kind===e.kind)||
      (e.action==="result"&&events[last[0]].action==="call"&&events[last[0]].title===e.title)))last.push(i)
    else{
      const step=[i]
      groups.push(step)
      if(e.run)runs.set(e.run,step)
    }
  }
  return groups.map(ids=>{
    const first=events[ids[0]],last=events[ids.at(-1)]
    const content=ids.map(i=>entry(events[i],i)).join("")
    if(ids.length===1)return content
    const title=[first.run,label(first)].filter(Boolean).join(" · ")
    const state=last.run?label(last):status(last.status==="running"?last.job_phase||last.status:last.status)
    const time=new Date(last.time).toLocaleTimeString(lang(),{hour12:false})
    return `<details data-event="group-${ids[0]}" class="activity-disclosure activity-step">
      <summary><span>${esc(title)}</span><span class="activity-meta">${esc(state)} · ${esc(time)}</span></summary>
      <div class="activity-body">${content}</div></details>`
  })
}
export function renderActivity(){
  const keep=new Map([...live.querySelectorAll("details")].map(d=>[d.dataset.event,d.open]))
  const scroll=live.scrollTop
  const groups=new Map()
  events.forEach((e,i)=>{
    const stage=e.stage?.startsWith("baseline")?"baseline":e.stage
    const round=stage==="baseline"?null:e.round
    const key=[stage,e.batch,round,stage==="executor"&&!e.batch?e.title:null].filter(Boolean).join("-")
    const stageTitle=stage==="executor"?t("实验执行","Execution"):stageNames[stage]?t(...stageNames[stage]):t("基准准备","Baseline preparation")
    const title=[stageTitle,e.batch,round?t("第 "+round+" 轮","Round "+round):null].filter(Boolean).join(" · ")
    if(!groups.has(key))groups.set(key,{title,rows:[]})
    groups.get(key).rows.push(i)
  })
  for(const group of groups.values())group.rows=steps(group.rows)
  live.innerHTML=[...groups].map(([key,g],i)=>`<details class="activity-disclosure activity-round" data-event="${esc(key)}" ${i===groups.size-1?"open":""}>
    <summary><span>${esc(g.title)}</span><span class="activity-meta">${g.rows.length} ${t("步",g.rows.length===1?"step":"steps")}</span></summary>
    <div class="activity-body">${g.rows.join("")}</div></details>`).join("")||
    `<div class="quiet">${t("等待研究活动","Waiting for activity")}</div>`
  for(const d of live.querySelectorAll("details"))if(keep.has(d.dataset.event))d.open=keep.get(d.dataset.event)
  live.scrollTop=atEnd?live.scrollHeight:scroll
}
live.onscroll=()=>{atEnd=live.scrollHeight-live.scrollTop-live.clientHeight<48}
$("jump-activity").onclick=()=>{
  const last=live.querySelector(".activity-round:last-child")
  if(last)last.open=true
  atEnd=true
  live.scrollTop=live.scrollHeight
}
