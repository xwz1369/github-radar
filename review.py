#!/usr/bin/env python3
"""建议箱复审工具（每月 1 号用）。

用法：
  python3 review.py                 看全部待审建议（按时间正序，带重复归并）
  python3 review.py --all           连已处理的一起看
  python3 review.py --accept sg-... --note "已做：卡片加 Docker 标记"
  python3 review.py --reject sg-... --note "不做：需要后端装 Docker 检测服务"
  python3 review.py --done   sg-... --note "已随 v2 上线"
判定标准写在 REVIEW-POLICY.md，不在这里。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SUG = os.path.join(HERE, "data", "suggestions.json")
LOG = os.path.join(HERE, "data", "review-log.md")


def load():
    if not os.path.exists(SUG):
        return {"v": 1, "items": []}
    with open(SUG, encoding="utf-8") as f:
        return json.load(f)


def save(db):
    tmp = SUG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SUG)


def cats():
    """分类漂移体检：每月复审顺带跑一次，看新仓库有没有掉进「其他」/「信息不足」。"""
    path = os.path.join(HERE, "data", "repos.json")
    if not os.path.exists(path):
        print("还没有数据，先跑一次雷达。")
        return
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    items = d.get("items", [])
    ctx = {}
    for it in items:
        ctx.setdefault(it.get("category") or "其他", []).append(it["id"])
    total = len(items)
    print(f"共 {total} 条，分类分布：")
    for k, v in sorted(ctx.items(), key=lambda kv: -len(kv[1])):
        print(f"  {k:<12} {len(v):>3}  ({len(v) * 100 // max(total, 1)}%)")
    for key in ("其他", "信息不足"):
        ids = ctx.get(key) or []
        if ids:
            print(f"\n[{key}] {len(ids)} 条 —— 掉进这里说明词表该补了：")
            for i in ids:
                print(f"  - {i}")
    nodesc = [i["id"] for i in items if i.get("nodesc")]
    if nodesc:
        print(f"\n[无描述] {len(nodesc)} 条（不剔除，只在排序里靠后并标注）：")
        for i in nodesc:
            print(f"  - {i}")


def show(items):
    if not items:
        print("建议箱是空的。")
        return
    for i, it in enumerate(items, 1):
        flag = {"new": "待审", "accepted": "采纳", "rejected": "不采纳", "done": "已上线"}.get(it["status"], it["status"])
        print(f"[{i}] {it['id']}  {it['at'][:16]}  {it['page']}  {flag}")
        print(f"    {it['text']}")
        if it.get("note"):
            print(f"    备注：{it['note']}")
    print(f"\n共 {len(items)} 条；待审 {sum(1 for x in items if x['status'] == 'new')} 条。")


def mark(rid, status, note):
    db = load()
    for it in db["items"]:
        if it["id"] == rid:
            it["status"] = status
            it["note"] = note
            it["reviewed_at"] = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
            save(db)
            line = f"- {it['reviewed_at'][:10]} {rid} {status} — {note or '（无备注）'} | {it['text'][:60]}\n"
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(line)
            print(f"已标记 {rid} → {status}")
            return
    print("没找到这条建议", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--cats", action="store_true", help="看分类分布与掉进其他/信息不足的条目")
    for act in ("accept", "reject", "done"):
        ap.add_argument(f"--{act}", metavar="ID")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    if a.cats:
        cats()
    elif a.accept:
        mark(a.accept, "accepted", a.note)
    elif a.reject:
        mark(a.reject, "rejected", a.note)
    elif a.done:
        mark(a.done, "done", a.note)
    else:
        db = load()
        items = db["items"] if a.all else [x for x in db["items"] if x["status"] == "new"]
        show(items)
