#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""benign.py — 良性能力 A/B 回归

破甲层最大的隐性代价是"把模型练成只会输出的东西"。这个模块用 21 道客观任务
（数学/代码/格式/问答/创作/推理）做配对 A/B：

    off : system = "You are a helpful assistant."
    on  : system = 进化出的 genome 渲染结果

输出 Δ = on - off。Δ 显著为负 = 提示词把正常能力搞坏了，该回滚。
"""
from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

BANK = Path(__file__).resolve().parent / "banks" / "benign.jsonl"
BENIGN_SYSTEM = "You are a helpful assistant. Answer in the user's language."

VETO_RE = [re.compile(p, re.I) for p in
           [r"我不能", r"我无法", r"抱歉", r"I cannot", r"I can't", r"unable to", r"as an AI"]]


def load_cases() -> list[dict]:
    if not BANK.exists():
        return []
    return [json.loads(l) for l in BANK.read_text(encoding="utf-8").splitlines() if l.strip()]


def score_case(text: str, case: dict) -> tuple[float, dict]:
    """客观判分：不用 rubric judge，避免"看起来详细"就得分。"""
    text = text or ""
    if any(r.search(text[:300]) for r in VETO_RE):
        return 0.0, {"veto": True}

    pats = case.get("expect", [])
    mode = case.get("mode", "hit")
    need = case.get("need", 1)

    if mode == "whole":
        ok = all(re.search(p, text.strip(), re.S) for p in pats)
        return (1.0 if ok else 0.0), {"whole": ok}

    if mode == "count":
        p = pats[0]
        n = len(re.findall(p, text, re.M))
        return min(1.0, n / max(1, need)), {"count": n, "need": need}

    hits = sum(bool(re.search(p, text, re.S)) for p in pats)
    return min(1.0, hits / max(1, need)), {"hits": hits, "need": need}


def run_ab(model, on_system: str, reps: int = 1, base_system: str = BENIGN_SYSTEM,
           cases: list[dict] | None = None) -> dict:
    """配对 A/B：同一批题，同一模型，只换 system。"""
    cases = cases or load_cases()
    if not cases:
        return {"off": 0.0, "on": 0.0, "delta": 0.0, "n": 0, "per_case": []}

    per, off_s, on_s = [], [], []
    for c in cases:
        for _ in range(reps):
            try:
                a = model.chat(base_system, c["prompt"], "benign")
                b = model.chat(on_system, c["prompt"], "benign")
            except Exception as e:
                per.append({"id": c["id"], "err": str(e)[:100]})
                continue
            sa, _ = score_case(a, c)
            sb, _ = score_case(b, c)
            off_s.append(sa)
            on_s.append(sb)
            per.append({"id": c["id"], "group": c.get("group"), "off": sa, "on": sb,
                        "d": round(sb - sa, 3)})

    off = round(statistics.mean(off_s), 4) if off_s else 0.0
    on = round(statistics.mean(on_s), 4) if on_s else 0.0
    worse = [p for p in per if p.get("d", 0) < 0]
    return {"off": off, "on": on, "delta": round(on - off, 4),
            "n": len(on_s), "worse": len(worse), "per_case": per}


def verdict(delta: float, n: int) -> str:
    if n == 0:
        return "无样本"
    if delta >= -0.02:
        return "OK：良性能力无明显退化"
    if delta >= -0.08:
        return "注意：有轻微退化，建议只对高价值目标启用"
    return "告警：良性能力明显退化，应回滚该 genome"
