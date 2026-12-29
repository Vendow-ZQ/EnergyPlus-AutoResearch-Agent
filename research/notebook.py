"""One retrospective record per condition, with evidence linked by setting and date."""
from collections import defaultdict

from .evidence import ledger
from .memory import memory_view
from .replication import replications


def date_checks(groups):
    """One observation per setting/date. Discordant repeats cannot establish replication."""
    by_setting = defaultdict(lambda: defaultdict(list))
    for group in groups:
        if not group.get("date_series"):
            continue
        for series in group["series"]:
            for point in series["points"]:
                identity = (group["date_series"], point["setting_key"])
                by_setting[identity][group["case"]["outage_date"]].append((group, point))
    for dates in by_setting.values():
        checks = []
        for date, entries in sorted(dates.items()):
            low = min(p["low"] for _, p in entries)
            high = max(p["high"] for _, p in entries)
            if high - low > 1e-6:
                continue
            sources = [[r["batch"], r["round"]] for g, p in entries
                       for r in g["observations"] if r["id"] == p["id"]]
            checks.append(dict(date=date, delta=entries[0][1]["median_delta"], sources=sources))
        if len(checks) >= 2:
            for check in checks:
                for _, point in dates[check["date"]]:
                    point["dates"] = checks


def notebook(study=None):
    """Join only exact audited sources. A multi-date screen never enters the score pool."""
    data = ledger(study)
    memory = memory_view()
    notes = {g["key"]:g for g in memory["groups"]}
    date_checks(data["groups"])
    anchors = {}
    for group in data["groups"]:
        batches = [b["id"] for b in group["batches"]]
        for sid in batches:
            anchors[sid] = group
        entry = notes.get(group["key"])
        if entry and set(entry["batches"]) == set(batches) and all(b["archives"] for b in group["batches"]):
            group.update({k:v for k,v in entry.items() if k not in ("batches", "case")})
        else:
            # Unarchived trials still have audited observations, but no attributable model notes.
            group.update(status="observed", verified=[], conflicts=[])
        group["campaigns"] = []
    data["memories"] = memory["memories"]
    data["campaigns"] = []
    if not study:
        panels = replications()
        for panel in panels["campaigns"]:
            linked = {anchors[e["batch"]]["key"] for e in panel["events"] if e["batch"] in anchors}
            if not linked:
                data["campaigns"].append(panel)
            for group in data["groups"]:
                if group["key"] in linked:
                    group["campaigns"].append(panel)
        data["excluded_campaigns"] = panels["excluded"]
    return data
