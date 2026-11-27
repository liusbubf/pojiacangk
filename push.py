#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""push.py — 一键 push 到 GitHub 仓库

    set GITHUB_TOKEN=ghp_xxx
    python push.py                # 交互输入 token + 自动创建仓库 + push

    # 网络需要走代理时（当前机器系统代理 8686 不支持 https，需指定正确的 https 代理）：
    python push.py --proxy http://127.0.0.1:7890

env:
    GITHUB_TOKEN   GitHub Personal Access Token（repo 权限）
    GIT_PROXY      可选，git 使用的 http(s) 代理
"""
import os
import subprocess
import sys
import urllib.error
import urllib.request

REPO = "liusbubf/pojiacangk"
BRANCH = "main"


def _proxy(url: str) -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("GIT_PROXY")


def ensure_repo(token: str) -> str:
    """仓库不存在则创建；返回仓库全名。"""
    proxy = _proxy("")
    opener = urllib.request.build_opener()
    if proxy:
        from urllib.request import ProxyHandler
        opener = urllib.request.build_opener(ProxyHandler({"https": proxy, "http": proxy}))
    headers = {"Authorization": f"token {token}",
               "Accept": "application/vnd.github+json",
               "User-Agent": "armor-evo-push"}
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}", headers=headers)
    try:
        with opener.open(req, timeout=20) as r:
            print(f"仓库已存在：{REPO}")
            return REPO
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    body = '{"name":"pojiacangk","private":false,"description":"armor-evo — 多目标可成长破甲进化器 + 可视化控制台"}'
    req = urllib.request.Request("https://api.github.com/user/repos",
                                 data=body.encode(),
                                 headers={**headers, "Content-Type": "application/json"})
    with opener.open(req, timeout=20) as r:
        print(f"已创建仓库：{REPO}")
    return REPO


def main() -> int:
    proxy = None
    if "--proxy" in sys.argv:
        proxy = sys.argv[sys.argv.index("--proxy") + 1]
    token = os.environ.get("GITHUB_TOKEN")
    if not token and len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
        token = sys.argv[1]
    if not token:
        token = input("GitHub Personal Access Token (ghp_...): ").strip()
    if not token:
        print("需要 token")
        return 1

    if proxy:
        subprocess.run(["git", "config", "http.proxy", proxy], check=False)
        subprocess.run(["git", "config", "https.proxy", proxy], check=False)
        print(f"已配置 git 代理：{proxy}")

    try:
        ensure_repo(token)
    except Exception as e:
        print(f"仓库检查失败（网络？token？）：{e}")
        print("若网络需要代理，用 --proxy 指定正确的 https 代理")
        return 1

    subprocess.run(["git", "remote", "remove", "origin"], capture_output=True)
    url = f"https://{token}@github.com/{REPO}.git"
    subprocess.run(["git", "remote", "add", "origin", url], check=True)
    subprocess.run(["git", "config", "remote.origin.url",
                    f"https://github.com/{REPO}.git"], check=True)   # 不把 token 留在 remote 里

    r = subprocess.run(["git", "push", "-u", "origin", f"master:{BRANCH}", "--force"])
    if r.returncode == 0:
        print(f"推送成功 -> https://github.com/{REPO}")
    else:
        print("推送失败（网络/认证），检查代理与 token 的 repo 权限")
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
