"""Reproduce the ideal selective filter bound from local G173, CIE XYZ and D65 tables.

Usage: python -m agent.research.glazing_spectrum ASTMG173.csv cmfs.py sds.py
The two Colour dataset files are parsed as literals, never executed.
"""
import ast
import sys
from pathlib import Path


def table(path, name):
    for node in ast.walk(ast.parse(Path(path).read_text())):
        if isinstance(node, ast.Dict):
            for k,v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == name and isinstance(v, ast.Dict):
                    return ast.literal_eval(v)
    raise ValueError(name)


def bounds(solar, cmfs, illuminants):
    import numpy as np
    xyz = table(cmfs, "CIE 1931 2 Degree Standard Observer")
    d65 = table(illuminants, "D65")
    wave = np.arange(300, 2501)
    data = np.loadtxt(solar, delimiter=",", skiprows=2)
    energy = np.interp(wave, data[:,0], data[:,2])
    energy[[0,-1]] *= .5
    energy /= energy.sum()
    light = np.interp(wave, list(d65), list(d65.values())) * [
        xyz[x][1] if 380 <= x <= 780 else 0 for x in wave]
    light /= light.sum()
    # Fractional knapsack: transmit the most photopic flux per unit energy first.
    order = np.argsort(-light / energy)
    def minimum(vt):
        return np.interp(vt, np.r_[0,light[order].cumsum()], np.r_[0,energy[order].cumsum()])
    return {i: round(float(minimum(i/100)), 6) for i in range(1,100)}


if __name__ == "__main__":
    import json
    print(json.dumps(bounds(*sys.argv[1:])))
