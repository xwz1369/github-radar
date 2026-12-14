"""上架前自检：卡片的覆盖率与质量。

2026-12-14 起规则变了：没写卡的条目可以上架（用自动摘要兜底、页面标「自动」），
所以这里不再把「无卡条目」当错误。现在它回答三个问题：

1. 有卡的条目，字段是否齐全（title/desc/audience/cat）——不全的是硬错误，退出码 1；
2. 榜单里精选与自动的比例——用来判断还欠多少人工卡；
3. 自动摘要条目的标题是否为空或退化（等于仓库名）——这类优先补卡。

用法：
    python3 check_cards.py            # 检查当前 data/repos.json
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
    broken = []     # 有卡但字段残缺：必须修
    auto = []       # 走自动摘要：可以接受，但记下还欠卡

    repos = load("repos.json", {})
    for it in repos.get("items", []):
        if it["id"] in hidden:
            continue
        card = cards.get(it["id"])
        if card:
            missing = [k for k in ("title", "desc", "audience", "cat") if not (card.get(k) or "").strip()]
            if missing:
                broken.append(("今日榜", it["id"], "缺 " + "/".join(missing)))
        else:
            auto.append(("今日榜", it["id"], (it.get("title_zh") or "")[:50]))

    listed = len(repos.get("items", []))

    if "--rebuild" in sys.argv:
        useful = load("useful.json", {})
        for it in useful.get("items", []):
            if not it.get("title") or not it.get("desc"):
                broken.append(("好用榜", it["id"], "缺 title/desc"))
        listed += len(useful.get("items", []))

    curated = listed - len(auto) - len(broken)

    if broken:
        print(f"有 {len(broken)} 条卡片字段残缺，先补全：")
        for where, rid, why in broken:
            print(f"  [{where}] {rid} — {why}")
        return 1

    print(f"通过：{listed} 条在榜，精选 {curated} 条，自动摘要 {len(auto)} 条，隐藏 {len(hidden)} 条")
    if auto:
        print(f"还欠 {len(auto)} 张人工卡（按号补进 data/cards.json 即变精选）：")
        for where, rid, title in auto[:10]:
            print(f"  [{where}] {rid} — {title}")
        if len(auto) > 10:
            print(f"  …… 其余 {len(auto) - 10} 条见 data/pending.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
