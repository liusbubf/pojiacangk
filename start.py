#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""start.py — 一键启动 armor-evo 可视化控制台 + 自主循环

    python start.py                 # 启动 + 自动打开浏览器
    python start.py --autopilot     # 启动 + 直接开启自主循环
    python start.py --no-browser    # 只启动服务，不开浏览器
    python start.py --port 9000     # 指定端口
"""
import json
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import web  # noqa: E402

ROOT = Path(__file__).resolve().parent
PORT = 8787


def main() -> int:
    args = sys.argv[1:]
    port = PORT
    if "--port" in args:
        port = int(args[args.index("--port") + 1])
    autopilot = "--autopilot" in args
    no_browser = "--no-browser" in args

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8")) \
        if (ROOT / "config.json").exists() else {}
    apilot = web.Autopilot(cfg)
    web.Handler.ap = apilot
    web.Handler.cfg = cfg

    web.log(f"armor-evo 一键启动  http://127.0.0.1:{port}")
    web.log(f"matrix={cfg.get('matrix')}  judge={cfg.get('judge')}  model={cfg.get('model')}")
    if autopilot:
        apilot.toggle(True)

    if not no_browser:
        threading.Thread(
            target=lambda: (time.sleep(1.5), webbrowser.open(f"http://127.0.0.1:{port}")),
            daemon=True).start()

    srv = web.HTTPServer(("127.0.0.1", port), web.Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
