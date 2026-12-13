"""上架前自检：有没有没写中文卡就混进榜的条目。

规矩只有一条——没写卡的条目不该出现在页面上。
所以这里把「榜单数据里有、cards.json 里没有」的逐个列出来，有就退出码 1。

用法：
    python3 check_cards.py            # 只检查当前 data/repos.json
    python3 check_cards.py --rebuild  # 连 data/useful.json 一起查
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")


def load(name, default):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main():
    cards = load("cards.json", {})
    hidden = set(cards.get("_hidden", []))
    bad = []

    repos = load("repos.json", {})
    for it in repos.get("items", []):
        if it["id"] in hidden:
            continue
        card = cards.get(it["id"])
        if not card or not card.get("title") or not card.get("desc"):
            bad.append(("今日榜", it["id"], (it.get("desc_en") or "")[:60]))
    listed = len(repos.get("items", []))

    if "--rebuild" in sys.argv:
        useful = load("useful.json", {})
        for it in useful.get("items", []):
            if not it.get("title") or not it.get("desc"):
                bad.append(("好用榜", it["id"], (it.get("desc") or "")[:60]))
        listed += len(useful.get("items", []))

    if not bad:
        print(f"通过：{listed} 条都有中文卡，隐藏 {len(hidden)} 条")
        return 0

    print(f"有 {len(bad)} 条没写卡却进了榜：")
    for where, rid, desc in bad:
        print(f"  [{where}] {rid} — {desc}")
    print("\n补进 data/cards.json 后重新构建；没补的会被 build 拦在 data/pending.md 里不上架。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
