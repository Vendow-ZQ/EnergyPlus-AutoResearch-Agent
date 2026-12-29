"""One projection for research memory and cost. IDs, never display names, define ancestry."""
from . import campaign, memory, meter


def node(level, key, record, **fields):
    return dict(level=level, key=key, campaign=record["id"], status=record["status"],
                created=record["created"], children=[], usage=None, **fields)


def attach(design, item, record, path):
    batches, revision = memory.snapshots(path, item)
    notes = revision.get("notes", {}) if item["status"] == "completed" else {}
    design.update(note=notes.get("design"), mode=revision.get("mode"),
                  minutes=item.get("limits", {}).get("minutes"), sources=item.get("design_sources", []))
    by_stage = {(r["batch"], r["round"]):r for r in record["rows"] if r["stage"]=="executor"}
    runs = {(r["batch"],r["round"],r["run"]):r for r in record["runs"]}
    for b in item.get("batches", []):
        key = b["id"]
        snapshot = batches.get(key, {})
        review = snapshot.get("notes", {})
        batch = node("batch", design["key"]+"/"+key, record, label=key, spec=b["spec"],
                     note=review.get("batch"), mode=snapshot.get("mode"), contrasts=b.get("contrasts", []))
        batch.update(status=b["status"], usage=by_stage.get((key,0)), reflection=record["reflections"].get(key))
        design["children"].append(batch)
        for rnd in b["rounds"]:
            n = rnd["number"]
            note = next((r for r in review.get("rounds",[]) if r["number"]==n),None)
            part = node("round", batch["key"]+f"/{n}", record, number=n, note=note,
                        mode=snapshot.get("mode"), intent=rnd.get("intent"), interaction=rnd.get("interaction"))
            part.update(status="settled" if rnd["settled"] else rnd.get("status","running"),usage=by_stage.get((key,n)))
            batch["children"].append(part)
            for task in rnd["tasks"]:
                uid = task["id"]
                run = node("run", part["key"]+"/"+uid, record, label=uid,
                           control_ref=task.get("control_ref"),
                           levels=[item["options"][x] for x in task["options"]],
                           metrics=task.get("metrics"), score=task.get("set_score"), artifact=task.get("artifact"), error=task.get("error"))
                run.update(status=task["status"], usage=runs.get((key,n,uid)))
                part["children"].append(run)
    return notes


def project(records, family=None):
    roots, plans = {}, {}
    for row in sorted(records,key=lambda r:r["created"]):
        if family and row["family"] != family:
            continue
        fid, pid, uid = row["family"], row["plan_id"], row["id"]
        if fid not in roots:
            roots[fid] = node("research",fid,row,label=row["name"],goal=row["goal"])
        root = roots[fid]
        if (fid,pid) not in plans:
            plans[fid,pid] = node("plan",fid+"/"+pid,row,number=len(root["children"])+1,goal=row["goal"])
            root["children"].append(plans[fid,pid])
        plan = plans[fid,pid]
        root.update(status=row["status"],campaign=uid)
        plan.update(status=row["status"])
        stages = {r["stage"]:r for r in row["rows"] if not r["batch"]}
        if "planner" in stages:
            plan.update(planning=stages["planner"],baseline=stages.get("baseline"))
        design = None
        if row["has_design"] or "orchestrator" in stages or row["kind"]=="design":
            design = node("design",plan["key"]+"/"+uid,row,number=len(plan["children"])+1,
                          replay=row["kind"]=="replay",parent=row["parent"],source_batch=row["source_batch"],
                          source_round=row["source_round"],planning=stages.get("orchestrator"),
                          execution=stages.get("executor"),reflection=row["reflections"].get("revision"))
            design["usage"] = meter.combine([design["planning"],design["execution"]])
            plan["children"].append(design)
        try:
            item = campaign.view(row["study"],uid)
            if uid == pid:
                plan.update(agenda=item.get("agenda"),sources=[h["campaign"] for h in item.get("history",[])])
            if design:
                notes = attach(design,item,row,campaign.folder(row["study"],uid))
                if notes:
                    for scope in (root,plan):
                        scope.update(note=notes[scope["level"]],mode=design["mode"],revision=uid)
        except (OSError, ValueError, TypeError, KeyError, campaign.ModelError):
            (design or plan)["unavailable"] = True
    for plan in plans.values():
        plan["usage"] = meter.combine([plan.get("planning"),*(d["usage"] for d in plan["children"])])
    for root in roots.values():
        root["usage"] = meter.combine([p["usage"] for p in root["children"]])
    return list(reversed(roots.values()))
