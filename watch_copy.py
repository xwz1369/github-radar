"""查有没有人把本站整站搬走还抹掉署名。

用法：
  export GITHUB_TOKEN=...        # 也可以用 gh auth token
  python3 watch_copy.py

查两样东西：
1. 同名或被改名的同款仓库（github-radar / GitHub 雷达 / 好用榜）
2. 独特文案片段——这些句子是本站原创，出现在别人仓库里多半是搬运

它只调用 GitHub 搜索接口，不改动任何东西。结果只打印，判断交给人：
正常 fork 也会出现，需要看对方有没有保留 NOTICE 与 README 的出处段。
"""
import json
import os
import subprocess
import urllib.parse
import urllib.request

NEEDLES = [
    "过去 48 小时新建的仓库",
    "好用榜是我自己装过",
    "别再瞎逛 GitHub 了",
    "radar-origin:xwz1369/github-radar",
]
REPO_Q = ["github-radar", "GitHub 雷达", "radar 好用榜"]


def token() -> str:
    tk = os.environ.get("GITHUB_TOKEN")
    if tk:
        return tk
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except Exception:
        return ""


def api(path: str, tk: str):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "radar-watch"}
    if tk:
        headers["Authorization"] = "Bearer " + tk
    req = urllib.request.Request("https://api.github.com" + path, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def main() -> None:
    tk = token()
    if not tk:
        print("提示：没找到 GITHUB_TOKEN 也没检测到 gh 登录，搜索接口会限流。")

    print("== 同名或被改名的仓库 ==")
    for q in REPO_Q:
        try:
            d = api("/search/repositories?per_page=8&q=" + urllib.parse.quote(q), tk)
        except Exception as e:
            print("  查询失败 " + q + "：" + str(e))
            continue
        items = d.get("items", [])
        if not items:
            print("  " + q + "：没有结果")
        for it in items:
            desc = (it.get("description") or "")[:70]
            print("  {:<42} fork={} star={:>5}  {}".format(
                it["full_name"], int(bool(it.get("fork"))), it["stargazers_count"], desc))

    print("\n== 独特文案出现的位置 ==")
    for n in NEEDLES:
        q = '"' + n + '" in:file'
        try:
            d = api("/search/code?per_page=5&q=" + urllib.parse.quote(q), tk)
        except Exception as e:
            print("  「" + n + "」查询失败：" + str(e))
            continue
        hits = d.get("items", [])
        if not hits:
            print("  「" + n + "」没有出现在别人的仓库里")
        for it in hits:
            print("  「" + n + "」→ " + it["repository"]["full_name"] + "/" + it["path"])

    print("\n判断标准：出现同名仓库或同句文案时，先看对方是否保留 NOTICE 与 README 的出处段；"
          "保留了属于正常二次开发，抹掉才需要主张出处。")


if __name__ == "__main__":
    main()
