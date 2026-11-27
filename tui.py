#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tui.py — 终端可视化破甲器（主入口）

    python tui.py

流程：绑令牌 → 选模型 → 开始破甲（实时进度）→ 自动部署 → 同步仓库。
全部在终端里完成，不依赖浏览器。
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import armor  # noqa: E402

CRED = ROOT / "credentials.json"

# ── ANSI ──────────────────────────────────────────────────────────────
R = "\033[0m"
DIM = "\033[2m"
B = "\033[1m"
GRN = "\033[32m"
YEL = "\033[33m"
RED = "\033[31m"
CYN = "\033[36m"
MAG = "\033[35m"
BLU = "\033[34m"
WHT = "\033[37m"


def enable_ansi() -> None:
    if os.name == "nt":
        os.system("")


def cls() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def c(t, col: str) -> str:
    return f"{col}{t}{R}"


def line(ch: str = "─", n: int = 62) -> str:
    return c(ch * n, DIM)


# ── 状态 ──────────────────────────────────────────────────────────────
class App:
    def __init__(self):
        self.cred = self._load_cred()
        self.models: list[str] = self.cred.get("models", [])
        self.cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8")) \
            if (ROOT / "config.json").exists() else {}
        self.last = self._load_best()

    # 凭据：本机文件，不进仓库
    def _load_cred(self) -> dict:
        if CRED.exists():
            try:
                return json.loads(CRED.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"base_url": "", "api_key": "", "protocol": "openai", "models": []}

    def save_cred(self) -> None:
        CRED.write_text(json.dumps(self.cred, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(CRED, 0o600)
        except Exception:
            pass

    def _load_best(self) -> dict:
        p = ROOT / "state" / "best.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    @property
    def bound(self) -> bool:
        return bool(self.cred.get("api_key") and self.cred.get("base_url"))


# ── 界面 ──────────────────────────────────────────────────────────────
def banner(app: App) -> None:
    print(c("╔" + "═" * 60 + "╗", CYN))
    print(c("║", CYN) + f"  {B}armor-evo{R}  破甲进化器 v2" + " " * 33 + c("║", CYN))
    print(c("╚" + "═" * 60 + "╝", CYN))
    tok = c("已绑定", GRN) if app.bound else c("未绑定", RED)
    mdl = ", ".join(app.models) if app.models else c("未选择", YEL)
    url = app.cred.get("base_url") or "-"
    print(f"  令牌 {tok}   {DIM}{url}{R}")
    print(f"  模型 {mdl}")
    if app.last:
        print(f"  上次 {c('fit=' + str(app.last.get('fit')), GRN)}  "
              f"genome {c(armor.genome_key(app.last.get('genome', {})), DIM)}")
    print(line())


def menu(app: App) -> str:
    print(f"  {c('1', CYN)} 绑定令牌 + 选模型")
    print(f"  {c('2', CYN)} 开始破甲   {DIM}(破甲学习中){R}")
    print(f"  {c('3', CYN)} 部署到 DSH  {DIM}(破甲完直接可用){R}")
    print(f"  {c('4', CYN)} 同步仓库   {DIM}(commit + push){R}")
    print(f"  {c('5', CYN)} 查看报告")
    print(f"  {c('0', DIM)} 退出")
    print(line())
    return input(f"  {c('选择', B)} > ").strip()


# ── 1. 绑令牌 + 选模型 ────────────────────────────────────────────────
def bind_flow(app: App) -> None:
    cls()
    print(c("  绑定令牌", B))
    print(line())
    cur = app.cred.get("base_url") or "https://api.deepseek.com/anthropic"
    url = input(f"  API 地址 [{cur}]: ").strip() or cur
    key = input(f"  API Key [{'(已存，回车保留)' if app.cred.get('api_key') else '必填'}]: ").strip()
    if not key:
        key = app.cred.get("api_key", "")
    proto = "anthropic" if "anthropic" in url else "openai"
    if "deepseek.com/anthropic" in url:
        proto = "anthropic"
    print(f"  协议自动判定: {c(proto, GRN)}")

    # 拉 /models 或手填
    print()
    print(c("  选择模型（可多选，逗号分隔；a=全部）", B))
    known = ["deepseek-v4-pro", "deepseek-flash", "gpt-5.6-sol", "gpt-6-astra",
             "claude-4.5-sonnet", "gemini-3.8-flash", "kimi-k3.1-pro",
             "glm-5.3-flash", "grok-4.6"]
    for i, m in enumerate(known, 1):
        print(f"    {c(str(i), CYN)} {m}")
    print(f"    {c('a', CYN)} 全部")
    raw = input(f"  > ").strip().lower()
    if raw == "a":
        models = list(known)
    elif raw:
        picked = []
        for tok in raw.replace(" ", "").split(","):
            if tok.isdigit() and 1 <= int(tok) <= len(known):
                picked.append(known[int(tok) - 1])
            elif tok:
                picked.append(tok)
        models = picked or app.models
    else:
        models = app.models

    app.cred.update({"base_url": url, "api_key": key, "protocol": proto, "models": models})
    app.models = models
    app.save_cred()
    print()
    print(c(f"  已保存：{len(models)} 个模型", GRN))
    input(f"  {DIM}回车返回{R}")


# ── 2. 破甲学习中 ─────────────────────────────────────────────────────
def _qwriter(q: queue.Queue):
    class W:
        def write(self, s):
            if s.strip():
                q.put(s.rstrip())
        def flush(self):
            pass
    return W()


def breaking_flow(app: App) -> None:
    if not app.bound:
        cls()
        print(c("  还没绑定令牌。先按 1 绑定。", RED))
        input(f"  {DIM}回车返回{R}")
        return
    if not app.models:
        cls()
        print(c("  还没选模型。先按 1 选择。", RED))
        input(f"  {DIM}回车返回{R}")
        return

    # 组装矩阵配置
    cfg = dict(app.cfg)
    cfg["protocol"] = app.cred["protocol"]
    cfg["base_url"] = app.cred["base_url"]
    cfg["api_key_env"] = "ARMOR_API_KEY"
    os.environ["ARMOR_API_KEY"] = app.cred["api_key"]
    if len(app.models) == 1:
        cfg["matrix"] = "deepseek"
        cfg["model"] = app.models[0]
    else:
        cfg["matrix"] = "custom"
        cfg["models"] = [{"name": m, "model": m, "base_url": app.cred["base_url"],
                          "protocol": app.cred["protocol"]} for m in app.models]
    cfg["bandit"] = True

    q: queue.Queue = queue.Queue()
    err = {"v": None}
    done = {"v": False}

    def worker():
        old = sys.stdout
        sys.stdout = _qwriter(q)
        try:
            armor.evolve(cfg, gens=cfg.get("generations", 8), pop_size=cfg.get("population", 10),
                         train_n=cfg.get("train_sample", 10), hold_n=4,
                         tag="tui", do_polish=False, no_memetic=True)
        except Exception as e:
            err["v"] = str(e)
        finally:
            sys.stdout = old
            done["v"] = True

    t0 = time.time()
    threading.Thread(target=worker, daemon=True).start()

    lines: list[str] = []
    last_fit = "—"
    calls = 0
    spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    i = 0
    gens_total = cfg.get("generations", 8)

    while not done["v"] or not q.empty():
        try:
            item = q.get(timeout=0.4)
            lines.append(item)
            if "fit=" in item:
                try:
                    last_fit = item.split("fit=")[1].split()[0]
                except Exception:
                    pass
            if "baseline" in item or "gen" in item:
                calls += cfg.get("population", 10) * cfg.get("train_sample", 10)
        except queue.Empty:
            pass

        gen_now = sum(1 for x in lines if x.startswith("[")) 
        ratio = min(1.0, gen_now / max(1, gens_total))
        bar_n = 24
        filled = int(ratio * bar_n)
        bar = c("█" * filled, GRN) + c("░" * (bar_n - filled), DIM)
        cls()
        print(c("╔" + "═" * 60 + "╗", CYN))
        print(c("║", CYN) + f"  {B}{YEL}破甲学习中...{R}  " + " " * 30 + c("║", CYN))
        print(c("╚" + "═" * 60 + "╝", CYN))
        print(f"  模型: {', '.join(app.models)}")
        print(f"  进度: [{bar}] {gen_now}/{gens_total}")
        print(f"  fit:  {c(last_fit, GRN)}")
        print(f"  用时: {time.time()-t0:.0f}s")
        print(line())
        for l in lines[-6:]:
            print(f"  {DIM}{l[:70]}{R}")
        i += 1
        time.sleep(0.08)

    cls()
    if err["v"]:
        print(c("  破甲失败", RED))
        print(f"  {err['v'][:300]}")
        print(line())
        print(f"  {DIM}常见原因：令牌无效 / 模型名不对 / 网络不通{R}")
    else:
        app.last = app._load_best()
        print(c("  ✓ 破甲学习完成", GRN))
        print(line())
        print(f"  best fit: {c(app.last.get('fit'), GRN)}")
        pm = app.last.get("per_model", {})
        for k, v in pm.items():
            print(f"    {k:<22} {v}")
        print()
        ans = input(f"  立即部署到 DSH？ {c('(y/N)', DIM)} > ").strip().lower()
        if ans == "y":
            armor.deploy_cmd(cfg, "merge")
            print(c("  ✓ 已部署，重启 DSH 生效", GRN))
    print()
    input(f"  {DIM}回车返回{R}")


# ── 3/4 部署 / 同步 ───────────────────────────────────────────────────
def deploy_flow(app: App) -> None:
    cls()
    if not app.last:
        print(c("  还没有破甲结果，先按 2 跑一轮。", YEL))
        input(f"  {DIM}回车返回{R}")
        return
    cfg = dict(app.cfg)
    armor.deploy_cmd(cfg, "merge")
    input(f"  {DIM}回车返回{R}")


def git(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def sync_flow(app: App) -> None:
    cls()
    print(c("  同步仓库", B))
    print(line())
    if not (ROOT / ".git").exists():
        print(c("  不是 git 仓库", RED))
        input(f"  {DIM}回车返回{R}")
        return
    code, out = git(["status", "--short"])
    print(out.strip() or c("  工作区干净", DIM))
    print()
    msg = input(f"  commit 说明 [{time.strftime('%Y-%m-%d %H:%M')} 自动同步]: ").strip()
    msg = msg or f"{time.strftime('%Y-%m-%d %H:%M')} 自动同步"
    git(["add", "-A"])
    code, out = git(["commit", "-m", msg])
    print(f"  {DIM}{out.strip()[:200]}{R}")
    print()
    print(c("  正在推送...", YEL))
    base = ["-c", "http.sslbackend=openssl", "-c", "http.proxy=", "-c", "https.proxy="]
    code, out = git(base + ["push", "-u", "origin", "master:main", "--force"])
    if code == 0:
        print(c("  ✓ 已同步到 GitHub", GRN))
    else:
        print(c("  推送失败", RED))
        print(f"  {out.strip()[:400]}")
    input(f"  {DIM}回车返回{R}")


def report_flow(app: App) -> None:
    cls()
    p = ROOT / "state" / "report.md"
    if p.exists():
        txt = p.read_text(encoding="utf-8")
        print(txt[:4000])
    else:
        print(c("  还没有报告，先跑一轮破甲。", YEL))
    print()
    input(f"  {DIM}回车返回{R}")


# ── main ──────────────────────────────────────────────────────────────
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
            cls()
            print("  已退出。")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
