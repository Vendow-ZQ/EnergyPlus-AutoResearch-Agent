"""Replay inner-door decisions from paired EnergyPlus zone timestep outputs."""
from datetime import timedelta
from math import fsum, isclose

from ..energyplus.catalog import ModelError
from ..energyplus.door_controls import FRACTION, HEAT, HUMIDITY, MIXING, TEMP, diagnostics
from .energyplus_sql import open_outputs, output_series_many

UNITS = {TEMP: "C", HUMIDITY: "", MIXING: "m3/s", "Schedule Value": "", **dict.fromkeys(HEAT, "J")}


def decision(strategy, stamp, room, balcony, w, wb):
    control = strategy["control"]
    if control == "temperature":
        return room - balcony > strategy["delta_c"]
    if control == "enthalpy":
        def enthalpy(t, humidity):
            return 1004.84 * t + max(1e-5, humidity) * (2500940 + 1858.95 * t)
        return enthalpy(room, w) > enthalpy(balcony, wb)
    if control == "temperature_humidity":
        return room > balcony and w > wb
    return {"closed": False, "open": True, "night": stamp.hour >= 20 or stamp.hour < 8}[control]


def audit_series(times, step, before, after, members, strategy, start, end):
    event = [i for i, t in enumerate(times) if start <= t < end]
    if not event or not event[0] or event[-1] == len(times)-1:
        raise ModelError("Missing door evidence before, during or after outage.")
    for data in (before, after):
        if any(v != 1 for v in data[FRACTION, "Schedule Value"]):
            raise ModelError("Exterior opening availability changed.")
    results = {}
    for row in members:
        z, b = row["zone"], row["balcony"]
        base, extra = row["base_m3_s"], row["extra_m3_s"]
        states = []
        for i, stamp in enumerate(times):
            active = start <= stamp < end
            if active:
                opened = decision(strategy, stamp, after[z,TEMP][i-1], after[b,TEMP][i-1],
                                  after[z,HUMIDITY][i-1], after[b,HUMIDITY][i-1])
                states.append(opened)
            for key in (z, b):
                expected = base + opened * extra if active else before[key,MIXING][i]
                if not isclose(after[key,MIXING][i], expected, abs_tol=1e-8):
                    raise ModelError(f"Unexpected door flow {key} at {stamp}: {after[key,MIXING][i]} vs {expected}")
        def balance(data, offset):
            return fsum(data[z,HEAT[offset]][i] - data[z,HEAT[offset+1]][i] for i in event) / 3.6e6
        results[z] = dict(open_hours=sum(states)*step/60,
                          switches=sum(a != c for a,c in zip(states,states[1:])),
                          net_mixing_kwh={k:dict(sensible=balance(d,0),latent=balance(d,2))
                                          for k,d in (("baseline",before),("candidate",after))})
    return dict(rooms=results, exterior_open_fraction=.5, policy=strategy["id"], intervals=len(event),
                step_minutes=step, outside_event_intervals=len(times)-len(event), verified=True)


def audit_doors(baseline, candidate, item, outputs, window):
    pairs = set(map(tuple, outputs))
    members = [r for r in item["target"]["members"] if (r["zone"], MIXING) in pairs]
    if not members or not set(diagnostics(members)) <= pairs:
        raise ModelError("Missing paired bedroom and balcony door diagnostics.")
    requests = [(variable,key,UNITS[variable]) for key,variable in diagnostics(members)]
    start,end,recovered = window
    axis = None
    cases = []
    for path in (baseline, candidate):
        with open_outputs(path) as db:
            series = output_series_many(db, requests, window=(start - timedelta(hours=1), recovered))
        data = {}
        for (variable,key,_),(times,values,step) in series.items():
            if axis is None:
                axis = times, step
            if axis != (times,step):
                raise ModelError("Mismatched door time axes.")
            data[key,variable] = values
        cases.append(data)
    return audit_series(*axis, *cases, members, item["parameter"]["strategy"], start, end)
