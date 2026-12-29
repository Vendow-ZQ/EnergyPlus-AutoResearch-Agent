import {$,t,lang,toggleLanguage,esc,local,api,option,enhance,when,json,badge,status,stageNames,methods,toolName,metrics,metricName,factorName,optionsLabel} from "./campaign_ui.js"
import {connect,renderActivity,note} from "./campaign_activity.js"
import {execution,showCurve,sessionRounds} from "./campaign_results.js"
import {explorer,loadUsage,selectNode} from "./campaign_usage.js"

const pages=["planner","orchestrator","executor","memory","usage"]
const icons=["M5 4h14v17H5z M9 2v4h6V2 M9 11h6 M9 15h4","M9 3h6 M10 3v7l-6 9q-1 2 2 2h12q3 0 2-2l-6-9V3 M7 15h10","M3 20h18 M6 15v-4 M12 15V4 M18 15V8","M4 5q4-2 8 0 4-2 8 0v15q-4-2-8 0-4-2-8 0z M12 5v15","M12 3a9 9 0 1 0 .01 0 M12 7v6l4 2"]
const defaultGoal=()=>t("提高断电期间的热韧性，识别关键改造措施及其协同作用。","Improve thermal resilience during outages and identify effective retrofits and interactions.")
let route,options,inventory=[],env,study,current,records=[],sessions=[],old,draft,config,targets
let pending=false,loading=false,batchId="",poll,version=0,targetVersion=0,error=""
let pollFailures=0,pollError=""
let reading="",objective="",returnTo="planner"
const active=()=>["running","queued","stopping","paused","planning","designing"].includes(current?.status)
const defaultName=()=>t("住宅热韧性改造措施","Residential thermal resilience retrofits ")+new Date().toLocaleDateString("sv-SE").replaceAll("-","")
const selectedBatch=()=>current?.batches?.find(b=>b.id===batchId)||current?.batches?.[0]
const busy=()=>pending||loading
const endpoint=id=>"/api/batches/"+encodeURIComponent(id)+"/campaigns"
const getRoute=()=>pages.includes(location.hash.slice(1))?location.hash.slice(1):"planner"
const model=()=>options.models.find(m=>m.id===draft.model)
const modelFor=e=>options.models.find(m=>m.revision===e?.model&&m.weather_id===e.weather)
const sameZones=(a,b)=>a?.length===b.length&&a.every(z=>b.includes(z))
const matches=e=>e&&e.model===model()?.revision&&e.weather===draft.weather&&e.date===draft.date&&
  +e.hour===+draft.hour&&e.duration===draft.duration&&sameZones(e.zone_ids||Object.keys(e.zones),draft.zones)
