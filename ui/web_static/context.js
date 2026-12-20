import {enhanceSelect} from "./select.js";

export function installContext({api,t,el,selected,navigate,transfer}) {
  const dialog = document.getElementById("context-dialog");
  const body = document.getElementById("context-body");
  const add = (node,...children)=>{ node.append(...children); return node; };
  const action = (label,fn)=>{
    const button=el("button",label);
    button.type="button";
    button.onclick=fn;
    return button;
  };
  const num = n=>Number.isFinite(n)?n.toFixed(2):"—";
  const signed = n=>Number.isFinite(n)?(n>0?"+":"")+num(n):"—";
  const value = (x,p)=>p.unit==="m" && p.name==="thickness" ? Number((x*1000).toFixed(3))+" mm" :
    x+(p.unit==="1"?"":" "+p.unit);
  const measure = key=>({
    window_glazing:t("外窗 · SHGC","Windows · SHGC"),
    roof_insulation:t("屋面保温厚度","Roof insulation"),
    balcony_shading:t("阳台遮阳","Balcony shading"),
  }[key]||key);
  const fmt = c=>[c.resilience_index,c.outage_date+" "+String(c.start_hour).padStart(2,"0")+":00",
    (c.outage_hours||24)+" h",c.zones.length+t(" 个热区"," zones")].join(" · ");
  const metricNames=()=>({
    degree_hours_c_h:t("超限度时","Degree-hours"),exceedance_duration_h:t("超限时长","Exposure"),
    peak_index_c:t("峰值","Peak"),time_to_first_exceedance_h:t("首次超限","First exceedance"),
    recovery_time_h:t("恢复时间","Recovery")
  });
  function source(r) {
    const label = r.batch+" · "+t("第 "+r.round+" 轮","Round "+r.round);
    const part=el("details",null,"observation");
    const lines=el("div",null,"context-metrics");
    for (const m of r.metrics) {
      const name = metricNames()[m.id.split(".").at(-1)] || m.id;
      const change = Number.isFinite(m.delta)?signed(m.delta):t("缺失或截尾","Missing or censored");
      lines.append(add(el("div"),el("span",m.zone+" · "+name),el("span",num(m.baseline)+" → "+num(m.candidate)+" "+m.unit),
        el("strong",change,m.status)));
    }
    const proof=el("p",r.hypothesis);
    const link=action(t("查看原始轮次","Open round"),()=>{dialog.close();navigate(r.batch,r.round);});
    const summary=el("summary",label+"  ·  "+num(r.baseline_score)+" → "+num(r.score)+
      (r.replay_of?t(" · 复跑"," · Replay"):""));
    part.append(summary,proof);
    if (Number.isFinite(r.forecast)) part.append(el("p",t("预测变化 ","Forecast ")+signed(r.forecast)+
      t(" · 实测减预测 "," · Observed minus forecast ")+signed(r.delta-r.forecast)));
    part.append(lines,el("p",r.evaluation,"evidence"),link);
    return part;
  }
  function show(group,host) {
    const c=group.case;
    const scope=el("div",null,"context-scope");
    scope.append(el("strong",c.model_id+" · "+c.revision),el("p",c.zones.join(", ")),
      el("p",c.weather_id+" · "+group.key.slice(0,12),"evidence"));
    const rows=group.observations;
    const repeated=rows.length-group.tested;
    scope.append(el("p",[
      t("批次 ","Batches ")+group.batches.length,t("已测参数组合 ","Options tested ")+group.tested+" / "+group.capacity,
      t("重复观测 ","Repeats ")+repeated].join("   ·   ")));
    const filter=el("label",null,"context-threshold");
    const input=el("input");
    Object.assign(input,{type:"number",min:"0",max:"100",step:"any",value:"0"});
    filter.append(t("探索假设：综合分相对基准提升超过","Explore a score gain above"),input,t("分","points"));
    const results=el("div");
    const note=el("p",t("仅比较同条件仿真。复跑不增加独立样本，阈值筛选属于事后探索，不能证明真实建筑效果或全年节能。","Matched simulations only. Replays are not independent. This retrospective filter cannot establish real-world performance or annual savings."),"context-note");
    function draw() {
      const threshold=input.valueAsNumber;
      results.replaceChildren();
      if (!Number.isFinite(threshold)||!input.validity.valid) {
        results.append(el("p",t("请输入 0 到 100 之间的数值。","Enter a value between 0 and 100.")));
        return;
      }
      const scale=Math.max(.01,...rows.map(r=>Math.abs(r.delta)));
      for (const series of group.series) {
        const section=el("section",null,"context-series");
        const first=rows.find(r=>r.id===series.points[0].id);
        const param={unit:series.unit,name:series.parameter};
        const base=value(first.baseline,param)+(Number.isFinite(first.baseline_max)?" – "+value(first.baseline_max,param):"");
        const above=series.points.filter(p=>!p.inconsistent && p.low>threshold);
        section.append(add(el("header"),el("h3",measure(series.measure)),el("span","Baseline "+base)),
          el("p",t("超过阈值的实测档位：","Observed settings above threshold: ")+
            (above.map(p=>value(p.value,param)).join(", ")||t("暂无","None"))));
        for (const p of series.points) {
          const trials=rows.filter(r=>r.id===p.id);
          const good=p.low>threshold&&!p.inconsistent;
          const verdict=p.inconsistent?t("复跑不一致","Discordant"):good?t("达到","Above"):t("未达到","Not above");
          const badges=el("span",verdict,good?"hit":"miss");
          const line=el("div",null,"dose-line");
          const meter=el("div",null,"dose-axis");
          const bar=el("i",null,p.median_delta<0?"negative":"positive");
          bar.style.width=(50*Math.abs(p.median_delta)/scale)+"%";
          meter.append(bar);
          const label=p.inconsistent?signed(p.low)+" … "+signed(p.high):signed(p.median_delta);
          line.append(el("b",value(p.value,param)),meter,el("strong",label),badges);
          const row=add(el("div",null,"dose-row"),line);
          for (const r of trials) {
            const evidence=source(r);
            if (r.regressions||r.limited) evidence.querySelector("summary").append(
              t(` · ${r.regressions} 项退步 / ${r.limited} 项缺失或截尾`,` · ${r.regressions} regressions / ${r.limited} limited`));
            row.append(evidence);
          }
          section.append(row);
        }
        for (const pair of series.brackets) section.append(el("p",
          t("相邻档位增益跨零，区间内未测：","Zero-gain bracket, exact boundary unknown: ")+pair.map(x=>value(x,param)).join(" – "),"context-note"));
        results.append(section);
      }
    }
    input.oninput=draw;
    draw();
    const next=el("div",null,"context-next");
    next.append(el("h3",t("可继续验证的方案","Follow-up tests")));
    const goals={narrow_sign_change:t("缩小收益变号区间","Narrow the sign-change interval"),
      screen_new_family:t("探索新措施","Screen another measure"),test_neighbor:t("验证相邻档位","Test an adjacent setting"),
      challenge_negative_result:t("检验负结果是否延续","Challenge a negative result")};
    for (const n of group.next) next.append(el("p",measure(n.measure)+" · "+value(n.parameter.value,n.parameter)+" — "+goals[n.goal]));
    if(!group.next.length) next.append(el("p",t("候选已测完。可另设断电日期进行外部验证。","All options tested. Validate on a held-out outage date.")));
    next.append(el("p",t("建议来自本组全部观测。新批次默认隔离，仅导入你选择的归档及其上游记忆。","Suggestions use this entire group. New batches are isolated unless you explicitly select an archive and its ancestors."),"context-note"));
    for(const b of group.batches) {
      const entry=el("div",null,"memory-row");
      const info=add(el("div"),el("b",b.id),el("p",b.parents.length?t("继承自 ","Inherited from ")+b.parents.map(k=>k.slice(0,10)).join(", "):t("无上游记忆","No parents")));
      entry.append(info);
      if (!b.archives.length) entry.append(el("span",t("尚未归档","Not archived")));
      for(const key of b.archives) {
        const btn=action(t("基于此记忆新建","Use in new batch"),()=>{dialog.close();transfer(key,c);});
        info.append(el("code",key.slice(0,10)));
        btn.title=key;
        entry.append(btn);
      }
      next.append(entry);
    }
    host.replaceChildren(scope,filter,note,results,next);
  }
  function showReplication(campaign) {
    const {events,parameters}=campaign;
    const host=el("section",null,"replication");
    host.append(el("h3",campaign.name+" · "+campaign.model+" · "+campaign.hours+" h"),
      el("p",campaign.zones.join(", ")),
      el("p",t("各日期单独对照未改造基准。表中为 10 分钟步长初筛增分，粗体下行是已有的 1 分钟复核增分。不同日期来自同一建筑，不能视作独立建筑样本。",
        "Each date uses its own baseline. The first line shows 10-minute screening gains. Bold values below are 1-minute checks where available. Dates share a building."),"context-note"));
    const picker=el("select");
    picker.setAttribute("aria-label",t("选择综合指标","Select score"));
    for(const k of ["HI","SET"]) picker.add(new Option(k,k));
    const result=el("div",null,"contrast-scroll");
    function paint() {
      const index=picker.value;
      const table=el("table");
      const header=el("tr");
      header.append(el("th",t("措施","Intervention")),...events.map(e=>el("th",e.date+" "+String(e.hour).padStart(2,"0")+":00")),
        el("th",t("改善场次","Positive")));
      table.append(add(el("thead"),header));
      const tbody=el("tbody");
      const keys=Object.keys(events[0].screen);
      const name=key=>key.split("+").map(k=>{
        const p=parameters[k];
        return (p.name==="shgc"?"SHGC ":t("屋面 ","Roof "))+value(p.value,p);
      }).join(" + ");
      for(const key of keys.sort((a,b)=>name(a).localeCompare(name(b)))) {
        const tr=add(el("tr"),el("th",name(key)));
        let count=0;
        for(const e of events) {
          const gain=e.screen[key].delta[index];
          const td=el("td",signed(gain));
          count+=Number(gain>0);
          if(e.full[key]) td.append(el("strong",signed(e.full[key][index])));
          const interaction=e.screen[key].interaction;
          if(interaction) td.append(el("small",t("交互 ","Interaction ")+signed(interaction[index])));
          tr.append(td);
        }
        tr.append(el("td",count+" / "+events.length));
        tbody.append(tr);
      }
      table.append(tbody);
      const checked=keys.filter(key=>events.some(e=>e.full[key]));
      const summaries=checked.map(key=>{
        const gains=events.filter(e=>e.full[key]).map(e=>e.full[key][index]);
        const positive=gains.filter(x=>x>0).length;
        return el("p",name(key)+" · "+t("1 分钟复核改善 ","Positive 1-minute checks ")+positive+"/"+gains.length+
          " · "+index+" "+signed(Math.min(...gains))+" – "+signed(Math.max(...gains))+t(" 分"," pts"),"confirmation");
      });
      result.replaceChildren(...summaries,table);
    }
    picker.onchange=paint;
    host.append(picker,result,el("p",t("改善场次按初筛统计。交互项 = 组合增分 − 玻璃单项增分 − 屋面单项增分。只描述综合分的非加和性。","Positive counts use screening scores. Interaction = joint gain − glazing gain − roof gain. This measures non-additivity on the score scale only."),"context-note"),
      el("p",events.map(e=>e.date+" · "+e.batch).join(" / "),"evidence"));
    enhanceSelect(picker);
    paint();
    return host;
  }
  async function openReplication() {
    const seq=++request;
    body.replaceChildren(el("p",t("正在核验各日期的仿真文件…","Checking paired simulation artifacts…"),"loading-label"));
    try {
      const data=await snapshot("/api/replications");
      if(seq!==request||!dialog.open) return;
      body.replaceChildren(...data.campaigns.map(showReplication));
      if(!data.campaigns.length) body.append(el("p",t("还没有可比的跨日期实验。","No matched campaigns yet.")));
      if(data.excluded.length) body.append(el("p",t("未通过核验：","Excluded: ")+data.excluded.join(", "),"form-error"));
    } catch(error) {
      if(seq===request) body.replaceChildren(el("p",error.message,"form-error"),action(t("重试","Retry"),openReplication));
    }
  }
  // A modal session is a snapshot. Reopening always rechecks the artifacts.
  const responses=new Map();
  function snapshot(url) {
    if (!responses.has(url)) {
      const pending=api(url).catch(error=>{
        if(responses.get(url)===pending) responses.delete(url);
        throw error;
      });
      responses.set(url,pending);
    }
    return responses.get(url);
  }
  dialog.addEventListener("close",()=>{request++;responses.clear();body.replaceChildren();});
  let request=0;
  async function open() {
    const seq=++request;
    if(!dialog.open) dialog.showModal();
    body.replaceChildren(el("p",t("正在核验模型、仿真产物和指标…","Auditing models, simulation artifacts and metrics…"),"loading-label"));
    try {
      const {groups,skipped,invalid_archives}=await snapshot("/api/context");
      if(seq!==request||!dialog.open) return;
      const host=el("div");
      body.replaceChildren();
      if(groups.length) {
        const select=el("select");
        select.setAttribute("aria-label",t("选择可比工况","Select matched conditions"));
        groups.forEach((g,i)=>select.add(new Option(fmt(g.case)+" · "+g.key.slice(0,6),String(i))));
        select.selectedIndex=Math.max(0,groups.findIndex(g=>g.batches.some(b=>b.id===selected())));
        select.onchange=()=>show(groups[select.selectedIndex],host);
        body.append(select,host);
        enhanceSelect(select);
        select.onchange();
      } else body.append(el("p",t("还没有满足核验条件的已完成批次。","No completed batches have passed this audit.")));
      const reasons={outside_audit_scope:t("局部改造、全年或旧版口径","Local, annual or legacy scope"),
        masked:t("隐藏反馈","Masked feedback"),not_completed:t("未完成","Not completed"),
        audit_failed_or_busy:t("核验失败或正在写入","Audit failed or busy")};
      const details=add(el("details",null,"excluded"),el("summary",t("未纳入批次","Excluded batches")+" · "+skipped.length));
      for(const row of skipped) details.append(el("p",row.batch+" · "+reasons[row.reason]));
      body.append(details);
      if(invalid_archives.length) body.append(el("p",t("归档校验失败：","Invalid archives: ")+invalid_archives.length,"form-error"));
    } catch(error) {
      if(seq===request) body.replaceChildren(el("p",error.message,"form-error"),action(t("重试","Retry"),open));
    }
  }
  function mode(cross) {
    document.getElementById("matched").setAttribute("aria-pressed", String(!cross));
    document.getElementById("replications").setAttribute("aria-pressed", String(cross));
    body.scrollTop=0;
    if(cross) openReplication(); else open();
  }
  document.getElementById("context-open").onclick=()=>mode(false);
  document.getElementById("matched").onclick=()=>mode(false);
  document.getElementById("replications").onclick=()=>mode(true);
}
