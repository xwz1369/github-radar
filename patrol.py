#!/usr/bin/env python3
"""每周巡检线上榜单：把已经上线的条目再按可疑规则过一遍。

radar.py 负责「进榜前」拦，这里负责「已经进榜」的兜底——假仓库会改描述、
换模板重发，入榜时的规则未必还认得它。数据源直接用线上页面内嵌的那份 JSON，
看的就是用户真正打开时看到的内容。

输出 data/patrol-report.md，并在标准输出打印 `SUSPECTS=<n>`，供 workflow 判断要不要开 issue。
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta

import radar

SITE = "https://xwz1369.github.io/github-radar/"
CST = timezone(timedelta(hours=8))
README_BUDGET = 30   # 每周只抽这么多条 README，避免 raw.githubusercontent 限流


def fetch_live_items(timeout: int = 40):
    """线上页把整份数据塞在脚本里，取 "items": [ ... ] 这段解析。"""
    req = urllib.request.Request(SITE, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", "replace")
    idx = html.find('"items":')
    if idx < 0:
        raise SystemExit("线上页里找不到 items，页面结构可能变了")
    start = html.index("[", idx)
    items, _ = json.JSONDecoder().raw_decode(html[start:])
    return items


def rank(item):
    """可疑程度：分数越高越该抽 README。和 radar._suspect_rank 保持一致的口径。"""
    desc_hit = 2 if radar.SOFTWARE_PAGE_HINT.search(item.get("desc_en") or "") else 0
    hp = item.get("homepage") or ""
    hp_hit = 2 if re.search(r"^https?://" + re.escape(item["owner"]) + r"\.github\.io/", hp, re.I) else 0
    fork_odd = 1 if (item.get("star") or 0) >= 100 and (item.get("forks") or 0) <= 1 else 0
    empty = 2 if (item.get("size") or 0) == 0 and (item.get("star") or 0) >= 50 else 0
    return max(desc_hit, hp_hit, fork_odd, empty)


def cheap_signals(item):
    """不花网络请求就能看出来的问题，直接写进报告。"""
    out = []
    if (item.get("size") or 0) == 0 and (item.get("star") or 0) >= 50:
        out.append("空仓库（size=0）却有过百星")
    if radar.REDIRECT_HOMEPAGE.search(item.get("homepage") or ""):
        out.append("主页是跳板短链")
    if radar.PROMO_HINT.search(item.get("desc_en") or ""):
        out.append("描述带推广/擦边话术")
    if (item.get("star") or 0) >= 100 and (item.get("forks") or 0) <= 1:
        out.append(f"{item.get('star')}★ 但 fork 只有 {item.get('forks') or 0}")
    if radar.star_velocity(item) >= 300 and (item.get("size") or 0) < 200:
        out.append(f"涨星异常（{radar.star_velocity(item):.0f}★/天）")
    return out


def main() -> int:
    items = fetch_live_items()
    print(f"[patrol] 线上条目 {len(items)}")

    rows = []
    for it in items:
        sig = cheap_signals(it)
        if sig:
            rows.append({"id": it["id"], "star": it.get("star"), "fork": it.get("forks"),
                         "size": it.get("size"), "signals": sig, "readme": ""})

    ranked = sorted(items, key=lambda it: (-rank(it), -(it.get("star") or 0)))
    checked = 0
    for it in ranked:
        if checked >= README_BUDGET or rank(it) == 0:
            break
        verdict = radar.software_page_verdict({"id": it["id"]})
        checked += 1
        time.sleep(0.3)
        if verdict:
            hit = next((r for r in rows if r["id"] == it["id"]), None)
            if hit is None:
                hit = {"id": it["id"], "star": it.get("star"), "fork": it.get("forks"),
                       "size": it.get("size"), "signals": [], "readme": ""}
                rows.append(hit)
            hit["readme"] = verdict

    suspects = [r for r in rows if r["readme"] or len(r["signals"]) >= 2]
    weak = [r for r in rows if r not in suspects]

    now = datetime.now(CST).strftime("%Y-%m-%d %H:%M")
    lines = [f"# 榜单巡检报告 {now}（北京时间）", "",
             f"- 线上条目：{len(items)}",
             f"- 抽了 README 的条目：{checked}",
             f"- 确认有问题：{len(suspects)}",
             f"- 只有轻微信号、需要人看一眼：{len(weak)}", ""]
    if suspects:
        lines += ["## 确认有问题（该下架）", "", "| 仓库 | 星 | fork | 体积KB | 判定 |", "|---|---|---|---|---|"]
        for r in suspects:
            why = r["readme"] or "；".join(r["signals"])
            lines.append(f"| {r['id']} | {r['star']} | {r['fork']} | {r['size']} | {why} |")
        lines.append("")
    if weak:
        lines += ["## 轻微信号", "", "| 仓库 | 星 | fork | 信号 |", "|---|---|---|---|"]
        for r in weak:
            lines.append(f"| {r['id']} | {r['star']} | {r['fork']} | {'；'.join(r['signals'])} |")
        lines.append("")
    if not suspects and not weak:
        lines += ["本周没有发现可疑条目。", ""]

    report = "\n".join(lines)
    with open("data/patrol-report.md", "w", encoding="utf-8") as f:
        f.write(report)
    print(report)
    print(f"SUSPECTS={len(suspects)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