const matched=()=>matches(env)?env:inventory.find(matches)
function notice(message=""){
  error=message
  if(!message){pollFailures=0;pollError=""}
  renderNotice()
}
function renderNotice(){
  const message=error||pollError
  $("notice").hidden=!message
  $("notice").textContent=local(message)
}
function go(id){
  if(location.hash==="#"+id)paint()
  else location.hash=id
}
function header(){
  if(pages.slice(0,3).includes(route))returnTo=route
  route=getRoute()
  const title=t(...stageNames[route])
  document.title=title+" · AutoResearch"
  $("tabs").setAttribute("aria-label",t("研究工作区","Research workspace"))
  $("tabs").innerHTML=pages.slice(0,3).map(k=>`<a href="#${k}" ${k===route?'aria-current="page"':""}>${k==="executor"?t("实验执行","Execution"):k==="orchestrator"?t("实验设计","Experiment Design"):t(...stageNames[k])}</a>`).join("")
  $("language-toggle").setAttribute("aria-pressed",lang()==="en")
  $("language-toggle").setAttribute("aria-label",t("Switch to English","切换至中文"))
  for(const page of ["memory","usage"]){
    const link=$(page+"-link")
    link.textContent=t(...stageNames[page])
    if(route===page)link.setAttribute("aria-current","page")
    else link.removeAttribute("aria-current")
  }
  $("stage-title").textContent=title
  $("stage-icon").innerHTML=`<path d="${icons[pages.indexOf(route)]}"/>`
  $("live-title").textContent=t("实验实况","Live Activity")
  $("jump-activity").textContent=t("跳到最新","Jump to latest")+" ↓"
  $("workspace").classList.toggle("memory-view",route==="memory"||route==="usage")
  renderNotice()
}
function labelFor(r,grouped=false){
  const family=records.filter(x=>x.family===r.family).reverse()
  const number=family.findIndex(x=>x.id===r.id)+1
  let name=r.name
  if(records.some(x=>x.name===r.name&&x.family!==r.family))name+=" · "+new Date(family[0].created).toLocaleTimeString(lang(),{hour12:false})
  if(!grouped&&family.length>1)name+=" · v"+number
  if(!grouped&&r.kind==="replay")name+=" · "+t("重跑","Rerun")+" "+r.source_batch+(r.source_round?" R"+r.source_round:"")
  return name
}
function toolbar(){
  const disabled=busy()?"disabled":""
  const section=$("toolbar")
  section.className="tools-"+route
  const back=`<a class="button-link" href="#${returnTo}">← ${t("返回","Back")}</a>`
  const planning=route==="planner",designing=route==="orchestrator",executing=route==="executor"
  const groups=new Map()
  for(const r of records){
    if(executing&&!r.has_design||designing&&(!r.has_plan||r.kind==="replay"))continue
    const key=executing?r.id:designing?r.plan_id||r.id:r.family
    if(!groups.has(key)||r.id===current?.id)groups.set(key,r)
  }
  const list=[...groups.values()]
  const label=executing?t("实验设计","Experiment design"):designing?t("研究计划","Research plan"):t("研究","Research")
  const selected=list.find(r=>r.id===current?.id) || (utility()?list[0]:undefined)
  const prompt=planning?t("新研究","New research"):t("选择","Select ")+label
  section.innerHTML=`<label>${label}<select id="campaign" ${disabled||(!list.length?"disabled":"")}>
    ${!selected?option("",prompt,true):""}
    ${list.map(r=>option(r.id,labelFor(r,planning||route==="memory")+" · "+status(r.status),r===selected)).join("")}</select></label>
    ${planning?`<button id="new" class="primary" ${disabled}>${t("＋ 新研究","+ New research")}</button>`:""}
    ${executing?`<label>${t("实验批次","Batch")}<select id="batch" ${disabled||(!selected?"disabled":"")}>
      ${current?.batches?.map(b=>option(b.id,b.id+" · "+status(b.status)+" · "+b.spec.purpose,b===selectedBatch())).join("")||option("",t("选择批次","Select batch"))}</select></label>`:""}
    ${utility()?`<div class="actions"><button data-act="refresh">${t("刷新","Refresh")}</button>${back}</div>`:""}`
  enhance(section)
}
function controls(phase){
  const plan=phase==="planner",done=!!(plan?current?.agenda:current?.kind!=="replay"&&current?.batches)
  const running=active()&&current.phase===(plan?"planning":"designing")
  const paused=running&&current.status==="paused"
  const label=plan?t("研究计划","research plan"):t("实验设计","experiment design")
  const verb=paused?t("继续","Resume "):running?t("暂停","Pause "):done?t("重做","Redo "):t("开始","Start ")
  const act=running?(paused?"resume":"pause"):(plan?"plan":"design")
  const viewing=reading===phase
  const action=running?`type="button" data-act="${act}"`:`type="submit" form="${plan?"plan-form":"limits"}"`
  return `<div class="stage-actions">
    <button class="primary" id="${act}-action" ${action} ${busy()||active()&&!running||(!plan&&(!current?.agenda||current.kind==="replay"))?"disabled":""}>${verb+label}</button>
    <button type="button" data-act="view" aria-expanded="${viewing}" ${done?"":"disabled"}>${(viewing?t("收起","Hide "):t("查看","View "))+label}</button>
  </div>`
}
function availableMeasures(){
  if(matches(env)&&env.measures.length)return env.measures.filter(m=>m.enabled)
  const scenario={scenario:"outage",outage_date:draft.date,start_hour:Number(draft.hour),outage_hours:draft.duration}
  return (targets?.capabilities||[]).filter(m=>m.enabled&&targets.options.some(o=>o.type===m.type&&o.scope==="whole_building"&&
    Object.entries(o.required||{}).every(([k,v])=>scenario[k]===v)))
}
const check=(name,value,label,checked)=>`<label><input type="checkbox" name="${name}" value="${esc(value)}" ${checked?"checked":""}><span>${esc(label)}</span></label>`
const field=(id,label,content)=>`<label>${label}<select id="${id}" required>${content}</select></label>`
const selectAll=(act,label)=>`<button type="button" class="link" data-act="${act}">${label}</button>`
function dormRooms(){
  const zones=targets?.zones||[],names=new Set(zones)
  return zones.filter(z=>{
    if(model()?.model_id==="taoyuan_11a_b_l0")return /^TZ_F\d+_B\d+$/.test(z)
    const m=z.match(/^(TZ_F\d+)_R(\d+)$/)
    return model()?.model_id==="liyuan_2_tower"&&m&&names.has(m[1]+"_Bath"+m[2])
  })
}
function planForm(){
  const zones=targets?[...targets.zones].sort((a,b)=>Number(draft.zones.includes(b))-Number(draft.zones.includes(a))):[]
  return `<form id="plan-form"><fieldset ${busy()?"disabled":""}>
    <label>${t("研究名称","Research name")}<input id="name" required maxlength="96" value="${esc(draft.name??defaultName())}"></label>
    <label class="goal">${t("研究目标","Research objective")}<textarea id="goal" maxlength="750" rows="3" required>${esc(draft.goal??defaultGoal())}</textarea></label>
    <section><div class="row"><h3>${t("可选措施","Retrofit measures")}</h3><div class="actions">${selectAll("all",t("全选","Select all"))}${selectAll("none",t("清空","Clear"))}</div></div>
    <div id="measures" class="choices"></div></section>
    <div class="split">
    ${field("model",t("建筑模型","Building model"),options.models.map(m=>option(m.id,local(m.title),draft.model===m.id)).join(""))}
    ${field("weather",t("天气文件","Weather file"),option(draft.weather,draft.weather.split("/").at(-1),true))}
    </div>
    <section><div class="row"><h3>${t("评价热区","Evaluation zones")} <span id="selected"></span></h3>
    <div class="actions">${selectAll("zones-all",t("全选","Select all"))}${dormRooms().length?selectAll("zones-dorm",t("全部宿舍","All dorms")):""}${selectAll("zones-none",t("清空","Clear"))}</div></div>
    <input id="filter" type="search" value="${esc(draft.filter)}" placeholder="${t("搜索热区","Search zones")}" aria-label="${t("搜索热区","Search zones")}">
    <div id="zones" class="zone-options">${targets?zones.map(z=>check("zone",z,z,draft.zones.includes(z))).join(""):`<span class="muted">${error?t("无法加载热区","Zones unavailable"):t("正在读取热区…","Loading zones…")}</span>`}</div></section>
    <div class="scenario">
    ${field("duration",t("断电情景","Outage scenario"),[24,48,72,168].map(h=>option(h,t("断电 "+h+" 小时",h+" h outage"),draft.duration===h)).join(""))}
    <label>${t("断电日期","Outage date")}<input type="date" id="date" required value="${esc(draft.date)}"></label>
    ${field("hour",t("开始时间","Start time"),["00","12"].map(h=>option(h,h+":00",draft.hour===h)).join(""))}</div>
    <section><h3>${t("评价指标","Evaluation metrics")} · SET</h3>
    <div class="choices">${Object.keys(metrics).map(k=>check("metric",k,metricName(k),draft.metrics.includes(k))).join("")}</div></section>
    ${field("llm",t("LLM 模型","LLM model"),options.planners.map((m,i)=>option(i,m.model+" · "+m.profile,i===draft.llm)).join("")+option(-1,t("本地固定规则","Local rules"),draft.llm===-1))}
    </fieldset></form>${controls("planner")}`
}
function filterZones(){
  for(const label of $("zones").querySelectorAll("label"))label.hidden=!label.textContent.toLowerCase().includes(draft.filter.toLowerCase())
}
function formState(changed=true){
  if(!$("zones"))return
  $("selected").textContent=draft.zones.length||t("请选择热区","Select zones")
  if(changed){
    const available=availableMeasures()
    if(!draft.custom)draft.grants=available.map(m=>m.type)
    else draft.grants=draft.grants.filter(k=>available.some(m=>m.type===k))
    $("measures").innerHTML=available.map(m=>check("grant",m.type,factorName(m),draft.grants.includes(m.type))).join("")||
      (targets?t("当前工况无可用措施","No measures available"):"")
  }
  const btn=$("plan-action")
  btn.disabled=busy()||!targets||!draft.zones.length||!draft.metrics.length||!draft.grants.length||!$("goal").value.trim()
  btn.disabled ||= !$("name").value.trim()
  $("stage-status").innerHTML=badge("ready")
}
function agenda(item){
  const a=item.agenda
  return `${a.objective===item.request.goal&&item.request.goal===objective?"":`<h3>${esc(a.objective)}</h3>`}<p>${esc(a.priority_reason)}</p>
    ${a.hypotheses.map((h,i)=>`<details ${!i?"open":""}><summary>H${i+1} · ${esc(h.statement)}</summary>
      <p>${esc(h.rationale)}</p><p><strong>${t("预期结果","Expected outcome")}</strong> · ${esc(h.expected)}</p>
      <p><strong>${t("否证条件","Falsifier")}</strong> · ${esc(h.falsifier)}</p></details>`).join("")}
    <p>${esc(a.limitations)}</p><p>${esc(a.next_step)}</p>`
}
function planner(){
  if(!current)return planForm()
  const {request:r,baseline:b}=current
  return `<form id="plan-form"><fieldset ${busy()||active()?"disabled":""}>
    <label class="goal">${t("研究目标","Research objective")}<textarea id="objective" maxlength="750" rows="3" required>${esc(objective)}</textarea></label>
    ${b?`<div><h3>${esc(local(b.title))} · ${b.date} ${b.hour}:00 · ${b.duration} h</h3>
    <p class="muted">${esc(Object.keys(b.zones).join(", "))}</p>
    <p>${(r.report_metrics||Object.keys(metrics)).map(metricName).join(" · ")}</p>
    <p>${esc(b.measures.filter(m=>r.grants.includes(m.type)).map(factorName).join(" · "))}</p></div>`:""}
    <p class="muted">${esc(r.profile==="local"&&r.model==="reference"?t("本地固定规则","Local rules"):r.model)}</p></fieldset></form>
    ${current.phase==="planning"&&current.error?`<p class="error">${esc(local(current.error))}</p>`:""}
    ${reading==="planner"&&current.agenda?`<section class="report-section" id="report">${agenda(current)}
      <a class="button-link" href="#orchestrator">${t("进入实验设计","Experiment design")} →</a></section>`:""}
    ${controls("planner")}`
}
function limit(id,label,min,max){
  return `<label>${label}<input type="number" min="${min}" max="${max}" required data-limit="${id}" value="${esc(config[id])}"></label>`
}
function designer(){
  return `<form id="limits"><fieldset ${busy()||active()?"disabled":""}><div class="split">
    <label>${t("设计方法","Method")}<select data-limit="method">${Object.keys(methods).map(k=>option(k,toolName(k),k===config.method)).join("")}</select></label>
    <label>${t("仿真步长","Timestep")}<select data-limit="minutes">${option(10,t("10 分钟","10 minutes"),true)}</select></label></div>
    <div class="scenario">${limit("batches",t("实验批次","Batches"),1,12)}${limit("rounds",t("每批轮次上限","Rounds per batch"),1,12)}${limit("width",t("每轮方案上限","Runs per round"),2,16)}
    ${limit("parallel",t("并行批次","Parallel batches"),1,8)}${limit("workers",t("并发上限","Workers"),1,8)}${limit("seed",t("采样种子","Seed"),0,2147483647)}</div>
    <span id="estimate"></span></fieldset></form>`
}
function estimate(){
  if(!$("estimate"))return
  const parallel=$("limits").querySelector('[data-limit=parallel]')
  parallel.max=Math.max(1,Math.min(config.batches,config.workers))
  $("estimate").textContent=t("最多 "+config.batches*config.rounds*config.width+" 个方案位（含原状）","Up to "+config.batches*config.rounds*config.width+" rows including controls")
}
function contract(b){
  const {spec:s}=b
  return `<section class="report-section"><h3>${b.id} · H${s.hypothesis} · ${toolName(s.tool)}</h3>
  <p>${esc(s.purpose)}</p><p>${t("预期","Expected")} · ${esc(s.expected)}</p>
  <p class="muted">${b.budget} ${t("个方案位","rows")} · ${current.limits.minutes} min${b.control_ref?t(" · 原状复用已核验基准"," · Uses verified baseline"):""}</p>
  <h4>${t("首轮方案","First round")}</h4>${b.preview.map((ids,i)=>`<p>D${String(i+1).padStart(2,"0")} · ${esc(optionsLabel(current,ids))}</p>`).join("")}
  <details><summary>${t("契约参数","Contract")}</summary>${json({seed:b.seed,limits:current.limits,spec:s,rows:b.preview,options:Object.fromEntries(Object.entries(current.options).filter(([,o])=>s.factors.includes(o.factor)))})}</details></section>`
}
function empty(key){
  const label=key==="planner"?t("制定研究计划","Create research plan"):t("设计实验","Design experiments")
  return `<div class="quiet"><a class="button-link" href="#${key}">${label} →</a></div>`
}
function design(){
  if(!current?.agenda||current.kind==="replay")return empty("planner")+controls("orchestrator")
  return `<h3>${esc(current.request.goal)}</h3>
    <details><summary>${t("研究假设","Research hypotheses")} · ${current.agenda.hypotheses.length}</summary>${agenda(current)}</details>
    ${designer()}
    ${current.phase==="designing"&&current.error?`<p class="error">${esc(local(current.error))}</p>`:""}
    ${reading==="orchestrator"&&current.batches?`<div id="report">${current.batches.map(contract).join("")}</div>
      <a class="button-link" href="#executor">${t("进入实验执行","Go to execution")} →</a>`:""}
    ${controls("orchestrator")}`
}
const utility=()=>route==="usage"||route==="memory"
function familyId(){return current?.family||records[0]?.family}
function insights(){
  const independent=route==="memory"&&sessions.length?`<details><summary>${t("独立实验","Independent sessions")} · ${sessions.length}</summary>
    ${sessions.map(s=>`<button class="memory-row" data-session="${esc(s.id)}">${esc(s.goal||s.id)} · ${when(s.created)}</button>`).join("")}
    ${old?sessionRounds(old):""}</details>`:""
  return explorer(route,familyId(),agenda)+independent
}

