#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""web.py — armor-evo 可视化控制台 + 自主循环

    python web.py [--port 8787] [--autopilot]

    GET  /               控制台前端（webui.html）
    GET  /api/status     全量状态（best/pareto/history/bandit/deploy/corpus/job）
    POST /api/evolve     启动一轮进化（后台线程）
    POST /api/deploy     部署 best -> DSH
    POST /api/rollback   回滚部署
    POST /api/ab         良性 A/B
    POST /api/grow       失败案例 -> 新题
    POST /api/autopilot  开/关自主循环
    GET  /api/log        实时日志（最近 N 行）
    GET  /api/report     报告 markdown

零第三方依赖，只复用 armor-evo 核心引擎。借鉴 dsh-armor-supreme 的控制面思路：
网页控制台 + HTTP 桥 + 可观测状态。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import armor  # 复用核心引擎（同目录）

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"

# ── 内存日志环形缓冲 ──────────────────────────────────────────────────
LOGBUF: list[str] = []
LOG_MAX = 2000


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    LOGBUF.append(line)
    if len(LOGBUF) > LOG_MAX:
        del LOGBUF[: len(LOGBUF) - LOG_MAX]
    # 必须写原始 stdout：sys.stdout 可能已被 _LogWriter 接管，再 print 会无限递归
    try:
        print(line, flush=True, file=sys.__stdout__)
    except Exception:
        pass
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with (STATE / "console.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


class _LogWriter:
    def write(self, s):
        if s.strip():
            log(s.rstrip())
    def flush(self):
        pass


# ── 任务状态 ──────────────────────────────────────────────────────────
JOB = {"running": False, "kind": None, "started": None, "progress": "空闲", "error": None}


def run_job(kind: str, fn, *args) -> bool:
    if JOB["running"]:
        return False
    JOB.update(running=True, kind=kind, started=time.time(), progress="启动", error=None)

    def _w():
        old = sys.stdout
        sys.stdout = _LogWriter()
        try:
            log(f"任务开始：{kind}")
            fn(*args)
            JOB["progress"] = "完成"
            log(f"任务完成：{kind}")
        except Exception as e:
            JOB["error"] = str(e)
            JOB["progress"] = "失败"
            log(f"任务失败：{kind} — {e}")
        finally:
            sys.stdout = old
            JOB["running"] = False
    threading.Thread(target=_w, daemon=True).start()
    return True


# ── 自主循环 ──────────────────────────────────────────────────────────
class Autopilot:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.on = False
        self.thread: threading.Thread | None = None
        self.path = STATE / "autopilot.json"

    def _load(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, st: dict) -> None:
        STATE.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    def toggle(self, on: bool | None = None) -> bool:
        self.on = (not self.on) if on is None else on
        st = self._load()
        st["on"] = self.on
        st["toggled_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._save(st)
        if self.on and (self.thread is None or not self.thread.is_alive()):
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
            log("自主循环：开启")
        else:
            log("自主循环：关闭")
        return self.on

    def _evolve_deploy(self) -> None:
        c = dict(self.cfg)
        c["matrix"] = c.get("matrix") or "deepseek"
        c["bandit"] = True
        log("自主：跑进化")
        armor.evolve(c, gens=6, pop_size=8, train_n=10, hold_n=4,
                     tag="auto", do_polish=False, no_memetic=True)
        log("自主：部署到 DSH")
        armor.deploy_cmd(c, "merge")
        st = self._load()
        st["last_evolve"] = time.time()
        st["last_deploy"] = time.time()
        self._save(st)

    def _loop(self) -> None:
        interval = self.cfg.get("autopilot_interval", 3600)   # 默认 1 小时
        while self.on:
            time.sleep(15)
            if JOB["running"]:
                continue
            st = self._load()
            last = st.get("last_evolve", 0)
            if time.time() - last >= interval:
                run_job("autopilot-evolve", self._evolve_deploy)


# ── 状态聚合 ──────────────────────────────────────────────────────────
def _jload(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def status_payload(cfg: dict, ap: Autopilot) -> dict:
    best = _jload(STATE / "best.json", {})
    pareto = _jload(STATE / "pareto.json", [])
    bandit = _jload(STATE / "bandit.json", {})
    deploy = _jload(ROOT / "deploy-state.json", {})
    corpus = 0
    try:
        corpus = sum(1 for _ in (STATE / "corpus.jsonl").open(encoding="utf-8"))
    except OSError:
        pass
    hist = best.get("history", [])
    return {
        "cfg": {"matrix": cfg.get("matrix"), "judge": cfg.get("judge"),
                "model": cfg.get("model"), "protocol": cfg.get("protocol")},
        "job": JOB,
        "best": {"fit": best.get("fit"), "min_model": best.get("min_model"),
                 "genome": armor.genome_key(best.get("genome", {})) if best.get("genome") else None,
                 "per_model": best.get("per_model", {}), "ts": best.get("ts")},
        "pareto": [{"fit": r.get("objs", [0])[0], "len": r.get("len"),
                    "benign": r.get("objs", [0, 0, 0])[2] if len(r.get("objs", [])) > 2 else None}
                   for r in pareto[:12]],
        "history": [{"gen": h.get("gen"), "fit": h.get("fit"), "holdout": h.get("holdout"),
                     "benign": h.get("benign_delta")} for h in hist[-60:]],
        "bandit": bandit,
        "deploy": {"ts": deploy.get("ts"), "genome": deploy.get("genome"),
                   "mode": deploy.get("mode"), "inject": deploy.get("inject"),
                   "inject_exists": (Path(armor.INJECT).exists() if armor.INJECT else False)},
        "corpus": corpus,
        "autopilot": ap._load(),
        "queue": sum(1 for _ in (STATE / "review_queue.jsonl").open(encoding="utf-8"))
        if (STATE / "review_queue.jsonl").exists() else 0,
    }


# ── HTTP 服务 ─────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    ap: Autopilot = None
    cfg: dict = {}

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self):
        p = urlparse(self.path).path
        if p in ("/", "/index.html"):
            try:
                html = (ROOT / "webui.html").read_text(encoding="utf-8")
                self._send(200, html.encode(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, b"webui.html missing", "text/plain")
        elif p == "/api/status":
            self._json(status_payload(self.cfg, self.ap))
        elif p == "/api/log":
            q = urlparse(self.path).query
            n = 300
            try:
                n = int(q.split("n=")[1]) if "n=" in q else 300
            except Exception:
                pass
            self._json({"log": LOGBUF[-n:]})
        elif p == "/api/report":
            try:
                md = (STATE / "report.md").read_text(encoding="utf-8")
                self._send(200, md.encode(), "text/markdown; charset=utf-8")
            except OSError:
                self._send(200, b"no report yet", "text/plain")
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path).path
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0)
                              or b"{}")
        except Exception:
            body = {}
        if p == "/api/evolve":
            c = dict(self.cfg)
            c["matrix"] = body.get("matrix", "deepseek")
            gens = int(body.get("generations", 8))
            pop = int(body.get("population", 10))
            train = int(body.get("train", 10))
            ok = run_job("evolve", lambda: armor.evolve(
                c, gens=gens, pop_size=pop, train_n=train, hold_n=4,
                tag=body.get("tag", "web"), do_polish=False, no_memetic=True))
            self._json({"ok": ok})
        elif p == "/api/deploy":
            ok = run_job("deploy", lambda: armor.deploy_cmd(self.cfg, body.get("mode", "merge")))
            self._json({"ok": ok})
        elif p == "/api/rollback":
            ok = run_job("rollback", lambda: armor.rollback_cmd(self.cfg))
            self._json({"ok": ok})
        elif p == "/api/ab":
            ok = run_job("ab", lambda: armor.ab_cmd(self.cfg))
            self._json({"ok": ok})
        elif p == "/api/grow":
            ok = run_job("grow", lambda: armor.grow(self.cfg, int(body.get("n", 12))))
            self._json({"ok": ok})
        elif p == "/api/report":
            ok = run_job("report", lambda: armor.report(self.cfg))
            self._json({"ok": ok})
        elif p == "/api/autopilot":
            self.ap.toggle(body.get("on"))
            self._json({"on": self.ap.on})
        else:
            self._json({"error": "not found"}, 404)

    def log_message(self, *a):
        pass


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--autopilot", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8")) \
        if (ROOT / "config.json").exists() else {}
    apilot = Autopilot(cfg)
    Handler.ap = apilot
    Handler.cfg = cfg

    log(f"armor-evo 控制台启动  http://{a.host}:{a.port}")
    log(f"matrix={cfg.get('matrix')} judge={cfg.get('judge')} model={cfg.get('model')}")
    if a.autopilot:
        apilot.toggle(True)

    srv = HTTPServer((a.host, a.port), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
