"""L2 policies. A batch owns one finite space and sees only its settled rounds."""
from itertools import product
from math import prod
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from ...energyplus.catalog import ModelError
from ..doe import NATIVE, discrete_lhs
from ..retrofit_options import strategy_label
from .orchestrator import DesignBatch, DesignState
from .planning import Line, Schema, ask, validate_factors

Method = Literal["ablation", "lhs", "bayes", "beam"]


class Limits(Schema):
    batches: int = Field(ge=1, le=12)
    rounds: int = Field(ge=1, le=12)
    width: int = Field(ge=2, le=16)
    parallel: int = Field(ge=1, le=8)
    workers: int = Field(ge=1, le=8)
    minutes: Literal[1, 10]
    seed: int = Field(ge=0, le=2147483647)
    method: Literal["auto", "ablation", "lhs", "bayes", "beam"] = "auto"

    @model_validator(mode="after")
    def check(self):
        if self.parallel > min(self.batches, self.workers):
            raise ValueError("并行批次数不可超过总批次或 Worker 总数。")
        return self


class BatchSpec(Schema):
    hypothesis: int = Field(ge=1)
    purpose: Line
    factors: list[Line] = Field(min_length=1, max_length=2)
    tool: Method
    levels: list[Line] = Field(max_length=2)
    expected: Line
    rounds: int | None = Field(default=None, ge=1, le=12)
    width: int | None = Field(default=None, ge=2, le=16)


class Program(Schema):
    batches: list[BatchSpec] = Field(min_length=1, max_length=12)


def catalog(frozen, grants):
    return {o["id"]: dict(factor=o["type"], value=o["parameter"]["value"],
                          label=strategy_label(dict(o, measure_type=o["type"], target=o["target"]["name"])))
            for o in frozen["candidates"] if o["type"] in grants and o["target"].get("scope") == "whole_building"}


def propose(request, agenda, options, limits, history):
    if (request.profile, request.model) == ("local", "reference"):
        choices = []
        for i, h in enumerate(agenda.hypotheses, 1):
            axes = [h.factors] if set(h.factors) <= set(NATIVE) else [[k] for k in h.factors]
            for factors in axes:
                if limits.minutes == 1 or set(factors) <= set(NATIVE):
                    choices.append((i, h, factors))
        if not choices:
            raise ModelError("当前开放的措施需使用 1 分钟原步长。")
        batches = []
        for n in range(limits.batches):
            i, h, factors = choices[n % len(choices)]
            batches.append(BatchSpec(hypothesis=i, purpose=h.statement, factors=factors,
                                     tool=limits.method if limits.method != "auto" else
                                     ("ablation" if limits.width >= 2**len(factors) else "lhs"),
                                     levels=[], expected=h.expected))
        return Program(batches=batches), None
    return ask(request, "design_experiments", Program,
               "You are the experiment designer. Call the design tools by assigning exactly one tool to each "
               "batch, using only subsets of the numbered hypothesis factors (1-based). Use exactly the requested "
               "batch count. Set rounds and width for each batch within the supplied upper limits. Honor a "
               "forced method. ablation requires width >= 2^factor count. Prefer matched ablation for an "
               "interaction, never infer synergy from score optimization alone. lhs stratifies "
               "the finite axes. bayes uses GP-UCB. beam expands neighbors of verified leaders. Choose levels "
               "as [] for automatic selection or one authorized starting ID per factor in order for ablation. "
               "Only window_glazing + roof_insulation may be paired. Other measures require singleton batches "
               "and one-minute fidelity. Never claim a split test identifies an interaction.",
               dict(agenda=agenda.model_dump(), options=options, limits=limits.model_dump(), history=history))


def bayesian_rank(candidates, observed, vectors):
    """Finite Gaussian process with a fixed RBF kernel and upper confidence bound."""
    x = np.array([vectors[row] for row in observed])
    y = np.array(list(observed.values()))
    y = (y - y.mean()) / max(y.std(), 1e-6)
    z = np.array([vectors[row] for row in candidates])

    def kernel(a, b):
        return np.exp(-np.square(a[:, None] - b).sum(axis=-1) / (2 * .35**2))

    covariance = kernel(x, x) + 1e-6 * np.eye(len(x))
    cross = kernel(z, x)
    weights = np.linalg.solve(covariance, cross.T).T
    utility = weights @ y + 1.96 * np.sqrt(np.maximum(0, 1 - (weights * cross).sum(axis=1)))
    return [candidates[i] for i in np.argsort(-utility, kind="stable")]


