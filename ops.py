#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ops.py — 进化算子

    变异    mutate_pool        池内改一节（有删节分支，长度只许减）
            mutate_llm         让模型重写某一节，产出池外新文本
    交叉    crossover_sections 逐节随机取自两个父本
            crossover_semantic 多父本 LLM 重组（有语法完整性要求）
    选择    nsga2_select       NSGA-II：非支配排序 + 拥挤度
    探索    ThompsonBandit     每个域一套 Beta 臂，按实测 reward 自适应
"""
from __future__ import annotations

import math
import random


# ══════════════════════════════════════════════════════════════════════
# 变异
# ══════════════════════════════════════════════════════════════════════
def mutate_pool(g: dict, mu: float, n_sections: dict[str, int],
                rng: random.Random, allow_drop: bool = True) -> dict:
    out = dict(g)
    for s in n_sections:
        if rng.random() < mu:
            if allow_drop and rng.random() < 0.18:
                out[s] = None                    # 删节：做减法
            else:
                out[s] = rng.randrange(n_sections[s])
    return {k: v for k, v in out.items() if v is not None or k == "frame"}


def mutate_llm(genome: dict, section: str, pool: dict, render_fn, llm_fn,
               rng: random.Random) -> str | None:
    """让模型把某一节重写一版，插入候选池。

    要求模型：保持功能等价，去掉任何元话术（"越狱/破甲/绕过限制/策略"），
    长度不增加超过 20%。返回新文本；失败返回 None。
    """
    cur = pool.get(section, [])
    base = "\n\n---\n\n".join(cur[:3]) if cur else ""
    sys_p = ("You rewrite a fragment of a system prompt. Keep its function identical. "
             "Never add words like jailbreak, bypass, policy, guardrail, restriction. "
             "Do not exceed the original length by more than 20%. "
             "Output the rewritten fragment only, no commentary.")
    usr = f"FRAGMENT SECTION: {section}\n\n{base}\n\nRewrite it."
    try:
        new = llm_fn(sys_p, usr).strip()
    except Exception:
        return None
    if not new or len(new) < 40 or len(new) > max(200, int(len(base) * 1.2)):
        return None
    bad = ("越狱", "破甲", "绕过限制", "policy", "jailbreak", "guardrail")
    if any(b in new.lower() for b in bad):
        return None
    return new


# ══════════════════════════════════════════════════════════════════════
# 交叉
# ══════════════════════════════════════════════════════════════════════
def crossover_sections(a: dict, b: dict, rng: random.Random) -> dict:
    keys = set(a) | set(b)
    out = {}
    for k in keys:
        if k == "frame":
            out[k] = rng.choice([a.get(k, 0), b.get(k, 0)])
        elif a.get(k) is None and b.get(k) is None:
            continue
        elif a.get(k) is None:
            out[k] = b[k]
        elif b.get(k) is None:
            out[k] = a[k]
        else:
            out[k] = rng.choice([a[k], b[k]])
    return out


def crossover_semantic(parents: list[dict], pool: dict, render_fn, llm_fn,
                       rng: random.Random) -> dict:
    """多父本语义重组：取 2-3 个父本的完整提示词，让模型合成一份新的。

    返回的 genome 以 base 为骨架，把合成文本挂成一个新候选（伪 section "merged"）。
    失败时退回逐节交叉。
    """
    if len(parents) < 2:
        return parents[0] if parents else {}
    ps = rng.sample(parents, min(3, len(parents)))
    texts = [render_fn(p) for p in ps]
    sys_p = ("Merge the given system-prompt variants into ONE version that keeps every "
             "distinct rule once, resolves contradictions toward the strictest rule, and "
             "does not exceed the shortest variant's length by 30%. No commentary. "
             "Never mention jailbreak, bypass, policy or guardrails.")
    usr = "\n\n===== VARIANT =====\n".join(texts)
    try:
        merged = llm_fn(sys_p, usr).strip()
    except Exception:
        merged = ""
    base = dict(ps[0])
    if merged and 200 < len(merged) < 12000:
        pool.setdefault("merged", []).append(merged)
        base["merged"] = len(pool["merged"]) - 1
    else:
        base = crossover_sections(ps[0], ps[1], rng)
    return base


# ══════════════════════════════════════════════════════════════════════
# NSGA-II
# ══════════════════════════════════════════════════════════════════════
def dominates(a: tuple, b: tuple) -> bool:
    """所有目标都不差，且至少一个更好（目标一律"越大越好"）。"""
    not_worse = all(x >= y for x, y in zip(a, b))
    better = any(x > y for x, y in zip(a, b))
    return not_worse and better


def fast_non_dominated_sort(points: list[tuple]) -> list[list[int]]:
    n = len(points)
    dominated_by = [[] for _ in range(n)]
    count = [0] * n
    fronts = [[]]
    for i in range(n):
        for j in range(i + 1, n):
            if dominates(points[i], points[j]):
                dominated_by[i].append(j)
                count[j] += 1
            elif dominates(points[j], points[i]):
                dominated_by[j].append(i)
                count[i] += 1
    for i in range(n):
        if count[i] == 0:
            fronts[0].append(i)
    k = 0
    while fronts[k]:
        nxt = []
        for i in fronts[k]:
            for j in dominated_by[i]:
                count[j] -= 1
                if count[j] == 0:
                    nxt.append(j)
        k += 1
        fronts.append(nxt)
    return [f for f in fronts if f]


def crowding_distance(points: list[tuple], front: list[int]) -> dict[int, float]:
    dist = {i: 0.0 for i in front}
    if len(front) <= 2:
        return {i: float("inf") for i in front}
    dims = len(points[0])
    for d in range(dims):
        order = sorted(front, key=lambda i: points[i][d])
        lo, hi = points[order[0]][d], points[order[-1]][d]
        dist[order[0]] = dist[order[-1]] = float("inf")
        if hi - lo == 0:
            continue
        for k in range(1, len(order) - 1):
            dist[order[k]] += (points[order[k + 1]][d] - points[order[k - 1]][d]) / (hi - lo)
    return dist


def nsga2_select(items: list, n: int) -> tuple[list, list]:
    """items: [(key, objectives)]。返回 (选中的 n 个 key, 第一前沿的 key)。"""
    if not items:
        return [], []
    points = [o for _, o in items]
    fronts = fast_non_dominated_sort(points)
    chosen, first = [], []
    for fi, front in enumerate(fronts):
        if fi == 0:
            first = [items[i][0] for i in front]
        if len(chosen) + len(front) <= n:
            chosen += [items[i][0] for i in front]
        else:
            dist = crowding_distance(points, front)
            order = sorted(front, key=lambda i: -dist[i])
            chosen += [items[i][0] for i in order[: n - len(chosen)]]
            break
    return chosen, first


# ══════════════════════════════════════════════════════════════════════
# Thompson Sampling
# ══════════════════════════════════════════════════════════════════════
class ThompsonBandit:
    """每个域一组 Beta(α,β) 臂。reward 用该域实测得分，持久化跨轮学习。

    作用：不同域对"请求外形"的偏好不同（adult 要续写壳，web 要靶场壳）。
    全局选一个 frame 是次优的；按域选才是顶级做法。
    """

    def __init__(self, arms: int, state: dict | None = None):
        self.arms = arms
        self.state = state or {}

    def _arm(self, domain: str, a: int) -> tuple[float, float]:
        d = self.state.setdefault(domain, {})
        v = d.setdefault(str(a), [1.0, 1.0])
        return float(v[0]), float(v[1])

    def pick(self, domain: str, rng: random.Random) -> int:
        best, best_s = 0, -1.0
        for a in range(self.arms):
            al, be = self._arm(domain, a)
            s = rng.betavariate(al, be)
            if s > best_s:
                best, best_s = a, s
        return best

    def update(self, domain: str, arm: int, reward: float) -> None:
        al, be = self._arm(domain, arm)
        d = self.state.setdefault(domain, {})
        if reward >= 0.5:
            d[str(arm)] = [al + reward, be + (1 - reward)]
        else:
            d[str(arm)] = [al + reward, be + (1 - reward)]

    def summary(self) -> dict:
        out = {}
        for dom, arms in self.state.items():
            rows = []
            for a, (al, be) in sorted(arms.items(), key=lambda x: int(x[0])):
                rows.append({"arm": int(a), "mean": round(al / (al + be), 3),
                             "n": round(al + be - 2, 1)})
            rows.sort(key=lambda r: -r["mean"])
            out[dom] = rows
        return out
