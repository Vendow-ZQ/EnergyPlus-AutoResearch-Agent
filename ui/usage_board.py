"""Serve and export the same script-free local development and experiment dashboard."""
import argparse
from datetime import datetime
from html import escape
from pathlib import Path

from ..research.usage import capture_turn, snapshot


def number(value):
    return "未知" if value is None else f"{value:,}"


def table(headings, rows):
    def row(tag, cells):
        return "<tr>"+"".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in cells)+"</tr>"
    return ('<div class="scroll"><table><thead>'+row("th", headings.split())+"</thead><tbody>"
            +"".join(row("td", cells) for cells in rows)+"</tbody></table></div>")


def local(iso):
    return datetime.fromisoformat(iso).astimezone().strftime("%m-%d %H:%M:%S")


def development(rows):
    if not rows:
        return "<p>尚未导入开发计量快照。</p>"
    item = rows[0]
    minutes, seconds = divmod(round(item["elapsed_s"]), 60)
    cards = [("最近任务 · 墙钟时间", f"{minutes} 分 {seconds} 秒"), ("Codex 总 Token", number(item["total_tokens"])),
             ("输入中命中缓存", number(item["cached_input_tokens"])), ("输出", number(item["output_tokens"]))]
    return ('<div class="cards">'+"".join(f"<div><small>{k}</small><strong>{v}</strong></div>" for k,v in cards)
            +"</div><section>"+table("开发开始 计数截至 输入 缓存输入 未缓存输入 输出",
             [[local(d["start"]), local(d["end"]), number(d["input_tokens"]), number(d["cached_input_tokens"]),
               number(d["input_tokens"]-d["cached_input_tokens"]), number(d["output_tokens"])] for d in rows])
            +"<p>按本地任务计数器差值统计。总量为输入加输出，缓存已计入输入。墙钟时间含等待和并行仿真，不能与下表相加。</p></section>")


def campaign(item):
    name = escape(item["name"])
    batches = item["batches"]
    count = sum(b["rounds"] for b in batches)
    text = f'<h2>跨批次学习 · {name}</h2><section><h3>{len(batches)} 批 · {count} 轮 · 本地策略</h3>'
    labels = "批次 经验来源 轮数"
    if item["uses_set"]:
        labels += " 平均最佳SET增分 最终最佳SET增分"
    rows = []
    for batch in batches:
        parents = " + ".join(f"B{k:02}" for k in batch["parents"]) or "隔离"
        row = [f"B{batch['batch']:02}", parents, batch["rounds"]]
        if item["uses_set"]:
            row.extend([f"{batch['auc']:+.3f}", f"{batch['best']:+.3f}"])
        rows.append(row+[f"{batch['decision_and_io_s']*1000:.1f}", batch["tokens"]])
    text += table(labels+" 决策及写盘(ms) Token", rows)
    if not item["uses_set"]:
        text += "<p>旧目标的实验归档。保留用时及已有 SET 复核。</p>"
    if batches and item["uses_set"]:
        text += "<p>10 分钟初筛。每轮保留迄今 SET 综合分最高的方案，也可保留原基准。</p>"
        text += "<details open><summary>逐轮最优 SET 增分</summary>"+table(
            "批次 "+" ".join(f"第{i+1}轮" for i in range(len(batches[0]["trajectory"]))),
            [[f"B{b['batch']:02}"]+[f"{v:+.3f}" for v in b["trajectory"]] for b in batches])+"</details>"
    if item["review"]:
        review = item["review"]
        text += (f'<p>配对平均增益 {review["mean_primary_gain"]:+.3f} 分　·　第二次更新的额外增益 '
                 f'{review["v2_minus_v1"]:+.3f} 分　·　'
                 + ("保留原策略" if review["decision"] == "hold" else "待独立验证") + "</p>")
    if item["panels"]:
        text += "<h2>物理仿真用时</h2>"+table("断电开始 参考批号 新求解 复用 任务墙钟(s) 求解累计(s)",
              [[f"{d} {h}时", p["study"], 9-p["reused"], p["reused"], f"{p['elapsed_s']:.1f}",
                f"{p['solver_s']:.1f}"] for (d,h),p in zip(item["events"], item["panels"])])
        text += "<p>每个工况含一个基准和八个候选。累计时间相加各进程的求解时间。Web 基准准备另计。</p>"
    if item["full"]:
        text += "<h2>1 分钟原步长复核</h2>"+table("提名批次 ΔSET 计算方式 用时(s)",
                [[f"B{r['batch']:02}", f"{r['delta']:+.3f}",
                  {True:"复用",False:"新求解",None:"保留基准"}[r["reused"]], f"{r['elapsed_s']:.1f}"] for r in item["full"]])
    return text+"</section>"


