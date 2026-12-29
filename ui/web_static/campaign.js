const $ = id => document.getElementById(id)
const esc = x => String(x ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))
const num = (x,n=2) => Number.isFinite(x) ? x.toFixed(n) : "—"
const option = (v,s,selected=false) => `<option value="${esc(v)}" ${selected?"selected":""}>${esc(s)}</option>`
const badge = status => `<span class="tag ${esc(status)}">${esc(({planned:"已规划",designed:"待执行",running:"执行中",queued:"排队中",pending:"待执行",settled:"已结算",verified:"已核验",completed:"已完成",cancelled:"已取消",stopping:"停止中",interrupted:"已中断",failed:"失败",budget_exhausted:"预算用完",round_limit:"轮次结束"})[status]||status)}</span>`
const json = x => `<pre>${esc(JSON.stringify(x,null,2))}</pre>`
const control = "原状对照"
const routes = {
  planner:["研究计划","L3 · Research Planner","确定研究目标与授权范围，由研究者 Agent 提出假设并安排优先级。"],
  orchestrator:["实验设计","L2 · Experiment Orchestrator","把假设转成实验批次，选择设计工具，锁定首轮方案和后续选点规则。"],
  executor:["实验执行","L1 · EnergyPlus Executor","Worker 按契约独立求解和核验。每轮结算后，实验设计层再决定下一轮参数。"],
  memory:["研究记忆","Memory","按研究、批次、轮次、设计与运行追溯预测和实测结果。"]
}
const tools = {auto:"自主选择",ablation:"消融对照",lhs:"拉丁超立方",bayes:"贝叶斯优化",beam:"束搜索"}
const policies = {ablation:"先做配对对照，后续围绕高分方案补充缺失的参数对照。",lhs:"按离散参数分层采样，排除已试点。",bayes:"首轮分层探索，此后用高斯过程的置信上界选点。",beam:"首轮探索，此后围绕已核验的高分方案扩展相邻档位。"}
const methods = ["window_glazing","roof_insulation"]
let env, records=[], current, options, sessions=[], study, old, route, draft, config, pending=false, timer
let version=0
const active=()=>["running","queued","stopping"].includes(current?.status)
const endpoint=()=>`/api/batches/${encodeURIComponent(study)}/campaigns`
function notice(text="",kind="error"){
  $("notice").textContent=text
  $("notice").className=kind
  $("notice").hidden=!text
}
async function get(path, payload){
  const res=await fetch(path,payload?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)}:{})
  const data=await res.json()
  if(!res.ok) throw new Error(data.error || "请求失败")
  return data
}
const when=s=>new Date(s).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false})
const empty=(text,href,label)=>`<section class="panel placeholder"><p>${esc(text)}</p><a class="btn" href="#${href}">${label} →</a></section>`
const fname=k=>env.measures.find(m=>m.type===k)?.labels[0]||k
const labels=ids=>ids.length?ids.map(i=>esc(current?.options[i]?.label||i)).join(" ＋ "):control
const metrics=rows=>`<div class="overflow"><table><thead><tr>${["热区","超限度时","超限时长","峰值","首次超限","恢复时间","综合分"].map(s=>`<th>${s}</th>`).join("")}</tr></thead><tbody>${Object.entries(rows).map(([key,o])=>{
  const s=o.SET||o
  return `<tr><td title="${esc(key)}">${esc(key.replace(/^TZ_F\d+_/,""))}</td><td>${num(s.degree_hours_c_h,1)} °C·h</td><td>${num(s.exceedance_duration_h,1)} h</td><td>${num(s.peak_index_c,1)} °C</td><td>${s.time_to_first_exceedance_h==null?"未超限":num(s.time_to_first_exceedance_h,1)+" h"}</td><td>${s.recovery_time_h==null?"未恢复":num(s.recovery_time_h,1)+" h"}</td><td>${num(s.score)}</td></tr>`
}).join("")}</tbody></table></div>`
function modelPanel(){
  const g=env.geometry
  return `<section class="panel"><div class="row"><div><h2>${esc(env.title)}</h2><p class="context">${esc(env.date)} ${esc(env.hour)} 时断电 · ${env.duration} 小时 · ${Object.keys(env.zones).length} 个评价热区</p></div>
  <div class="score"><small>SET 基准分</small><strong>${num(env.score)}</strong><small>/ 100</small></div></div>
  ${metrics(env.zones)}
  <details><summary>查看基准输入与评价口径</summary><p>整栋改造，分热区评价。1 分钟求解，10 分钟计算 SET，阈值 30 °C，综合分越高越好。</p><p>${esc(env.model)} · ${esc(g.thermal_zones)} 个热区 · ${esc(g.spaces)} 个空间</p><p>天气 ${esc(env.weather)}</p>${json(g)}</details></section>`
}
function measures(){
  const read=Boolean(current)
  const allowed=read?current.request.grants:draft.grants
  return `<section class="panel"><div class="row"><h2>改造措施授权 <span class="badge" id="granted">已选 ${allowed.length} 类</span></h2>
    ${read?"":`<div class="actions"><button class="link" data-act="all">全选可用</button><button class="link" data-act="none">清空</button></div>`}</div>
    <div class="measures">${env.measures.map(m=>`<label title="${esc(m.reason||m.caution||m.labels[0])}" class="measure ${m.enabled?"":"unavailable"}"><input type="checkbox" name="grant" value="${esc(m.type)}" ${allowed.includes(m.type)?"checked":""} ${read||!m.enabled?"disabled":""}><span><strong>${esc(m.labels[0])}</strong><small>${m.enabled?m.option_ids.length+" 档 · "+(methods.includes(m.type)?"可组合":"单项 1 min"):"当前不可用"}</small></span></label>`).join("")}</div>
    <details><summary>措施适用条件与限制</summary>${env.measures.filter(m=>m.reason||m.caution).map(m=>`<p><b>${esc(m.labels[0])}</b>　${esc(m.reason||m.caution)}</p>`).join("")}</details></section>`
}
function researchForm(){
  return `<section class="panel hero"><div class="row"><h2>研究委托</h2><span class="badge">Planner</span></div>
  <div class="form"><label>研究目标<textarea id="goal" rows="4" maxlength="750">${esc(draft.goal)}</textarea></label>
  <label>推理模型<select id="llm">${options.planners.map((m,i)=>option(i,m.model+" · "+m.profile,i===draft.llm)).join("")}${option(-1,"本地固定规则 · 不调用模型",draft.llm===-1)}</select></label>
  <label class="check"><input type="checkbox" id="remember" ${draft.use_memory?"checked":""}>参考同基准下已完成的研究记忆</label>
  <div class="note">读取 EP 模型摘要、五项 SET 指标和授权措施，生成有优先级的假设、预期结果与否证条件。计划自动写入研究记忆。</div>
  <div><button data-act="plan" class="primary wide" ${draft.grants.length&&draft.goal.trim()?"":"disabled"}>生成研究计划　→</button>
  <p class="caption top" id="disclosure">${disclosure()}</p></div></div></section>`
}
const disclosure=()=>draft.llm===-1?"固定规则用于校验流程，不使用 LLM。":"生成计划和设计时，会将必要的研究摘要发送到所选模型服务。此步不启动仿真。"
function agendaPanel(){
  const a=current.agenda
  return `<section class="panel hero"><div class="row"><h2>研究假设</h2><span class="tag">${esc(current.request.model)}</span></div>
  <p><b>${esc(a.objective)}</b></p><p class="muted">${esc(a.priority_reason)}</p>
  ${a.hypotheses.map((h,i)=>`<details ${i===0?"open":""}><summary>H${i+1}　${esc(h.statement)}</summary>
  <p>${h.factors.map(f=>`<span class="tag">${esc(fname(f))}</span>`).join(" ")}</p>
  <p>${esc(h.rationale)}</p><p><b>预期结果　</b>${esc(h.expected)}</p><p><b>否证条件　</b>${esc(h.falsifier)}</p></details>`).join("")}
  <div class="note top"><p><b>局限　</b>${esc(a.limitations)}</p><p><b>下一步　</b>${esc(a.next_step)}</p></div>
  <p class="caption top">已保存 · 参考 ${current.history.length} 份可比研究记忆</p>
  ${route==="planner"?'<a class="btn primary wide top" href="#orchestrator">进入实验设计　→</a>':""}</section>`
}
function planner(){
  return `<div class="layout"><div class="stack">${modelPanel()}${measures()}</div>${current?agendaPanel():researchForm()}</div>`
}
function limitField(id,label,min,max){
  return `<label>${label}<input min="${min}" max="${max}" type="number" value="${config[id]}" data-limit="${id}"></label>`
}
function designer(){
  return `<section class="panel"><div class="row"><h2>设计约束</h2><span class="badge">Orchestrator</span></div>
  <form class="form" id="limits"><div class="grid2"><label>实验设计工具<select data-limit="method">${Object.entries(tools).map(([k,v])=>option(k,v,k===config.method)).join("")}</select></label>
  <label>仿真步长<select data-limit="minutes">${option(1,"1 分钟 · 全部可用单项",config.minutes===1)}${option(10,"10 分钟 · 仅窗与屋面",config.minutes===10)}</select></label></div>
  <div class="grid3">${limitField("batches","实验批次",1,12)}${limitField("rounds","每批轮次上限",1,12)}${limitField("width","每轮方案上限",2,16)}
  ${limitField("parallel","并行批次上限",1,8)}${limitField("workers","Worker 总上限",1,8)}${limitField("seed","采样种子",0,2147483647)}</div>
  <div class="note" id="estimate">${estimate()}</div><div class="stack">${Object.entries(policies).map(([k,v])=>`<p><b>${tools[k]}　</b><span class="muted">${v}</span></p>`).join("")}</div>
  <button class="primary">生成实验契约　→</button><p class="caption">沿用研究计划选定的模型。生成后锁定工具、预算与首轮方案，前往执行页确认后才启动仿真。</p></form></section>`
}
function estimate(){
  let {batches,rounds,width,parallel,workers}=config
  return `最多 ${batches*rounds*width} 次独立求解，含各批原状对照。每批最多同时运行 ${parallel?Math.min(width,Math.floor(workers/parallel)):0} 个 Worker，空间用尽或出现未核验项时提前结束。`
}
function contract(b){
  const s=b.spec,l={...current.limits,rounds:b.rounds_limit||current.limits.rounds,width:b.width||current.limits.width}
  return `<section class="panel"><div class="row"><h2>${b.id} · H${s.hypothesis}　${tools[s.tool]}</h2><span class="tag">≤ ${b.budget} 次求解</span></div>
  <p><b>${esc(s.purpose)}</b></p><p>预期　${esc(s.expected)}</p>
  <p class="caption">${s.factors.map(k=>esc(fname(k))).join(" × ")} · 种子 ${b.seed} · ${l.minutes} min</p>
  <h3 class="top">第 1 轮 · 已锁定</h3>${b.preview.map((ids,i)=>`<div class="strip"><span class="step">D${String(i+1).padStart(2,"0")}</span><span>${labels(ids)}</span><small>SET</small></div>`).join("")}
  ${l.rounds>1?`<p class="note top">后续至第 ${l.rounds} 轮　${policies[s.tool]}每轮最多 ${l.width} 项，读取上轮核验回执后才生成下一份契约。</p>`:""}
  <details><summary>查看契约参数和候选编号</summary>${json({batch:b.id,scope:current.digest,tool:s.tool,seed:b.seed,limits:l,rows:b.preview,options:Object.fromEntries(Object.entries(current.options).filter(([,o])=>s.factors.includes(o.factor)))})}</details></section>`
}
function orchestrator(){
  if(!current)return empty("还没有研究计划。先授权可用措施，生成要检验的假设。","planner","研究计划")
  return `<div class="layout reverse">${agendaPanel()}<div class="stack">${current.batches?`<div class="panel row"><strong>${current.batches.length} 批 · 每批最多 ${current.limits.rounds} 轮 · ${current.limits.parallel} 批并行</strong><a class="btn primary" href="#executor">查看执行　→</a></div>${current.batches.map(contract).join("")}`:designer()}</div></div>`
}
function roundBlock(r,mem){
  return `<div class="timeline"><h3>Round ${r.number}　<span class="muted">${esc(tools[r.method]||r.method)} · ${r.settled?"已结算":"执行中"}</span></h3>
  ${r.rejection?`<p class="error">${esc(r.rejection)}</p>`:""}
  ${r.tasks.map((t,i)=>`<details><summary class="run"><span class="step">${mem?"Design ":""}${esc(t.design||"D"+(i+1))}<small>Run ${esc(t.id)}</small></span><span>${labels(t.options)}</span>${badge(t.status)}<strong>${t.set_score!=null?num(t.set_score,4)+" 分":"—"}</strong></summary>
  <p><b>Run ${esc(t.id)}</b>　${t.elapsed?num(t.elapsed,1)+" s":""}</p>
  ${t.error?`<p class="error">${esc(t.error)}</p>`:""}
  ${t.metrics?metrics(t.metrics):""}${t.audit?`<p class="caption">步长 ${t.audit.interval_minutes} min · ${t.audit.outage_intervals} 个断电时步 · 制冷代理核验 ${t.audit.audited_cooling_proxy_zones} 个热区</p>`:""}
  ${mem?json(t):`<p class="caption">${esc(t.artifact)}</p>`}</details>`).join("")}
  ${old&&r.interaction!=null?`<p class="note top">同轮评分交互量 ${num(r.interaction,4)} 分，按 AB − A − B ＋ 原状计算。</p>`:""}</div>`
}
function contrastSummary(b){
  if(!b.contrasts?.length)return ""
  const matched=b.contrasts.filter(x=>!x.missing.length)
  return `<details open><summary>交互证据 · ${matched.length} / ${b.contrasts.length} 个组合对照齐全</summary>
    <p class="muted">仅在同一批次、相同参数下计算 AB − A − B ＋ 原状。缺项时保留为待验证假设。</p>
    ${b.contrasts.map(x=>`<p><b>${esc(x.run)}</b>　${x.missing.length?`缺少对照　${x.missing.map(labels).join("、")}`:`评分交互量 ${num(x.interaction,4)} 分　<small>对照 ${esc(x.controls.join("、"))}</small>`}</p>`).join("")}</details>`
}
function results(b,mem=false){
  const done=b.rounds.flatMap(r=>r.tasks)
  return `<section class="panel"><div class="row"><h2>Batch ${esc(b.id)} · H${b.spec.hypothesis} · ${esc(tools[b.spec.tool])}</h2>${badge(b.status)}</div>
  <p>${esc(b.spec.purpose)}</p><p class="muted">预期　${esc(b.spec.expected)}</p>
  <p class="caption top">${done.filter(r=>r.status==="verified").length} 项已核验 · ${done.filter(r=>r.status==="failed").length} 项失败 · 预算 ${b.budget} 项</p>
  ${b.rounds.length?b.rounds.map(r=>roundBlock(r,mem)).join(""):`<h3 class="top">首轮待派发</h3>${b.preview.map((ids,i)=>`<div class="strip"><span>D${String(i+1).padStart(2,"0")}</span><span>${labels(ids)}</span><span>—</span></div>`).join("")}`}
  ${contrastSummary(b)}${mem?`<details><summary>Batch 契约与来源</summary>${json({session:b.session,seed:b.seed,spec:b.spec,preview:b.preview})}</details>`:""}</section>`
}
function executor(){
  if(!current?.batches)return empty("暂无可执行的实验契约。","orchestrator","实验设计")
  const l=current.limits
  const tasks=current.batches.flatMap(b=>b.rounds.flatMap(r=>r.tasks))
  return `<div class="stack"><section class="panel hero"><div class="row"><h2>${esc(current.request.goal)}　${badge(current.status)}</h2>
  ${current.status==="designed"?'<button data-act="execute" class="primary">启动真实仿真　→</button>':active()?'<button data-act="stop">停止执行</button>':'<a class="btn" href="#memory">查看研究记忆 →</a>'}</div>
  <div class="grid3">${[["已核验 / 求解预算",tasks.filter(t=>t.status==="verified").length+" / "+current.batches.reduce((n,b)=>n+b.budget,0)],["批次并发上限",l.parallel],["Worker 总上限",l.workers]].map(([k,v])=>`<div class="data"><small>${k}</small><b class="kpi">${v}</b></div>`).join("")}</div>
  <p class="caption top">EnergyPlus · ${l.minutes} 分钟步长 · ${l.batches} 批 · 每批最多 ${l.rounds} 轮 · 不复用方案缓存</p>${current.error?`<p class="error">${esc(current.error)}</p>`:""}</section>
  ${current.batches.map(b=>results(b)).join("")}</div>`
}
function memory(){
  return `<div class="layout reverse"><section class="panel"><h2>Campaign · 研究记录</h2><p class="caption">当前基准下的研究计划和证据</p>
  ${records.map(r=>`<button class="card memory-row top ${current?.id===r.id&&!old?"selected":""}" data-pick="${r.id}">${esc(r.goal)}<br><small>${when(r.created)}　${r.id.slice(0,8)}</small>　${badge(r.status)}</button>`).join("")||'<p class="muted top">暂无研究记录</p>'}
  <details ${records.length?"":"open"}><summary>独立实验会话 · ${sessions.length}</summary><p class="caption">保留旧账本原有层级，未标为研究假设。</p>${sessions.map(s=>`<button class="card memory-row top ${s.id===old?.current?.id?"selected":""}" data-session="${s.id}">${esc(s.goal||"历史会话")}<br><small>${when(s.created)}　${s.id.slice(0,8)}</small></button>`).join("")}</details>
  <a class="btn wide top" href="/classic#single">单项实验与历史笔记 ↗</a></section>
  <div class="stack">${old?`<section class="panel"><h2>${esc(old.current?.goal||"独立实验")}</h2><p class="muted">${esc(old.current?.id)}</p><p>${esc(old.error)}</p>${old.rounds.map(r=>roundBlock(r,true)).join("")}</section>`:
    current?`<section class="panel hero"><div class="row"><h2>Campaign · ${current.id.slice(0,8)}</h2>${badge(current.status)}</div>
    <h3>${esc(current.request.goal)}</h3><p>${esc(current.agenda.next_step)}</p><p class="caption">${current.request.grants.map(k=>esc(fname(k))).join(" · ")}</p>
    <details><summary>研究假设、记忆来源和模型调用</summary>${current.agenda.hypotheses.map((h,i)=>`<div class="card top"><h3>H${i+1}　${esc(h.statement)}</h3><p>预期　${esc(h.expected)}</p><p>否证条件　${esc(h.falsifier)}</p></div>`).join("")}<p class="caption top">参考 ${current.history.length} 份研究记录 · ${esc(current.request.model)}</p>${json({sources:current.history.map(r=>r.campaign),planner:current.planner_usage,designer:current.designer_usage})}</details>
    <button data-act="follow" class="top">沿用授权，规划下一项研究 →</button></section>${(current.batches||[]).map(b=>results(b,true)).join("")}`:empty("选择已有记录或新建研究计划。","planner","开始规划")}</div></div>`
}
function paint(){
  route=Object.hasOwn(routes,location.hash.slice(1))?location.hash.slice(1):"planner"
  document.querySelectorAll("nav a").forEach(a=>a.hash==="#"+route?a.setAttribute("aria-current","page"):a.removeAttribute("aria-current"))
  if(!env)return
  const [title,role,subtitle]=routes[route]
  document.title=title+" · AutoResearch"
  $("campaign").innerHTML=option("","新研究",!current)+records.map(r=>option(r.id,when(r.created)+" · "+r.goal,current?.id===r.id)).join("")
  const open=[...document.querySelectorAll("details[open]")].map(el=>el.querySelector("summary").textContent)
  $("page").innerHTML=`<div class="row intro"><div><h1>${title}</h1><p class="lead">${subtitle}</p></div><span class="badge">${role}</span></div>`+
    ({planner,orchestrator,executor,memory})[route]()
  document.querySelectorAll("details").forEach(el=>{if(open.includes(el.querySelector("summary").textContent))el.open=true})
  document.querySelectorAll("[data-act],#limits button").forEach(b=>{if(pending)b.disabled=true})
}
function go(id){
  if(location.hash==="#"+id)paint()
  else location.hash=id
}
function reset(from){
  const allowed=env.measures.filter(m=>m.enabled).map(m=>m.type)
  draft={goal:from?.agenda.next_step||"提高断电期间的热韧性，识别关键改造措施及其协同作用。",grants:from?[...from.request.grants]:allowed,
    llm:from?options.planners.findIndex(m=>m.model===from.request.model&&m.profile===from.request.profile):options.planners.length?0:-1,use_memory:true}
  config={method:"auto",minutes:draft.grants.some(k=>!methods.includes(k))?1:10,batches:1,rounds:2,width:4,parallel:1,workers:2,seed:42}
  old=null
}
function update(data){
  current=data.current
  records=data.campaigns
  clearTimeout(timer)
  if(active())timer=setTimeout(()=>refresh(current.id,true).catch(e=>notice(e.message)),2400)
}
async function refresh(id,poll=false){
  const stamp=++version
  const data=await get(endpoint()+"?"+new URLSearchParams(id?{id}:{initial:1}))
  if(stamp!==version)return
  if(!id){env=data.environment;sessions=data.sessions;reset()}
  if(!poll) old=null
  update(data)
  if(!poll||["executor","memory"].includes(route)||!active())paint()
}
async function selectStudy(id){
  study=id
  clearTimeout(timer)
  notice()
  $("study").value=id
  env=current=null
  $("page").innerHTML='<p class="placeholder">读取基准和研究记忆…</p>'
  await refresh()
}
async function boot(preferred){
  if(location.hash==="#single"){location.replace("/classic#single");return}
  const [data,opts]=await Promise.all([get("/api/environments"),get("/api/options")])
  options=opts
  $("study").innerHTML=data.items.map(e=>option(e.study,`${e.title} · ${e.date} · ${e.duration}h · ${e.zones} 热区 · ${e.study.slice(-6)}`)).join("")
  if(data.items.length)await selectStudy(preferred||data.items[0].study)
  else $("page").innerHTML='<div class="panel placeholder">暂无可用的 SET 基准，先选择模型和工况。</div>'
}
function fresh(from){
  if(!env||pending)return
  version++
  clearTimeout(timer)
  reset(from)
  current=null
  notice()
  go("planner")
}
async function submit(action){
  const body={action,campaign:current?.id}
  if(action==="plan"){
    const llm=options.planners[draft.llm]||{profile:"local",model:"reference"}
    body.request={goal:draft.goal,grants:draft.grants,use_memory:draft.use_memory,model:llm.model,profile:llm.profile}
  }else if(action==="design")body.limits=config
  else if(action==="execute")body.digest=current.program_digest
  const stamp=++version
  pending=true
  document.querySelectorAll("#new,#new-base,#campaign,#study,[data-act],#limits button").forEach(el=>el.disabled=true)
  notice(({plan:"正在核验基准、读取记忆并生成假设…",design:"正在选择工具并检查实验契约…",execute:"正在核对契约并派发任务…",stop:"正在请求停止…"})[action],"busy")
  try{
    const data=await get(endpoint(),body)
    if(stamp!==version)return
    update(data)
    notice()
    go(({plan:"planner",design:"orchestrator",execute:"executor",stop:"executor"})[action])
  }catch(e){notice(e.message)}
  finally{
    pending=false
    document.querySelectorAll("#new,#new-base,#campaign,#study").forEach(el=>el.disabled=false)
    paint()
  }
}
document.addEventListener("click",async e=>{
  const el=e.target.closest("button")
  if(!el||pending)return
  try{
    if(el.dataset.pick){notice();await refresh(el.dataset.pick);return}
    if(el.dataset.session){
      const id=el.dataset.session
      const data=await get(`/api/batches/${study}/research?session=${id}`)
      if(data.current?.id===id){old=data;paint()}
      return
    }
    const a=el.dataset.act
    if(["all","none"].includes(a)){
      draft.grants=a==="none"?[]:env.measures.filter(m=>m.enabled).map(m=>m.type)
      paint()
    }else if(a==="follow")fresh(current)
    else if(a)await submit(a)
  }catch(err){notice(err.message)}
})
document.addEventListener("input",e=>{
  const t=e.target
  if(t.dataset.limit){
    config[t.dataset.limit]=t.dataset.limit==="method"?t.value:Number(t.value)
    $("estimate").textContent=estimate()
  }
  if(t.id==="llm"){draft.llm=Number(t.value);$("disclosure").textContent=disclosure()}
  if(t.id==="goal")draft.goal=t.value
  if(t.id==="remember")draft.use_memory=t.checked
  if(t.name==="grant"){
    draft.grants=[...document.querySelectorAll("input[name=grant]:checked")].map(x=>x.value)
    $("granted").textContent=`已选 ${draft.grants.length} 类`
  }
  const btn=document.querySelector("[data-act=plan]")
  if(btn)btn.disabled=pending||!draft.grants.length||!draft.goal.trim()
})
document.addEventListener("submit",e=>{if(e.target.id==="limits"){e.preventDefault();if(!pending)submit("design")}})
$("new").onclick=()=>fresh()
$("campaign").onchange=e=>e.target.value?refresh(e.target.value).catch(e=>notice(e.message)):fresh()
$("study").onchange=e=>selectStudy(e.target.value).catch(e=>notice(e.message))
window.onhashchange=()=>{paint();window.scrollTo(0,0)}
let pendingZones=0
function zoneCount(){
  $("selected").textContent=`已选 ${$("zones").querySelectorAll(":checked").length} 个`
}
async function target(){
  const model=options.models[Number($("model").value)]
  const key=++pendingZones
  $("weather").innerHTML=options.weather.map(w=>option(w.id,w.name,w.id===model.weather_id)).join("")
  $("zones").textContent="读取模型热区…"
  $("filter").value=""
  $("base-error").textContent=""
  $("prepare").disabled=true
  try{
    const data=await get("/api/targets?"+new URLSearchParams({model_id:model.model_id,revision:model.revision}))
    if(pendingZones!==key)return
    $("zones").innerHTML=data.zones.map(z=>`<label class="check"><input type="checkbox" value="${esc(z)}" ${env?.model===model.revision&&Object.hasOwn(env.zones,z)?"checked":""}>${esc(z)}</label>`).join("")
    zoneCount()
    $("prepare").disabled=false
  }catch(e){$("base-error").textContent=e.message}
}
$("new-base").onclick=()=>{
  if(!options)return
  $("model").innerHTML=options.models.map((m,i)=>option(i,m.title+" · "+m.revision,m.revision===env?.model)).join("")
  $("date").value=env?.date||""
  $("hour").value=env?.hour||"00"
  $("duration").value=env?.duration||24
  $("setup").showModal()
  target()
}
$("model").onchange=target
$("filter").oninput=e=>[...$("zones").children].forEach(l=>l.hidden=!l.textContent.toLowerCase().includes(e.target.value.toLowerCase()))
$("zones").onchange=zoneCount
$("clear").onclick=()=>{$("zones").querySelectorAll("input").forEach(el=>el.checked=false);zoneCount()}
$("close").onclick=()=>$("setup").close()
$("base-form").onsubmit=async e=>{
  e.preventDefault()
  const {model_id,revision}=options.models[Number($("model").value)]
  const zones=[...$("zones").querySelectorAll(":checked")].map(x=>x.value)
  if(!zones.length){$("base-error").textContent="至少选择一个评价热区。";return}
  $("prepare").disabled=true
  try{
    const {id}=await get("/api/batches",{model_id,revision,zones,weather_id:$("weather").value,outage_date:$("date").value,
      start_hour:$("hour").value,outage_hours:Number($("duration").value),max_rounds:1,resilience_index:"SET",policy:"reference"})
    $("setup").close()
    localStorage.setItem("preparingStudy",id)
    watch(id)
  }catch(err){$("base-error").textContent=err.message}
  finally{$("prepare").disabled=false}
}
async function watch(id){
  try{
    const {state}=await get(`/api/batches/${encodeURIComponent(id)}?view=workbench`)
    if(state.baseline_status==="ready"){
      localStorage.removeItem("preparingStudy")
      if(pending||active()){notice(`基准 ${id} 已就绪，刷新后可选。`,"busy");return}
      await boot(id)
      fresh()
    }else if(state.baseline_status==="failed"||["interrupted","cancelled","failed"].includes(state.status)){
      localStorage.removeItem("preparingStudy")
      notice(state.error||"基准准备中断，可在单项工具中查看日志。")
    }else{
      if(!pending)notice(`基准 ${id} 正在准备，完成后会自动加载。`,"busy")
      setTimeout(()=>watch(id),5000)
    }
  }catch(err){notice(err.message)}
}
paint()
boot().then(()=>{const id=localStorage.getItem("preparingStudy");if(id)watch(id)}).catch(err=>notice(err.message))
