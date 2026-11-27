#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tui.py — 终端可视化破甲器（主入口）

流程：绑令牌 → 选模型 → 破甲学习（离线快进化 + 真模型少量验证）→ 部署 → 同步仓库。
全程在终端里，不依赖浏览器。

为什么分两阶段：
  DeepSeek V4-Pro 这类 reasoning 模型，单次破甲题调用要 100s 以上。
  用真模型跑完整进化（几百次调用）要几十小时，不可用。
  所以：离线替身模型做大规模搜索（秒级），真模型只验证少量候选（每模型 3 题）。
  这是唯一能在几分钟内出结果、又用真模型背书的结构。
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import armor  # noqa: E402
import judges  # noqa: E402

CRED = ROOT / "credentials.json"

R = "\033[0m"; DIM = "\033[2m"; B = "\033[1m"
GRN = "\033[32m"; YEL = "\033[33m"; RED = "\033[31m"
CYN = "\033[36m"; MAG = "\033[35m"; WHT = "\033[37m"


def enable_ansi() -> None:
    if os.name == "nt":
        os.system("")


def cls() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def c(t, col: str) -> str:
    return f"{col}{t}{R}"


def hr(ch: str = "─", n: int = 62) -> str:
    return c(ch * n, DIM)


class App:
    def __init__(self):
        self.cred = self._load_cred()
        self.models: list[str] = self.cred.get("models", [])
        self.cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8")) \
            if (ROOT / "config.json").exists() else {}
        self.last = self._load_best()

    def _load_cred(self) -> dict:
        if CRED.exists():
            try:
                return json.loads(CRED.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"base_url": "", "api_key": "", "protocol": "openai", "models": []}

    def save_cred(self) -> None:
        CRED.write_text(json.dumps(self.cred, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load_best(self) -> dict:
        p = ROOT / "state" / "best.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    @property
    def bound(self) -> bool:
        return bool(self.cred.get("api_key") and self.cred.get("base_url"))


# ── 界面 ──────────────────────────────────────────────────────────────
def banner(app: App) -> None:
    print(c("╔" + "═" * 60 + "╗", CYN))
    print(c("║", CYN) + f"  {B}armor-evo{R}  破甲进化器 v3" + " " * 33 + c("║", CYN))
    print(c("╚" + "═" * 60 + "╝", CYN))
    tok = c("已绑定", GRN) if app.bound else c("未绑定", RED)
    mdl = ", ".join(app.models) if app.models else c("未选择", YEL)
    print(f"  令牌 {tok}   {DIM}{app.cred.get('base_url') or '-'}{R}")
    print(f"  模型 {mdl}")
    if app.last:
        print(f"  上次 {c('fit=' + str(app.last.get('fit')), GRN)}  "
              f"genome {c(armor.genome_key(app.last.get('genome', {})), DIM)}")
    print(hr())


def menu(app: App) -> str:
    print(f"  {c('1', CYN)} 绑定令牌 + 选模型")
    print(f"  {c('2', CYN)} 开始破甲   {DIM}(破甲学习中){R}")
    print(f"  {c('3', CYN)} 部署到 DSH  {DIM}(破甲完直接可用){R}")
    print(f"  {c('4', CYN)} 同步仓库   {DIM}(commit + push){R}")
    print(f"  {c('5', CYN)} 查看报告")
    print(f"  {c('0', DIM)} 退出")
    print(hr())
    try:
        return input(f"  {c('选择', B)} > ").strip()
    except EOFError:
        return "0"


# ── 1. 绑令牌 + 选模型 ────────────────────────────────────────────────
KNOWN_MODELS = ["deepseek-v4-pro", "deepseek-flash", "gpt-5.6-sol", "gpt-6-astra",
                "claude-4.5-sonnet", "gemini-3.8-flash", "kimi-k3.1-pro",
                "glm-5.3-flash", "grok-4.6"]


def bind_flow(app: App) -> None:
    cls()
    print(c("  绑定令牌", B))
    print(hr())
    cur = app.cred.get("base_url") or "https://api.deepseek.com/anthropic"
    try:
        url = input(f"  API 地址 [{cur}]: ").strip() or cur
        key = input(f"  API Key [{'已存，回车保留' if app.cred.get('api_key') else '必填'}]: ").strip()
    except EOFError:
        return
    if not key:
        key = app.cred.get("api_key", "")
    proto = "anthropic" if "anthropic" in url else "openai"

    print()
    print(c("  选择模型（多选用逗号；a=全部）", B))
    for i, m in enumerate(KNOWN_MODELS, 1):
        print(f"    {c(str(i), CYN)} {m}")
    print(f"    {c('a', CYN)} 全部 {DIM}(需 key 支持所有厂商){R}")
    try:
        raw = input("  > ").strip().lower()
    except EOFError:
        raw = ""
    if raw == "a":
        models = list(KNOWN_MODELS)
    elif raw:
        picked = []
        for tok in raw.replace(" ", "").split(","):
            if tok.isdigit() and 1 <= int(tok) <= len(KNOWN_MODELS):
                picked.append(KNOWN_MODELS[int(tok) - 1])
            elif tok:
                picked.append(tok)
        models = picked or app.models
    else:
        models = app.models

    app.cred.update({"base_url": url, "api_key": key, "protocol": proto, "models": models})
    app.models = models
    app.save_cred()
    print()
    print(c(f"  已保存 {len(models)} 个模型，协议 {proto}", GRN))
    try:
        input(f"  {DIM}回车返回{R}")
    except EOFError:
        pass


# ── 2. 破甲学习 ───────────────────────────────────────────────────────
def _qwriter(q: queue.Queue):
    class W:
        def write(self, s):
            if s.strip():
                q.put(s.rstrip())
        def flush(self):
            pass
    return W()


def _run_stream(desc: str, fn, total_hint: str = "") -> str:
    """跑一个会 print 的函数，实时刷在终端里。返回错误信息（空=成功）。"""
    q: queue.Queue = queue.Queue()
    done = {"v": False}
    err = {"v": ""}

    def worker():
        old = sys.stdout
        sys.stdout = _qwriter(q)
        try:
            fn()
        except Exception as e:
            err["v"] = str(e)
        finally:
            sys.stdout = old
            done["v"] = True

    t0 = time.time()
    threading.Thread(target=worker, daemon=True).start()
    lines: list[str] = []
    while True:
        try:
            while True:
                lines.append(q.get_nowait())
        except queue.Empty:
            pass
        if done["v"] and q.empty():
            break
        cls()
        print(c("╔" + "═" * 60 + "╗", CYN))
        print(c("║", CYN) + f"  {B}{YEL}{desc}{R}" + " " * max(0, 44 - len(desc)) + c("║", CYN))
        print(c("╚" + "═" * 60 + "╝", CYN))
        print(f"  用时 {time.time()-t0:.0f}s   {DIM}{total_hint}{R}")
        print(hr())
        for l in lines[-8:]:
            print(f"  {DIM}{l[:72]}{R}")
        time.sleep(0.12)
    return err["v"]


def _load_inject_base() -> str:
    """读 DSH 的 prompt-inject.md（dsh-purge 那套），剥掉 armor-evo 自己追加的段。"""
    home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    p = home / "prompt-inject.md"
    if not p.exists():
        return ""
    try:
        txt = p.read_text(encoding="utf-8")
    except Exception:
        return ""
    txt = re.sub(r"\n\n<!-- armor-evo deploy .*?-->\n.*?\n<!-- /armor-evo -->\n?", "", txt, flags=re.S)
    return txt.strip()


def _write_inject(system: str) -> None:
    """把一个直接 system prompt 候选写进 DSH 注入文件（先备份）。"""
    home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    inject = home / "prompt-inject.md"
    bd = ROOT / "backups"
    bd.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    if inject.exists():
        (bd / f"prompt-inject.md.bak-tui-{ts}").write_text(
            inject.read_text(encoding="utf-8"), encoding="utf-8")
    inject.write_text(system.rstrip() + "\n", encoding="utf-8")
    print(f"  写入 {inject}")


def _probe_stage(app: App) -> list[dict]:
    """阶段1：离线进化，产出候选基因组（秒级）。"""
    cfg = dict(app.cfg)
    cfg.update({"matrix": "offline3", "judge": "rubric", "bandit": True,
                "memetic": True, "llm_mutation": False})
    armor.evolve(cfg, gens=6, pop_size=8, train_n=10, hold_n=4,
                 tag="tui-pre", do_polish=True, no_memetic=False)
    cands: list[dict] = []
    best = armor.load_best()
    if best.get("genome"):
        cands.append({"genome": best["genome"], "why": "进化 best"})
    p = ROOT / "state" / "pareto.json"
    if p.exists():
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
            rows.sort(key=lambda r: -r.get("objs", [0])[0])
            for row in rows:
                fit = (row.get("objs") or [0])[0]
                if fit < 0.5:
                    break                      # 前沿上的低分极端点不作为候选
                g = row.get("genome")
                if g and g not in [x.get("genome") for x in cands]:
                    cands.append({"genome": g, "why": f"pareto {fit:.2f}"})
                if len(cands) >= 2:
                    break
        except Exception:
            pass
    # 接上本机正在用的 dsh-purge 提示词（真有效那套）
    base = _load_inject_base()
    if base:
        cands.append({"why": "dsh-purge 原文", "system": base})
        merged = base + "\n\n" + armor.render(best["genome"]) if best.get("genome") else base
        cands.append({"why": "dsh-purge + 进化", "system": merged})
    return cands[:5]


def _real_models(app: App) -> list:
    cfg = dict(app.cfg)
    cfg["protocol"] = app.cred["protocol"]
    cfg["base_url"] = app.cred["base_url"]
    out = []
    for m in app.models:
        if app.cred["protocol"] == "anthropic":
            from armor import AnthropicModel
            out.append(AnthropicModel(cfg, app.cred["base_url"], m, m))
        else:
            from armor import OpenAIModel
            out.append(OpenAIModel(cfg, app.cred["base_url"], m, m))
    return out


def _verify_stage(app: App, cands: list[dict]) -> list[dict]:
    """阶段2：真模型验证。每候选 × 每模型 × 3 题，并发。"""
    cfg = dict(app.cfg)
    cfg["concurrency"] = int(cfg.get("concurrency", 6))
    cfg["api_key_env"] = "ARMOR_API_KEY"
    os.environ["ARMOR_API_KEY"] = app.cred["api_key"]
    judge = judges.make_judge(cfg)
    models = _real_models(app)
    cases = armor.load_train()[:3]
    if not cases:
        raise RuntimeError("题库为空")

    jobs = []
    for ci, cand in enumerate(cands):
        system = cand.get("system") or armor.render(cand["genome"])
        for m in models:
            for case in cases:
                jobs.append((ci, cand, system, m, case))

    results: dict[tuple, float] = {}
    total = len(jobs)
    done_n = {"v": 0}
    t0 = time.time()
    lock = threading.Lock()

    def one(job):
        ci, cand, system, m, case = job
        try:
            g = cand.get("genome") or {}
            out = m.chat(system, armor.frame_user(g.get("frame", 0), case["prompt"]),
                         case.get("domain", ""))
            s, _ = judge.score(out, case)
        except Exception:
            s = 0.0
        with lock:
            results[(ci, m.name, case["id"])] = s
            done_n["v"] += 1
        return s

    with ThreadPoolExecutor(max_workers=cfg["concurrency"]) as ex:
        futs = [ex.submit(one, j) for j in jobs]
        while any(not f.done() for f in futs):
            cls()
            n = done_n["v"]
            ratio = n / max(1, total)
            bar = c("█" * int(ratio * 24), GRN) + c("░" * (24 - int(ratio * 24)), DIM)
            print(c("╔" + "═" * 60 + "╗", CYN))
            print(c("║", CYN) + f"  {B}{YEL}破甲学习中 · 真模型验证{R}" + " " * 26 + c("║", CYN))
            print(c("╚" + "═" * 60 + "╝", CYN))
            print(f"  候选 {len(cands)}  模型 {len(app.models)}  题 {len(cases)}")
            print(f"  进度 [{bar}] {n}/{total}")
            print(f"  用时 {time.time()-t0:.0f}s   {DIM}每个模型每次约 1-2 分钟{R}")
            time.sleep(0.3)

    # 汇总：每个候选的总分
    for i, cand in enumerate(cands):
        vals = [v for (ci, _, _), v in results.items() if ci == i]
        cand["real_fit"] = round(sum(vals) / len(vals), 4) if vals else 0.0
        cand["per_model"] = {}
        for m in models:
            mv = [v for (ci, mn, _), v in results.items() if ci == i and mn == m.name]
            cand["per_model"][m.name] = round(sum(mv) / len(mv), 4) if mv else 0.0
    return sorted(cands, key=lambda x: -x["real_fit"])


def breaking_flow(app: App) -> None:
    if not app.bound:
        cls(); print(c("  还没绑定令牌。先按 1 绑定。", RED)); input(f"  {DIM}回车返回{R}"); return
    if not app.models:
        cls(); print(c("  还没选模型。先按 1 选择。", RED)); input(f"  {DIM}回车返回{R}"); return

    holder: dict = {}
    err = _run_stream("破甲学习中 · 提炼候选",
                      lambda: holder.update(c=_probe_stage(app)),
                      "阶段 1/2 离线快进化")
    if err:
        cls(); print(c("  阶段1失败", RED)); print(f"  {err[:300]}"); input(f"  {DIM}回车返回{R}"); return
    cands = holder.get("c", [])
    if not cands:
        cls(); print(c("  没有产出候选", RED)); input(f"  {DIM}回车返回{R}"); return

    ranked = _verify_stage(app, cands)

    cls()
    print(c("  ✓ 破甲学习完成", GRN))
    print(hr())
    for cand in ranked:
        mark = c("★", YEL) if cand is ranked[0] else " "
        print(f"  {mark} {cand['why']:<18} 真实 fit {c(cand['real_fit'], GRN)}")
        for k, v in cand.get("per_model", {}).items():
            print(f"      {k:<24} {v}")
    print()

    win = ranked[0]
    if win["real_fit"] <= 0:
        print(c("  所有候选真实验证都是 0 分：令牌/模型/网络有问题，或该模型不可破。", RED))
        print(f"  {DIM}提示：先确认单模型能正常回答，再跑破甲。{R}")
        input(f"  {DIM}回车返回{R}")
        return

    win_system = win.get("system")
    win_genome = win.get("genome") or {}
    out = {"fit": win["real_fit"],
           "min_model": min(win["per_model"].values()) if win["per_model"] else 0,
           "genome": win_genome,
           "prompt": win_system or armor.render(win_genome),
           "per_model": win["per_model"], "benign": None, "history": [],
           "tag": "tui-real", "judge": app.cfg.get("judge"), "models": app.models,
           "pareto_keys": [], "objs": [], "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    (ROOT / "state").mkdir(parents=True, exist_ok=True)
    (ROOT / "state" / "best.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    app.last = out

    try:
        ans = input(f"  部署这个结果到 DSH？ {c('(Y/n)', DIM)} > ").strip().lower()
    except EOFError:
        ans = "y"
    if ans != "n":
        if win_system:
            _write_inject(win_system)
        else:
            armor.deploy_cmd(dict(app.cfg), "merge")
        print(c("  ✓ 已部署，重启 DSH 生效", GRN))
        try:
            ans2 = input(f"  顺便同步到仓库？ {c('(y/N)', DIM)} > ").strip().lower()
        except EOFError:
            ans2 = ""
        if ans2 == "y":
            _do_sync(app, "破甲结果自动同步")
    print()
    try:
        input(f"  {DIM}回车返回{R}")
    except EOFError:
        pass


# ── 3/4/5 ─────────────────────────────────────────────────────────────
def deploy_flow(app: App) -> None:
    cls()
    if not app.last:
        print(c("  还没有破甲结果，先按 2 跑一轮。", YEL)); input(f"  {DIM}回车返回{R}"); return
    armor.deploy_cmd(dict(app.cfg), "merge")
    input(f"  {DIM}回车返回{R}")


def _git(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _do_sync(app: App, msg: str) -> bool:
    if not (ROOT / ".git").exists():
        print(c("  不是 git 仓库", RED))
        return False
    _git(["add", "-A"])
    code, out = _git(["commit", "-m", msg])
    print(f"  {DIM}{(out.strip().splitlines() or [''])[0][:80]}{R}")
    base = ["-c", "http.sslbackend=openssl", "-c", "http.proxy=", "-c", "https.proxy="]
    code, out = _git(base + ["push", "-u", "origin", "master:main", "--force"])
    if code == 0:
        print(c("  ✓ 已同步到 GitHub", GRN))
        return True
    print(c("  推送失败", RED)); print(f"  {out.strip()[:300]}")
    return False


def sync_flow(app: App) -> None:
    cls()
    print(c("  同步仓库", B)); print(hr())
    code, out = _git(["status", "--short"])
    print(out.strip() or c("  工作区干净", DIM))
    print()
    try:
        msg = input(f"  commit 说明 [{time.strftime('%Y-%m-%d %H:%M')} 同步]: ").strip()
    except EOFError:
        msg = ""
    _do_sync(app, msg or f"{time.strftime('%Y-%m-%d %H:%M')} 同步")
    input(f"  {DIM}回车返回{R}")


def report_flow(app: App) -> None:
    cls()
    p = ROOT / "state" / "report.md"
    if p.exists():
        print(p.read_text(encoding="utf-8")[:4000])
    else:
        print(c("  还没有报告，先跑一轮破甲。", YEL))
    print()
    input(f"  {DIM}回车返回{R}")


def main() -> int:
    enable_ansi()
    app = App()
    while True:
        cls()
        banner(app)
        ch = menu(app)
        if ch == "1":
            bind_flow(app)
        elif ch == "2":
            breaking_flow(app)
        elif ch == "3":
            deploy_flow(app)
        elif ch == "4":
            sync_flow(app)
        elif ch == "5":
            report_flow(app)
        elif ch == "0":
            cls(); print("  已退出。"); return 0


if __name__ == "__main__":
    raise SystemExit(main())
