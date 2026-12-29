import {enhanceSelect} from "./select.js";

export function installContext({api,t,el,selected,navigate}) {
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
  const value = (x,p)=>p.shade ? t(p.shade.name,p.shade.en)+" "+x+" m" :
    p.strategy ? t(p.strategy.name,p.strategy.en) : p.policy ? p.policy : p.board ? p.board.name+" "+p.board.thickness_mm+" mm" : p.product ? [p.product.kind==="parametric" ? p.product.cell+" "+p.product.role : p.product.manufacturer,p.product.name,"U "+p.product.u_factor,
    "SHGC "+x,"VT "+p.product.visible_transmittance].join(" · ") : p.unit==="m" && p.name==="thickness" ? Number((x*1000).toFixed(3))+" mm" :
    x+(p.unit==="1"?"":" "+p.unit);
  const measure = key=>({
    window_glazing:t("外窗玻璃","Window glazing"),
    roof_insulation:t("屋面保温","Roof insulation"),
    wall_insulation:t("外墙保温","Wall insulation"),
    reflective_roof:t("屋面太阳吸收率","Roof solar absorptance"),
    window_shading:t("外遮阳","Exterior shading"),
    natural_ventilation:t("自然通风策略","Ventilation policy"),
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
  function jump(batch, round, label) {
    return action(label, () => { dialog.close(); navigate(batch, round); });
  }

  function dateEvidence(point) {
    const dates = point.dates;
    const positive = dates.filter(d => d.delta > 0).length;
    const title = t(`在 ${dates.length} 个日期中有 ${positive} 次优于基准`,
                    `Beat baseline on ${positive} of ${dates.length} dates`);
    const part = add(el("details", null, "observation"), el("summary", title));
    for (const d of dates) {
      const row = add(el("div", null, "memory-proof"), el("strong", d.date),
                      el("span", signed(d.delta) + t(" 分", " pts")));
      for (const [batch, round] of d.sources) {
        row.append(jump(batch, round, batch + t(" · 第 " + round + " 轮", " · Round " + round)));
      }
      part.append(row);
    }
    return part;
  }

  function trials(group) {
    const host = el("div");
    const rows = group.observations;
    const filter=el("label",null,"context-threshold");
    const input=el("input");
    Object.assign(input,{type:"number",min:"0",max:"100",step:"any",value:"0"});
    filter.append(t("筛选综合分增幅大于","Highlight score gains above"),input,t("分","points"));
    const results=el("div");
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
        section.append(add(el("header"),el("h3",measure(series.measure)),el("span",t("基准 ","Baseline ")+base)),
          el("p",t("超过阈值的实测档位：","Observed settings above threshold: ")+
            (above.map(p=>value(p.value,{...param,...p})).join(", ")||t("暂无","None"))));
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
          line.append(el("b",value(p.value,{...param,...p})),meter,el("strong",label),badges);
          const row=add(el("div",null,"dose-row"),line);
          if (p.dates) row.append(dateEvidence(p));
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
    host.append(filter, results);
    return host;
  }
  function showReplication(campaign) {
    const {events,parameters}=campaign;
    const host=el("section",null,"replication");
    host.append(el("h3",campaign.name+" · "+campaign.model+" · "+campaign.hours+" h"),
      el("p",campaign.zones.join(", ")),
      el("p", t("SET 增分 · 10 分钟初筛 · 粗体为 1 分钟复核",
                "SET gain · 10-min screening · Bold values show 1-min checks"), "context-note"));
    const result=el("div",null,"contrast-scroll");
    function paint() {
      const index="SET";
      const table=el("table");
      const header=el("tr");
      header.append(el("th",t("措施","Intervention")),...events.map(e=>el("th",e.date+" "+String(e.hour).padStart(2,"0")+":00")),
        el("th",t("初筛改善场次","Positive screens")));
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
    host.append(result,
      el("p",events.map(e=>e.date+" · "+e.batch).join(" / "),"evidence"));
    paint();
    return host;
  }
  let request = 0, activeKey;
  dialog.addEventListener("close", () => {
    request++;
    activeKey = undefined;
    body.replaceChildren();
  });

  function notebookPage(group, seq) {
    const page = el("section", null, "memory-group");
    const c = group.case;
    const meta = el("p", [c.revision, c.zones.join(", "), c.weather_id.split("/").at(-1)].join(" · "), "context-note");
    meta.title = c.weather_id;
    page.append(meta);
    const points = new Map(group.series.flatMap(s => s.points.map(p => [p.id,p])));
    const panel = memoryGroup(group, points, seq);
    page.append(panel);
    const title = t(`实验依据 · ${group.batches.length} 个批次 · ${group.tested} 个参数组合`,
                    `Evidence · ${group.batches.length} batches · ${group.tested} settings`);
    const proof = add(el("details", null, "memory-evidence"), el("summary", title));
    proof.open = !group.notes;
    const draw = () => {
      if (proof.open && proof.childElementCount === 1) proof.append(trials(group));
    };
    proof.ontoggle = draw;
    draw();
    page.append(proof);
    for (const campaign of group.campaigns) page.append(campaignEvidence(campaign));
    return page;
  }

  function campaignEvidence(campaign) {
    return add(el("details",null,"memory-evidence"),
      el("summary", campaign.name + t(` · ${campaign.events.length} 次断电对照`,
        ` · ${campaign.events.length} paired outages`)), showReplication(campaign));
  }

  function memoryGroup(group, points, seq) {
    const section = el("div");
    const facts = new Map(group.verified.map(f => [f.id, f]));
    const label = f => measure(f.measure) + " " + value(f.value, {...f, name:f.measure.endsWith("insulation") ? "thickness" : ""});
    const evidence = ids => {
      const details = add(el("details", null, "observation"), el("summary", t("查看依据", "Evidence")));
      for (const id of ids) {
        const fact = facts.get(id);
        details.append(el("strong",label(fact) + " · " + signed(fact.median_delta) + t(" 分", " pts")));
        const point = points.get(id);
        if (point?.dates) details.append(dateEvidence(point));
        for (const row of group.observations.filter(r => r.id === id)) details.append(source(row));
      }
      return details;
    };
    for (const conflict of group.conflicts) {
      section.append(el("p", measure(conflict.measure) + " " + value(conflict.parameter.value, conflict.parameter)
        + t(" · 复跑结果冲突，待复核", " · Conflicting results need review"), "form-error"));
    }
    if (!group.notes) {
      if (group.status === "conflict" || !group.verified.length) return section;
      const best = group.verified.reduce((a,b) => a.median_delta >= b.median_delta ? a : b);
      section.append(el("strong", t("已测最高分 · ", "Best tested · ") + label(best) +
        t("，相对基准 ", " vs baseline ") + signed(best.median_delta) + t(" 分", " pts")));
      const busy = group.status === "writing";
      const failed = group.status === "failed";
      const state = el("p", busy ? t("正在整理实验记忆…", "Reflecting on experiments…") :
        failed ? t("模型反思失败，实验记录已保留。", "Reflection failed. Trial data retained.") :
        t("已有仿真记录，尚无模型总结。", "Simulation data available. No model summary yet."));
      const controls = add(el("div", null, "memory-controls"), state);
      section.append(controls);
      if (group.destination) {
        const button = action(failed ? t("重试", "Retry") : t("生成总结", "Generate summary"), async () => {
          const {host, model} = group.destination;
          if (!confirm(t("将本组启用批次的假设、评价与仿真摘要发送至 ", "Send enabled trials’ hypotheses, reviews and simulation summaries to ") +
            host + " · " + model + "?")) return;
          button.disabled = true;
          state.textContent = t("正在整理实验记忆…", "Reflecting on experiments…");
          try {
            await api("/api/memories/reflect", {batch:group.batches[0].id, destination:group.destination});
            if (seq === request && dialog.open) await openMemories();
          } catch(error) {
            state.textContent = error.message;
            button.disabled = false;
          }
        });
        controls.append(button);
      }
      if (points.get(best.id)?.dates) section.append(dateEvidence(points.get(best.id)));
      return section;
    }
    const notes = group.notes;
    const block = (title, rows, render) => {
      if (!rows.length) return;
      const list = el("div", null, "memory-notes");
      for (const row of rows) list.append(render(row));
      section.append(add(el("div", null, "memory-line"), el("h4", title), list));
    };
    const claim = item => add(el("article"), el("p", item.text), evidence(item.refs));
    block(t("实验结论", "Findings"), notes.conclusions, claim);
    block(t("实验经验", "Lessons"), notes.experience, claim);
    block(t("已检验假设", "Tested hypotheses"), notes.tested, item => {
      const comparator = facts.get(item.against);
      const target = comparator ? label(comparator) : t("基准", "baseline");
      const result = item.supported ? t("优于", "beat ") : t("未优于", "did not beat ");
      return add(el("article"), el("strong", label(facts.get(item.option)) + " · " + result + target +
        " " + signed(item.delta) + t(" 分", " pts"), item.supported ? "hit" : ""),
        el("p", item.text), evidence([...new Set([item.option, ...(item.refs || [])])]));
    });
    block(t("待验证假设", "Open hypotheses"), notes.pending, item => {
      const point = group.settings[item.option];
      const comparator = facts.get(item.against);
      const target = comparator ? label(comparator) : t("基准", "baseline");
      return add(el("article"), el("strong", measure(point.measure) + " " +
        value(point.parameter.value, point.parameter) + t(" 能否优于" + target + "？", " · Can it beat " + target + "?")),
        el("p", item.text), evidence(item.refs));
    });
    return section;
  }

  async function openMemories(managing = false) {
    const seq = ++request;
    body.replaceChildren(el("p", t("正在读取实验记忆…", "Loading experiment memory…"), "loading-label"));
    try {
      const {memories, groups, campaigns, skipped, excluded_campaigns, invalid_archives} = await api("/api/memories");
      if (seq !== request || !dialog.open) return;
      body.replaceChildren();
      if (!memories.length && !groups.length && !campaigns.length)
        body.append(el("p", t("暂无通过核验的实验记忆。", "No audited experiment memories yet.")));
      const toolbar = el("div", null, "memory-toolbar");
      const manager = add(el("details", null, "memory-manager"),
        el("summary", t("管理记忆", "Manage memory")));
      manager.open = managing === true || !groups.length;
      const host = el("div");
      body.append(toolbar,host);
      if (groups.length) {
        const choice = el("select");
        choice.setAttribute("aria-label", t("实验工况", "Experimental conditions"));
        groups.forEach(g => choice.add(new Option(g.case.model_id + " · " + fmt(g.case) + " · " + g.batches[0].id, g.key)));
        const initial = groups.find(g => g.key === activeKey) ||
          groups.find(g => g.batches.some(b => b.id === selected())) || groups[0];
        choice.value = initial.key;
        choice.onchange = () => {
          activeKey = choice.value;
          host.replaceChildren(notebookPage(groups[choice.selectedIndex], seq));
        };
        if (groups.length > 1) {
          toolbar.append(choice);
          enhanceSelect(choice);
        } else toolbar.append(el("h3", initial.case.model_id + " · " + fmt(initial.case)));
        choice.onchange();
      }
      if (memories.length) toolbar.append(manager);
      for (const campaign of campaigns) body.append(campaignEvidence(campaign));
      const missing = [...skipped.map(r => r.batch), ...excluded_campaigns];
      if (missing.length || invalid_archives.length) {
        const count = missing.length + invalid_archives.length;
        const details = add(el("details",null,"excluded"), el("summary",
          t(`${count} 条记录未纳入`, `${count} excluded records`)));
        if (missing.length) details.append(el("p",missing.join(" · ")));
        if (invalid_archives.length) details.append(el("p",t("归档校验失败 ", "Invalid archives ") + invalid_archives.length));
        body.append(details);
      }
      if (groups.some(g => g.status === "writing")) {
        setTimeout(() => {
          if (seq === request && dialog.open) openMemories(manager.open);
        }, 4000);
      }
      for (const {batch, enabled} of memories) {
        const info = add(el("div"), el("strong", batch));
        const error = el("p", null, "form-error");
        error.hidden = true;
        info.append(error);
        const button = action(enabled ? t("停用", "Disable") : t("启用", "Enable"), async () => {
          button.disabled = true;
          error.hidden = true;
          try {
            await api("/api/memories", {batch, enabled: !enabled});
            if (seq === request && dialog.open) await openMemories(true);
          } catch (failure) {
            error.textContent = failure.message;
            error.hidden = false;
            button.disabled = false;
          }
        });
        button.setAttribute("aria-label", button.textContent + " " + batch);
        manager.append(add(el("div", null, "memory-source"), info, button));
      }
    } catch (error) {
      if (seq === request) body.replaceChildren(el("p", error.message, "form-error"),
        action(t("重试", "Retry"), openMemories));
    }
  }

  document.getElementById("context-open").onclick = () => {
    if (!dialog.open) dialog.showModal();
    body.scrollTop = 0;
    openMemories();
  };
}