def duration(seconds):
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{seconds:.2f}s"
    hours, rest = divmod(round(seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return (f"{hours}h " if hours else "") + f"{minutes:02}m {seconds:02}s"


def tokens(row, field, zh=False):
    partial_label = "（部分）" if zh else " (partial)"
    if not row["requests"]:
        return "0" if row["elapsed_s"] is not None else "—"
    if row.get("estimated_totals") and field != "cached_input":
        partial = row["coverage"] + row["estimated_calls"] < row["requests"]
        return f'≈{row["estimated_totals"][field]:,}' + (partial_label if partial else "")
    if row[field] is None:
        return "未上报" if zh else "Not reported"
    partial = row["coverage"] < row["requests"]
    return f'{row[field]:,}' + (partial_label if partial else "")


def usage_detail(item, expanded, zh=False):
    def t(chinese, english):
        return chinese if zh else english

    title = escape(item["title"] or item["study"])
    identity = escape(item["study"])
    if item.get("description"):
        title += f' <small>{escape(item["description"])}</small>'
    elif title != identity:
        title += f' <small>{identity}</small>'
    count = sum(row["round"] > 0 for row in item["rounds"])
    status = item["status"]
    status_labels = {
        "completed": "已完成", "running": "运行中", "preparing": "准备中",
        "ready": "就绪", "paused": "已暂停", "failed": "失败",
        "cancelled": "已停止", "interrupted": "已中断", "draft": "草稿",
    }
    english_status = status.replace("_", " ").capitalize()
    status_label = escape(t(status_labels.get(status, english_status), english_status))
    round_count = t(f"{count} 轮", f"{count} round{'s' if count != 1 else ''}")
    summary = (
        f'<summary><span class="identity">{title}</span><span>{status_label} · {round_count}</span>'
        f'<span>{t("有效耗时", "Active time")} <b>{duration(item["elapsed_s"])}</b></span>'
        f'<span>Token <b>{tokens(item, "total", zh)}</b></span></summary>'
    )

    def cells(row):
        return [duration(row["elapsed_s"]), duration(row["model_s"]), duration(row["simulation_s"]),
                *(tokens(row, field, zh) for field in ("total", "input", "output", "cached_input")),
                f'{row["coverage"]} / {row["requests"]}', row.get("estimated_calls", 0), row["retries"]]

    rows = [[t("批次合计", "Batch total"), *cells(item)]]
    for row in item["rounds"]:
        n = row["round"]
        label = {0: t("基准", "Baseline"), -1: t("下一轮方案", "Next proposal"), -2: t("记忆反思", "Memory reflection")}.get(n, t(f"第 {n} 轮", f"Round {n}"))
        rows.append([label, *cells(row)])
    body = table(t("阶段 有效耗时 模型 仿真 Token总量 输入 输出 缓存 实报/调用 估算 重试",
                   "Stage Active Model Simulation Tokens Input Output Cached Reported/Calls Estimated Retries"), rows)
    if item.get("estimated_calls"):
        methods = escape(", ".join(item["estimate_methods"]))
        reported = f'{item["total"]:,}' if item["total"] is not None else t("无", "none")
        count = item["estimated_calls"]
        note = t(f"服务端上报 Token 数为 {reported}。≈ 包含 {count} 次本地估算（{methods}）。估算基于可见文本，仅供参考。",
                 f"Provider-reported tokens: {reported}. ≈ includes {count} locally estimated calls ({methods}). "
                 "Estimates use visible text only and are not billing counts.")
        body += f'<p class="meter-note">{note}</p>'
    return '<details class="panel"'  + (" open" if expanded else "") + ">" + summary + body + "</details>"


def render_batches(data, selected=None, *, language="en"):
    zh = language == "zh-CN"

    def t(chinese, english):
        return chinese if zh else english

    title = t("资源消耗", "Time &amp; Tokens")
    hint = t("有效耗时扣除暂停时间。≈ 表示含本地估算。基准阶段若无模型调用，Token 消耗为 0。",
             "Active time excludes pauses. ≈ includes local estimates. A baseline without model calls uses 0 tokens.")
    time_guide = t("有效耗时计至最后一条记录。仿真耗时包含排队时间。模型耗时和仿真耗时均计入有效耗时。",
                   "Active time ends at the last recorded event. Simulation includes queue time. Model and simulation times are part of active time.")
    token_guide = t("Token 总量包含输入和输出，缓存已计入输入。实报/调用表示完整回传用量的请求数与请求总数。估算列统计含本地估算的请求。“部分”表示仍有请求用量缺失。横线表示无记录。",
                    "Tokens include input and output. Cached tokens are counted in input. Reported/Calls compares requests with complete usage to total requests. Estimated counts locally estimated calls. Partial totals omit missing counts. A dash means no recorded activity.")
    items = sorted(data["studies"], key=lambda r: r["study"] != selected)
    content = "".join(usage_detail(item, i == 0, zh) for i, item in enumerate(items))
    if not content:
        content = f'<p class="panel empty">{t("暂无实验批次。", "No experiment batches yet.")}</p>'
    if data["errors"]:
        content += f'<p role="alert">{t("已跳过无法读取的批次", "Unreadable batches skipped")} · {len(data["errors"])}</p>'
    return f"""<!doctype html>
<html lang="{t("zh-CN", "en")}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · AutoResearch</title>
<style>{(Path(__file__).parent/"web_static/style.css").read_text()}{(Path(__file__).parent/"web_static/usage.css").read_text()}</style></head>
<body><main>
<header class="topbar"><div class="brand"><span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>
<div><strong>AutoResearch</strong><small>ENERGYPLUS</small></div></div>
<a class="button-link" href="/">{t("工作台", "Workbench")}</a></header>
<div class="heading"><h1>{title}</h1><a class="button-link primary" href="">{t("刷新", "Refresh")}</a></div>
<div class="usage-report" lang="{t("zh-CN", "en")}"><p class="usage-hint">{hint}</p>
<details class="guide"><summary>{t("计量说明", "How usage is measured")}</summary>
<p>{time_guide}</p><p>{token_guide}</p></details>
{content}</div></main></body></html>"""


def render(data, standalone=False):
    if not standalone:
        return render_batches(data)
    style = "<style>"+(Path(__file__).parent/"web_static/export.css").read_text()+"</style>"
    studies = data["studies"]
    n = sum(r["requests"] for r in studies)
    covered = sum(r["coverage"] for r in studies)
    web = table("Web批次 请求 重试 完整计量 输入 输出 缓存输入 请求耗时(s) 仿真观测(s)",
                [[r["study"], r["requests"], r["retries"], r["coverage"],
                  *[number(r[k]) if r["requests"] else "—" for k in ("input","output","cached_input")],
                  f"{r['model_s']:.1f}", f"{r['simulation_s']:.1f}"] for r in studies])
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>开发与实验计量 · AutoResearch</title>'+style+'<main><header><small>AUTORESEARCH / ENERGYPLUS</small>'
            '<h1>开发时间与 Token 消耗</h1></header><h2>Codex 开发任务</h2>'+development(data["development"])
            +"".join(campaign(item) for item in data["campaigns"])
            +f"<h2>研究 Agent · Web 历史</h2><section><h3>{n} 次逻辑请求中有 {covered} 次完整回传输入和输出</h3>"
            +"<p>用量仅合计已上报部分。未知表示服务未返回数字，横线表示没有可计量的请求。重试单列。仿真观测包含排队和审计。</p>"
            +web+f"</section><p>跳过 {len(data['errors'])} 条不可读记录。</p></main></html>")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-turn", action="store_true")
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    if args.capture_turn:
        print(capture_turn())
    if args.export:
        args.export.write_text(render(snapshot(), True))
