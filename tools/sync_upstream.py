#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""监测上游 sosshal/gx-iptv 的脚本变动并同步到本仓库（忽略上游数据文件）。

同步范围：
  - 上游仓库根目录下所有 *.py 脚本 -> 本仓库根目录
  - 上游 .github/workflows/*.yml -> 本仓库 upstream-workflows/（不放进 .github/workflows 避免误触发上游任务）
忽略：channels.m3u、epg.xml、epg-past.xml、_perm_test.txt 等非脚本/数据文件。
"""
import datetime
import json
import os
import sys
import urllib.request

UPSTREAM = "sosshal/gx-iptv"
BRANCH = "main"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(ROOT, "UPSTREAM_VERSION")
UA = "gx-iptv-upstream-sync"


def api_get(url):
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def raw_get(sha, path):
    url = f"https://raw.githubusercontent.com/{UPSTREAM}/{sha}/{urllib.request.quote(path)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


def local_rel_for(item_path, item_name):
    if item_path == item_name:  # 根目录文件
        return item_name
    return os.path.join("upstream-workflows", item_name)


def write_summary(text):
    print(text)
    sp = os.environ.get("GITHUB_STEP_SUMMARY")
    if sp:
        with open(sp, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def main():
    repo_root = ROOT
    os.chdir(repo_root)

    commit = api_get(f"https://api.github.com/repos/{UPSTREAM}/commits/{BRANCH}")
    sha = commit["sha"]
    sha_short = sha[:7]
    commit_msg = commit["commit"]["message"].splitlines()[0]

    prev_sha = None
    if os.path.exists(STATE_FILE):
        try:
            prev_sha = json.load(open(STATE_FILE, encoding="utf-8")).get("sha")
        except Exception:
            prev_sha = None

    # 拉取上游根目录树与 workflows 目录树（按 commit sha 固定，保证一致性）
    root_tree = api_get(f"https://api.github.com/repos/{UPSTREAM}/git/trees/{sha}")["tree"]
    upstream_py = {it["path"] for it in root_tree if it.get("type") == "blob" and it["path"].endswith(".py")}

    upstream_wf = {}
    wf_tree = api_get(f"https://api.github.com/repos/{UPSTREAM}/git/trees/{sha}:.github/workflows")["tree"]
    for it in wf_tree:
        if it.get("type") == "blob" and it["path"].endswith((".yml", ".yaml")):
            upstream_wf[it["path"]] = f".github/workflows/{it['path']}"

    # 若 sha 未变且所有本地预期文件均存在，直接跳过下载
    expected_files = [local_rel_for(p, p) for p in upstream_py] + \
                     [local_rel_for(p, n) for n, p in upstream_wf.items()]
    missing = [f for f in expected_files if not os.path.exists(os.path.join(repo_root, f))]
    if sha == prev_sha and not missing:
        write_summary(f"上游无变动：当前上游 {sha_short}（{commit_msg}），与本地记录一致，跳过同步。")
        return 0

    changed = []
    added = []
    for name in sorted(upstream_py):
        rel = name
        content = raw_get(sha, name)
        local = os.path.join(repo_root, rel)
        if not os.path.exists(local):
            added.append(rel)
            with open(local, "wb") as f:
                f.write(content)
        elif open(local, "rb").read() != content:
            changed.append(rel)
            with open(local, "wb") as f:
                f.write(content)

    os.makedirs(os.path.join(repo_root, "upstream-workflows"), exist_ok=True)
    for wf_name, upstream_rel in sorted(upstream_wf.items()):
        rel = os.path.join("upstream-workflows", wf_name)
        content = raw_get(sha, upstream_rel)
        local = os.path.join(repo_root, rel)
        if not os.path.exists(local):
            added.append(rel)
            with open(local, "wb") as f:
                f.write(content)
        elif open(local, "rb").read() != content:
            changed.append(rel)
            with open(local, "wb") as f:
                f.write(content)

    # 清理上游已删除的根目录 .py（仅限已知是同步产物的 .py，不动我们自己的工具脚本）
    # 我们自己的 .py 都放在子目录 tools/、app_runner/，根目录不应有其他本地 .py
    removed = []
    for fname in os.listdir(repo_root):
        if fname.endswith(".py") and fname not in upstream_py and os.path.isfile(fname):
            os.remove(os.path.join(repo_root, fname))
            removed.append(fname)

    synced_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with open(STATE_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"sha": sha, "synced_at": synced_at}, f, ensure_ascii=False, indent=2)
        f.write("\n")

    lines = [
        f"### 上游同步检查 ({sha_short})",
        f"- 上游最新提交：{commit_msg}",
        f"- 上次记录提交：{(prev_sha or '无')[:7]}",
        f"- 新增文件：{', '.join(added) or '无'}",
        f"- 修改文件：{', '.join(changed) or '无'}",
        f"- 移除文件：{', '.join(removed) or '无'}",
        f"- 文件内容实际变化：{'有（git diff 将确认）' if (added or changed or removed) else '仅版本记录更新/无'}",
    ]
    write_summary("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
