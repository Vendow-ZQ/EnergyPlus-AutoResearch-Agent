// A session has its own budget and ledger. It never inherits the single-trial planner.
export function installResearch({$, t, api, el, append, pill, format, delta, setOptions, showError, refresh}) {
  const page = $("research-page"), list = $("session-list"), form = $("research-form");
  const glass = $("design-glass"), roof = $("design-roof"), start = $("research-start");
  let batch, study, selected = "", revision = 0, last = "", data, sending = false;
  const draft = "draft";
  const active = item => ["queued","running","stopping"].includes(item.status);
  const phase = value => ({
    pending:t("待回执","Awaiting receipt"), unsettled:t("未结算","Unsettled"),
    settled:t("已结算","Settled"), unreadable:t("记录异常","Unreadable"),
  })[value] || pill(value).textContent;

  function optionName(option) {
    const p = option?.parameter || {}, g = p.product, b = p.board;
    if (g) return [g.cell || g.name, "U " + g.u_factor, "SHGC " + g.shgc, "VT " + g.visible_transmittance].join(" · ");
    if (b) return [t(b.name,(b.material_id || b.name).toUpperCase()), b.thickness_mm + " mm", "R " + format(b.r_m2k_w)].join(" · ");
    return option?.id || "—";
  }

  function table(headers, rows) {
    const node = el("table");
    const head = node.createTHead().insertRow();
    for (const label of headers) head.append(el("th",label));
    const body = node.createTBody();
    for (const cells of rows) {
      const tr = body.insertRow();
      for (const value of cells) tr.insertCell().append(value);
    }
    return append(el("div",null,"design-table"),node);
  }

  function preview() {
    const base = t("原状","Original");
    const win = glass.selectedOptions[0]?.text || "—", top = roof.selectedOptions[0]?.text || "—";
    $("design-preview").replaceChildren(table(
      [t("设计行","Design"), t("外窗玻璃","Glazing"), t("屋面保温","Insulation")],
      [[t("原状","Control"),base,base],[t("仅外窗","Glazing"),win,base],
       [t("仅屋面","Roof"),base,top],[t("联合改造","Both"),win,top]]));
  }
  glass.onchange = roof.onchange = preview;

  function gate() {
    const {state,contract,driver_active} = batch, c = contract.case;
    if (state.kind !== "outage" || contract.measure_scope !== "whole_building" || c.annual ||
        c.resilience_index !== "SET" || c.feedback === "masked" || !c.zones?.length)
      return t("请新建或切换到整栋纯断电 SET 批次，选择评价热区和完整反馈，取消全年指标。",
        "Use a whole-building outage-only SET batch with zones and full feedback. Leave annual metrics unchecked.");
    if (state.baseline_status !== "ready")
      return t("等待基准就绪。需要重试时，请前往单项实验准备基准。","Wait for the baseline. Retry preparation in Single trials.");
    if (driver_active || data?.sessions.some(active) || !["ready","paused","completed","cancelled"].includes(state.status))
      return t("请等待当前任务结束，或选择空闲批次。","Wait for the current job or select an idle batch.");
    if (!glass.value || !roof.value)
      return t("冻结清单缺少适用的外窗或屋面措施。","This batch has no applicable window or roof option.");
    return "";
  }

  function block(level, label) {
    return append(el("section"),append(el("h2"),el("b",level),el("span",label)));
  }

  function details(title, text) {
    return append(el("details"),el("summary",title),el("p",text));
  }

  function report(round) {
    const intent = round.intent || {}, tasks = round.tasks;
    const left = el("div",null,"research-panel"), right = el("div",null,"research-panel");
    const question = block("L3", t("研究假设","Hypothesis"));
    question.append(el("h3",intent.hypothesis || "—"));
    for (const [key,title] of [["evidence_required",t("所需证据","Evidence required")],
         ["limitations",t("局限","Limits")],["next_step",t("后续判断","Next step")]]) {
      if (intent[key]) question.append(el("p",title),el("div",intent[key]));
    }
    const design = block("L2",t("实验设计","Experimental design"));
    design.append(el("h3",round.method==="factorial" ? t("全因子对照","Factorial comparison") : round.method || t("未锁定","No locked plan")));
    design.append(el("p",t(`本轮锁定 ${tasks.length} 行 · 剩余 ${round.remaining ?? "—"} 个名额`,
      `${tasks.length} rows locked · ${round.remaining ?? "—"} slots left`)));
    const used = new Set(tasks.flatMap(task=>task.options));
    for (const id of used) {
      const option = batch.contract.candidates?.find(o=>o.id===id);
      design.append(el("strong",optionName(option)),el("code",id));
    }
    if (round.rejection) design.append(el("p",round.rejection,"form-error"));
    left.append(question,design);
    const execution = block("L1",t("执行与审计","Execution & audit"));
    const count = tasks.filter(r=>r.status==="verified").length;
    const settled = round.settled ? t("整轮已结算","Round settled") : t("尚未整轮结算","Awaiting settlement");
    execution.append(el("p",t(`${count} / ${tasks.length} 已核验 · ${settled}`,`${count} / ${tasks.length} verified · ${settled}`)));
    const base = tasks.find(r=>!r.options.length && r.status==="verified")?.set_score;
    if (tasks.length) execution.append(table(
      [t("设计行","Design"),t("回执","Receipt"),t("SET 评分","SET score"),t("较原状","Δ control")],
      tasks.map(row=>{
        const label = row.options.map(id=>{
          const opt = batch.contract.candidates?.find(o=>o.id===id);
          return opt?.type==="window_glazing" ? t("外窗","Glazing")+" "+(opt.parameter.product?.cell || id) :
            opt?.type==="roof_insulation" ? t("屋面","Roof")+" "+id : id;
        }).join(" + ") || t("原状","Control");
        const name = row.error || row.artifact ? details(label,row.error || row.artifact) : el("span",label);
        const change = row.options.length && Number.isFinite(base) && row.status==="verified" ?
          delta(row.set_score-base) : "—";
        return [append(el("div"),el("code",row.id),name), el("span",phase(row.status),"receipt-status "+row.status),format(row.set_score),change];
      })));
    execution.append(el("p",t("SET 评分为 0–100 分，越高越好。展开设计行查看证据路径或失败原因。",
      "Higher SET scores are better (0–100). Expand a row for its evidence path or error.")));
    const feedback = el("section",null,"round-feedback");
    feedback.append(el("h3",t("研究反馈","Research feedback")));
    if (!round.settled || round.rejection || !count) {
      feedback.append(el("p",t("暂无可反馈的整轮证据。","No settled evidence available.")));
    } else if (data.current.masked) {
      feedback.append(el("p",t("顶层反馈已屏蔽。此页仅供研究者复查。","Outcomes masked from the planner. Investigator view only.")));
    } else {
      feedback.append(el("p",t(`本轮可反馈 ${count} 项核验结果。失败和取消不计为零分。`,
        `${count} verified observations available. Failed and cancelled rows are not scored as zero.`)));
      if (Number.isFinite(round.interaction)) {
        feedback.append(el("strong",t("SET 评分交互项 ","SET score interaction ")+delta(round.interaction)),
          el("p",t("联合 − 仅外窗 − 仅屋面 + 原状。仅适用于本轮工况与步长。","Both − glazing − roof + control. Valid only for this scenario and timestep.")));
      }
    }
    right.append(execution,feedback);
    return append(el("div",null,"research-layout"),left,right);
  }

  function paint() {
    const {sessions,current,protocol={},rounds} = data;
    const isDraft = selected===draft || !current;
    if (!selected) selected = current?.id || draft;
    const choices = sessions.map(item=>[item.id,[item.web?"Web":"Python",
      item.created ? new Date(item.created).toLocaleString(document.documentElement.lang,{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"}) : item.id.slice(0,8),
      phase(item.status)].join(" · ")]);
    if (isDraft) choices.unshift([draft,t("方案草稿","Draft plan")]);
    setOptions(list,choices,isDraft ? draft : current.id);
    list.hidden = !sessions.length;
    $("new-session").hidden = isDraft;
    $("research-plan").hidden = !isDraft;
    const log = $("research-log");
    log.hidden = isDraft;
    log.replaceChildren();
    if (isDraft) {
      const message = gate();
      $("design-gate").textContent = message;
      $("design-gate").hidden = !message;
      start.disabled = sending || Boolean(message);
      preview();
      return;
    }
    const head = el("div",null,"session-summary");
    const meta = [current.web ? t("外窗与屋面交互对照","Glazing and roof comparison") : current.goal || current.id.slice(0,8),
      current.web?t("固定规划","Fixed plan"):t("Python · 只读","Python · Read only")];
    if (protocol.scope) meta.push("SET",protocol.scope.minutes+" min",t(`预算 ${protocol.budget} · 并发 ${protocol.workers}`,`Budget ${protocol.budget} · Workers ${protocol.workers}`));
    head.append(el("strong",meta.join("  ·  ")),el("span",phase(current.status),"pill "+current.status));
    if (current.web && active(current) && current.status!=="stopping") {
      const stop = el("button",t("停止本次研究","Stop session"),"danger");
      stop.onclick = ()=>send({stop:current.id},stop);
      head.append(stop);
    }
    log.append(head);
    if (current.error || data.error) log.append(el("p",current.error || data.error,"form-error"));
    if (!rounds.length && current.request) log.append(el("p",current.request.hypothesis));
    for (const round of rounds) {
      if (rounds.length>1) log.append(el("h3",t(`第 ${round.number} 轮`,`Round ${round.number}`)));
      log.append(report(round));
    }
    log.append(details(t("会话记录与停止原因","Session ledger and stop reason"),
      [`workbench/autoresearch/${study}/${current.id}/ledger/`,current.reason,protocol.scope?.contract_sha256].filter(Boolean).join(" · ")));
  }

  let polling = false;
  async function load(force=false) {
    if (page.hidden || !study || (polling && !force)) return;
    polling = true;
    const token = ++revision;
    try {
      const result = await api(`/api/batches/${study}/research?session=${encodeURIComponent(selected)}`);
      if (token!==revision || page.hidden) return;
      const key = JSON.stringify(result);
      if (key===last) return;
      data=result;
      paint();
      last=key;
    } catch(error) {
      if (token===revision) showError("research-error",error.message);
    } finally {
      if (token===revision) polling = false;
    }
  }

  async function send(payload,button) {
    if (sending) return;
    const id=study;
    sending=true;
    button.disabled=true;
    showError("research-error");
    try {
      const result=await api(`/api/batches/${id}/research`,payload);
      if (study!==id) return;
      if (result.session) selected=result.session;
      last="";
      await load(true);
      refresh();
    } catch(error) {
      if (study===id) showError("research-error",error.message);
    } finally {
      sending=false;
      button.disabled=false;
      if (data) start.disabled=Boolean(gate());
    }
  }

  form.onsubmit = event=>{
    event.preventDefault();
    if (gate() || !data) return;
    const hypothesis=$("research-hypothesis").value.trim();
    if (!hypothesis) return showError("research-error",t("请填写研究假设。","Enter a hypothesis."));
    send({hypothesis,glass:glass.value,roof:roof.value,minutes:Number($("design-minutes").value),
      workers:Number($("design-workers").value)},start);
  };
  list.onchange = ()=>{ selected=list.value; last=""; showError("research-error"); load(true); };
  $("new-session").onclick = ()=>{ revision++; polling=false; selected=draft; last=""; showError("research-error"); paint(); };
  return {
    load,
    update(view) {
      revision++;
      polling=false;
      if (view?.state.study_id!==study) {
        study=view?.state.study_id;
        data=null; selected=""; last="";
        form.reset();
        list.hidden=$("new-session").hidden=$("research-plan").hidden=$("research-log").hidden=true;
        showError("research-error");
      }
      batch=view;
      if (!view || page.hidden) return;
      for (const [select,type] of [[glass,"window_glazing"],[roof,"roof_insulation"]]) {
        const choices=(view.contract.candidates||[]).filter(o=>o.type===type && o.target?.scope==="whole_building");
        setOptions(select,choices.map(o=>[o.id,optionName(o)]),select.value);
      }
      if (data) paint();
      load();
    }
  };
}