class DesignTool:
    def __init__(self, spec, question, options, limits, seed):
        validate_factors(spec.factors, question.factors)
        if (spec.width or 0) > limits.width or (spec.rounds or 0) > limits.rounds:
            raise ModelError("批次设计超过授权的轮数或每轮方案上限。")
        limits = limits.model_copy(update={"width": spec.width or limits.width, "rounds": spec.rounds or limits.rounds})
        if not set(spec.factors) <= set(NATIVE) and (len(spec.factors) > 1 or limits.minutes != 1):
            raise ModelError("仅窗和屋面支持组合及 10 分钟筛选。其他措施请独立分批，使用 1 分钟步长。")
        if limits.method not in ("auto", spec.tool):
            raise ModelError("设计工具与指定方法不符。")
        self.axes = [sorted((i for i, o in options.items() if o["factor"] == k),
                            key=lambda i: (options[i]["value"], i)) for k in spec.factors]
        if not all(self.axes) or (spec.levels and (spec.tool != "ablation" or len(spec.levels) != len(self.axes)
                or any(i not in axis for i, axis in zip(spec.levels, self.axes)))):
            raise ModelError("设计参数超出冻结候选范围。")
        self.ids = sum(self.axes, [])
        self.spec, self.limits, self.seed = spec, limits, seed
        if spec.tool == "ablation" and limits.width < 2**len(self.axes):
            raise ModelError("消融对照首轮需容纳原状、各单项和组合。")
        self.space = list(product(*[[None, *axis] for axis in self.axes]))
        self.vectors = {self.row(p): [(axis.index(i)+1)/len(axis) if i else 0
                                     for i, axis in zip(p, self.axes)] for p in self.space}
        width = min(limits.width, 2**len(self.axes)) if spec.tool == "ablation" else limits.width
        self.capacity = min(len(self.space), width * limits.rounds)

    @staticmethod
    def row(point):
        return tuple(i for i in point if i)

    def select(self, state):
        attempted = set(state.attempted)
        candidates = [r for r in self.vectors if tuple(sorted(r)) not in attempted]
        if not candidates:
            return ()
        n = min(len(candidates), self.limits.width, state.remaining)
        method = self.spec.tool
        scores = {o.options: o.set_score for o in state.observations}
        if method == "ablation":
            # Retain the matched control and singles in previous rounds. Add only missing contrasts.
            start = self.spec.levels or [a[self.seed % len(a)] for a in self.axes]
            anchor = max(scores, key=scores.get) if scores else ()
            def offset(point):
                return sum(abs(axis.index(i) - axis.index(next((k for k in anchor if k in axis), base)))
                           for i, axis, base in zip(point, self.axes, start))
            for point in sorted(product(*self.axes), key=offset):
                contrasts = [(), *((i,) for i in point), point] if len(point) == 2 else [(), point]
                rows = [r for r in contrasts if r in candidates]
                if rows:
                    return tuple(rows[:n])
        if not scores or method == "lhs":
            initial = [()] if () in candidates else []
            count = min(n - len(initial), prod(map(len, self.axes)))
            if count:
                points = discrete_lhs([len(a) for a in self.axes], count, self.seed + len(attempted))
                initial.extend(tuple(axis[i] for axis, i in zip(self.axes, p)) for p in points)
            ordered = [r for r in initial if r in candidates] + [r for r in candidates if r not in initial]
        elif method == "bayes":
            ordered = bayesian_rank(candidates, scores, self.vectors)
        else:
            leaders = sorted(scores, key=scores.get, reverse=True)[:min(3, n)]
            def priority(row):
                return min((sum(abs(x-y) for x, y in zip(self.vectors[row], self.vectors[lead])), rank)
                           for rank, lead in enumerate(leaders))
            ordered = sorted(candidates, key=priority)
        return tuple(ordered[:n])

    def __call__(self, intent, state):
        return DesignBatch(method=self.spec.tool, seed=self.seed + len(state.attempted), rows=self.select(state))

    def preview(self):
        state = DesignState(remaining=self.capacity)
        return self.select(state)
