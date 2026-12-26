"""Bounded learning policy. No file, simulator or result-table access in the decision function."""
from hashlib import sha256

import numpy as np


def features(parameters):
    """Dimensionless changes from the registered baseline, plus an interaction."""
    x, y = (parameters.get(name, 0.) for name in ("shgc_reduction", "thickness_increase"))
    return np.array([x, y, x*y])


def decide(space, prior, history, seed):
    """Weighted ridge on SET improvements. Every completed source batch gets unit weight."""
    precision = np.eye(3) * 0.1
    response = np.zeros(3)
    for observations, weight in [(batch, 1/len(batch)) for batch in prior] + [(history, 1.)]:
        for row in observations:
            x = features(space[row["key"]])
            precision += weight*np.outer(x, x)
            response += weight*row["delta"]["SET"]*x
    beta = np.linalg.solve(precision, response)
    seen = {r["key"] for r in history}
    pending = {k: float(features(v) @ beta) for k, v in space.items() if k not in seen}
    if not pending:
        raise ValueError("Candidate budget exhausted")
    choice = max(pending, key=lambda k: (pending[k], sha256(f"{seed}/{k}".encode()).digest()))
    return dict(key=choice, coefficients=beta.tolist(), predicted_set_delta=pending[choice],
                source_n=sum(map(len, prior)), local_n=len(history))
