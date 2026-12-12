"""Resolve equivalent daily values in OpenStudio and EnergyPlus schedules."""

from bisect import bisect_left
from collections import defaultdict

from .catalog import ModelError
from .envelope import field
from .inspection import field_key, read_input


def values(obj, key):
    return [r["value"] for r in obj["fields"] if field_key(r["field"]) == key]


def schedule_profiles(path, schedules, target_date):
    """Resolve the active schedule day in both the Ruleset and translated Year forms."""
    records = read_input(path)["objects"]
    objs = defaultdict(dict)
    for obj in records:
        objs[obj["type"]][obj["name"]] = obj
    osm = path.suffix.casefold() == ".osm"
    weekday = target_date.strftime("%A").lower()
    month_day = target_date.month, target_date.day
    results = {}
    for name in sorted(schedules):
        if osm:
            rules = [rule for rule in objs["OS:Schedule:Rule"].values()
                     if field(rule, "schedulerulesetname").get("value") == name
                     and field(rule, f"apply{weekday}").get("value") == "Yes"
                     and field(rule, "datespecificationtype").get("value") == "DateRange"
                     and (field(rule, "startmonth").get("value"), field(rule, "startday").get("value")) <= month_day
                     <= (field(rule, "endmonth").get("value"), field(rule, "endday").get("value"))]
            if rules:
                best = min(rules, key=lambda rule: field(rule, "ruleorder")["value"])
                day_name = field(best, "dayschedulename")["value"]
            else:
                day_name = field(objs["OS:Schedule:Ruleset"][name], "defaultdayschedulename")["value"]
            obj = objs["OS:Schedule:Day"][day_name]
            endpoints = [60 * h + m for h, m in zip(values(obj, "hour"), values(obj, "minute"), strict=True)]
            settings = values(obj, "valueuntiltime")
        else:
            year = objs["Schedule:Year"][name]
            rows = [f["value"] for f in year["fields"] if f["field"].startswith("schedule_weeks.")]
            chunks = [rows[i:i+5] for i in range(0, len(rows), 5)]
            weeks = [week for week, sm, sd, em, ed in chunks if (sm, sd) <= month_day <= (em, ed)]
            if len(weeks) != 1:
                raise ModelError(f"Ambiguous dated EnergyPlus schedule {name}.")
            week = objs["Schedule:Week:Daily"][weeks[0]]
            day_name = field(week, f"{weekday}scheduledayname")["value"]
            obj = objs["Schedule:Day:Interval"][day_name]
            endpoints = [60 * int(h) + int(m) for h, m in (text.split(":") for text in values(obj, "datatime"))]
            settings = values(obj, "datavalueuntiltime")
        if len(endpoints) != len(settings) or not endpoints or endpoints[-1] != 1440:
            raise ModelError(f"Incomplete day schedule {name}.")
        results[name] = [settings[bisect_left(endpoints, minute + 1)] for minute in range(1440)]
    return results
