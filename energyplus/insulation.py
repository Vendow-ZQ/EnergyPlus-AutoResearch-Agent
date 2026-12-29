"""Shared thermal properties and signed conduction evidence for opaque insulation."""
from math import isfinite

from .catalog import ModelError

FILMS = 0.15  # Illustrative combined m² K/W, excluded from layer resistance.
FIELDS = ("thickness", "conductivity", "density", "specificheat")


def properties(board):
    return dict(zip(FIELDS, (board["thickness_mm"]/1000, board["conductivity_w_mk"],
                             board["density_kg_m3"], board["specific_heat_j_kgk"]), strict=True))


def layer_r(layer):
    if not all(type(layer.get(k)) in (int, float) and isfinite(layer[k]) and layer[k] > 0
               for k in ("thickness", "conductivity")):
        raise ModelError("Assembly needs finite positive thickness and conductivity for each layer.")
    return layer["thickness"] / layer["conductivity"]


FLUX = "Surface Inside Face Conduction Heat Transfer Rate per Area"


def heat_flux_summary(times, values, minutes):
    """Signed inner-face energy per m². Clock windows are not solar elevations."""
    from math import fsum
    if not values or len(times) != len(values) or not all(isfinite(q) for q in values):
        raise ModelError("Missing or invalid surface flux samples.")
    return {
        "positive": fsum(max(q, 0) for q in values)*minutes/60,
        "negative": fsum(min(q, 0) for q in values)*minutes/60,
        "net_06_18": fsum(q for t,q in zip(times, values) if 6 <= t.hour < 18)*minutes/60,
        "net_18_06": fsum(q for t,q in zip(times, values) if not 6 <= t.hour < 18)*minutes/60,
    }