function paint(keep=false){
  header()
  if(!draft)return
  toolbar()
  const page=$("page")
  const expanded=keep?[...page.querySelectorAll("details")].map(d=>d.open):[]
  const treeScroll=page.querySelector(".research-tree")?.scrollTop||0
  const zoneScroll=$("zones")?.scrollTop||0
  $("stage-status").innerHTML=current&&!utility()?badge(current.status):""
  page.innerHTML=route==="planner"?planner():route==="orchestrator"?design():
    route==="executor"?(current?.batches?execution(current,active(),selectedBatch()):empty(current?.agenda?"orchestrator":"planner")):insights()
  page.querySelectorAll("details").forEach((d,i)=>{if(i<expanded.length)d.open=expanded[i]})
  enhance(page)
  const tree=page.querySelector(".research-tree")
  const activeRow=tree?.querySelector(".selected")
  if(tree && keep)tree.scrollTop=treeScroll
  else if(activeRow){
    const row=activeRow.getBoundingClientRect(), box=tree.getBoundingClientRect()
    tree.scrollTop=Math.max(0,row.bottom-box.bottom+8)
  }
  if($("zones")){
    filterZones()
    $("zones").scrollTop=zoneScroll
    formState()
  }
  if(busy())page.querySelectorAll("[data-act], [data-pick], [data-session]").forEach(b=>b.disabled=true)
  estimate()
  showCurve()
}
function limits(){
  config={method:"auto",minutes:10,batches:1,rounds:2,width:4,parallel:1,workers:2,seed:42}
}
function defaultDate(weather){
  const w=options.weather.find(w=>w.id===weather)
  if(!w?.start||w.start<="2026-07-26"&&w.end>="2026-08-13")return "2026-08-09"
  return new Date(Date.parse(w.start)+14*86400000).toISOString().slice(0,10)
}
function reset(){
  const selected=modelFor(env)
  const base=selected?env:null
  const m=selected||options.models[0]
  const preferred=options.planners.findIndex(m=>/deepseek/i.test(m.model))
  draft={model:m.id,weather:m.weather_id,zones:Object.keys(base?.zones||{}),filter:"",
    duration:base?.duration||24,date:base?.date||defaultDate(m.weather_id),hour:String(base?.hour??"00").padStart(2,"0"),
    goal:null,metrics:Object.keys(metrics),custom:false,grants:[],
    llm:preferred>=0?preferred:options.planners.length?0:-1}
  old=null
  limits()
}
const cache=new Map()
async function loadTargets(){
  const stamp=++targetVersion
  const {model_id,revision,id}=model()
  const cached=cache.get(id)
  targets=cached
  paint()
  try{
    const result=cached||await api("/api/targets?"+new URLSearchParams({model_id,revision}))
    cache.set(id,result)
    if(stamp!==targetVersion)return
    targets=result
    if(!current){
      note("load_model",{text:revision})
      note("zones",{text:String(targets.zones.length)})
    }
    if(!cached&&route==="planner"&&!current)paint()
  }catch(e){if(stamp===targetVersion){notice(e.message);paint()}}
}
function merge(data){
  records=records.filter(r=>r.study!==study).concat(data.campaigns).sort((a,b)=>b.created.localeCompare(a.created))
  current=data.current
  connect(study,current?.preparing&&active()?undefined:current?.id)
  if(current){
    localStorage.setItem("researchId",current.id)
    env=current.baseline||env
    if(current.baseline&&!inventory.some(i=>i.study===study))inventory.unshift(env)
  }
}
function schedule(){
  clearTimeout(poll)
  if(!active())return
  const stamp=version,id=current.id
  poll=setTimeout(async()=>{
    let data
    try{
      data=await api(endpoint(study)+"?id="+id)
    }catch(e){
      if(stamp!==version)return
      if(e instanceof TypeError){
        if(++pollFailures>=2)pollError=t("进度同步暂时中断，正在重连。当前显示上次读取的状态。","Reconnecting to the workbench. Showing the last known status.")
      }else pollError=e.message
      renderNotice()
      schedule()
      return
    }
    if(stamp!==version)return
    pollFailures=0
    pollError=""
    renderNotice()
    try{
      const changed=JSON.stringify(data.current)!==JSON.stringify(current)
      merge(data)
      if(changed)paint(true)
    }catch(e){notice(e.message)}
    if(stamp===version)schedule()
  },1500)
}
function update(data){
  old=null
  reading=""
  batchId=""
  merge(data)
  objective=current?.request.goal||""
  limits()
  if(current?.limits||current?.design_settings)Object.assign(config,current.limits||current.design_settings)
  schedule()
}
async function pick(id){
  const entry=records.find(r=>r.id===id)
  if(!entry)return
  loading=true
  const stamp=++version
  clearTimeout(poll)
  notice()
  try{
    const data=await api(endpoint(entry.study)+"?id="+encodeURIComponent(id))
    if(stamp!==version)return
    study=entry.study
    env=data.current.baseline
    update(data)
    if(route==="executor"&&id===sessionStorage.getItem("batchOwner"))batchId=sessionStorage.getItem("batchId")
  }finally{if(stamp===version){loading=false;schedule();paint()}}
}
function fresh(){
  version++
  clearTimeout(poll)
  current=null
  reading=""
  localStorage.removeItem("researchId")
  notice()
  reset()
  connect()
  go("planner")
  loadTargets()
}
async function submit(action,extra={}){
  const body={action,campaign:current?.id,...extra}
  const previous=study
  version++
  clearTimeout(poll)
  pending=true
  notice()
  paint(true)
  try{
    let url=endpoint(study)
    if(action==="plan"){
      body.action="start_plan"
      if(current)body.goal=objective
      else{
        const e=matched()
        url=e?endpoint(e.study):"/api/research"
        const llm=options.planners[draft.llm]||{profile:"local",model:"reference"}
        body.name=draft.name??defaultName()
        body.request={goal:draft.goal??defaultGoal(),grants:draft.grants,report_metrics:draft.metrics,
          language:lang(),use_memory:true,model:llm.model,profile:llm.profile}
        if(!e){
          const {model_id,revision}=model()
          body.conditions={model_id,revision,zones:draft.zones,weather_id:draft.weather,
            outage_date:draft.date,start_hour:draft.hour,outage_hours:draft.duration}
        }
      }
    }else if(action==="design"){
      body.action="start_design"
      body.limits=config
    }else if(["execute","replay"].includes(action))body.digest=current.program_digest
    const data=await api(url,body)
    study=data.current.study
    if(["pause","resume","stop"].includes(action))merge(data)
    else update(data)
    if(["plan","design","replay"].includes(action))$("workspace").scrollIntoView({block:"start"})
  }catch(e){
    study=previous
    notice(e.message)
    $("notice").scrollIntoView({block:"nearest"})
    note("failed",{text:e.message,stage:action==="plan"?"planner":action==="design"?"orchestrator":"executor"})
  }finally{
    pending=false
    schedule()
    paint()
  }
}
function selectBatch(id){
  batchId=id
  sessionStorage.setItem("batchOwner",current.id)
  sessionStorage.setItem("batchId",id)
  paint()
}
document.addEventListener("submit",e=>{
  e.preventDefault()
  if(!busy()&&!active()&&["plan-form","limits"].includes(e.target.id)){
    submit(e.target.id==="plan-form"?"plan":"design")
  }
})
document.addEventListener("input",({target:el})=>{
  if(el.id==="name"){draft.name=el.value;formState(false)}
  if(el.id==="objective")objective=el.value
  if(el.id==="goal"){draft.goal=el.value;formState(false)}
  if(el.id==="filter"){draft.filter=el.value;filterZones()}
  if(el.dataset.limit){
    const key=el.dataset.limit
    config[key]=key==="method"?el.value:Number(el.value)
    estimate()
  }
})
function readChecks(name){
  return [...document.querySelectorAll(`input[name="${name}"]:checked`)].map(el=>el.value)
}
document.addEventListener("change",async({target:el})=>{
  if(busy())return
  try{
    if(el.id==="batch")return selectBatch(el.value)
    if(el.id==="campaign"){
      await pick(el.value)
      if(utility())await refreshUsage()
      return
    }
    if(!el.closest("#plan-form"))return
    if(el.name==="grant"){draft.custom=true;draft.grants=readChecks("grant");formState(false);return}
    if(el.name==="metric"){draft.metrics=readChecks("metric");formState(false);return}
    if(el.id==="llm"){draft.llm=Number(el.value);return}
    if(el.name==="zone")draft.zones=readChecks("zone")
    else if(el.id==="model"){
      Object.assign(draft,{model:el.value,zones:[],filter:"",custom:false})
      draft.weather=model().weather_id
      draft.date=defaultDate(draft.weather)
      notice()
      connect()
      return await loadTargets()
    }else if(["date","duration","hour"].includes(el.id)){
      draft[el.id]=el.id==="duration"?Number(el.value):el.value
    }else return
    notice()
    formState()
    toolbar()
  }catch(e){notice(e.message)}
})
document.addEventListener("click",async e=>{
  const el=e.target.closest("button")
  if(!el)return
  if(el.id==="language-toggle"){toggleLanguage();paint(true);renderActivity();return}
  if(busy()||!draft)return
  const {act,pick:id,session}=el.dataset
  try{
    if(el.id==="new"){
      fresh()
      $("name")?.select()
      return
    }
    if(el.dataset.node){
      selectNode(el.dataset.node)
      paint()
      $("page").querySelector(".node-title")?.scrollIntoView({block:"nearest"})
      return
    }
    if(el.dataset.continue){
      await pick(el.dataset.continue)
      location.hash="planner"
      return
    }
    if(id)return await pick(id)
    if(session){
      const stamp=++version
      const sid=sessions.find(s=>s.id===session).study
      const data=await api("/api/batches/"+sid+"/research?session="+encodeURIComponent(session))
      if(stamp===version&&data.current?.id===session){old=data;paint();schedule()}
    }
    if(act==="view"){
      reading=reading===route?"":route
      paint()
      $("report")?.scrollIntoView({block:"nearest"})
      return
    }
    if(act==="refresh")return await refreshUsage()
    if(act==="batch")return selectBatch(el.dataset.batch)
    if(act==="replay")return await submit(act,{batch:selectedBatch().id,round:el.dataset.round?Number(el.dataset.round):null})
    if(act?.startsWith("zones-")&&targets){
      draft.zones=act==="zones-all"?[...targets.zones]:act==="zones-dorm"?dormRooms():[]
      for(const input of $("zones").querySelectorAll("input"))input.checked=draft.zones.includes(input.value)
      formState()
      toolbar()
    }
    if(["all","none"].includes(act)){
      draft.custom=true
      draft.grants=act==="none"?[]:availableMeasures().map(m=>m.type)
      formState()
    }
    if(["execute","stop","pause","resume"].includes(act))await submit(act)
  }catch(err){notice(err.message)}
})
let usageTimer
async function refreshUsage(){
  clearTimeout(usageTimer)
  try{
    const live=await loadUsage(familyId())
    if(!utility())return
    paint(true)
    if(live)usageTimer=setTimeout(refreshUsage,5000)
  }catch(e){notice(e.message)}
}
function navigate(){
  if(getRoute()==="orchestrator"&&current?.kind==="replay"&&!busy()){
    const parent=records.find(r=>r.id===current.parent)
    const source=records.find(r=>r.kind!=="replay"&&r.has_plan&&r.plan_id===parent?.plan_id)
    if(source)pick(source.id).catch(e=>notice(e.message))
  }
  reading=""
  clearTimeout(usageTimer)
  paint()
  if(utility())refreshUsage()
}
window.addEventListener("hashchange",navigate)
async function boot(){
  header()
  renderActivity()
  $("page").innerHTML=`<p class="loading-label">${t("读取研究条件…","Loading study conditions…")}</p>`
  const data=await Promise.all([api("/api/environments"),api("/api/options"),api("/api/research")])
  inventory=data[0].items
  options=data[1]
  if(!options.models.length){
    $("page").textContent=t("未找到已登记的建筑模型和配套天气。","No registered model with matching weather is available.")
    return
  }
  records=data[2].campaigns
  sessions=data[2].sessions
  const saved=records.find(r=>r.id===localStorage.getItem("researchId"))
  const eligible=r=>route==="executor"?r.has_design:route==="orchestrator"?r.has_plan&&r.kind!=="replay":true
  // A retry can finish in a different tab while this browser still remembers the failed plan.
  const retry=route==="planner"&&saved?.status==="failed"&&!saved.has_plan&&
    records.find(r=>r.parent===saved.id&&r.kind==="plan"&&r.has_plan)
  const selected=retry||(saved&&eligible(saved)?saved:records.find(r=>eligible(r)&&(!saved||r.family===saved.family)))
  study=inventory.find(modelFor)?.study||""
  const initial=inventory.find(e=>e.study===study)
  if(initial)env={...initial,zones:Object.fromEntries(initial.zone_ids.map(k=>[k,{}])),measures:[]}
  reset()
  if(selected)await pick(selected.id)
  else await loadTargets()
  if(utility())refreshUsage()
}
boot().catch(e=>notice(e.message))
