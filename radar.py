#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 雷达 · 采集与整理流水线

流程：抓过去 N 小时新建仓库 → 去噪（刷星/搬运/同质簇）→ 分类定级 → 合并中文整理卡 → 落盘 data/repos.json
只依赖标准库；GitHub API 无 token 时走匿名配额（搜索 10 次/分钟）。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import datetime as dt
from difflib import SequenceMatcher

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
API = "https://api.github.com"
UA = "github-radar/1.0 (+local)"

# 可选令牌：本地不设走匿名配额（搜索 10 次/分钟），CI 里用 actions 的 GITHUB_TOKEN
# 可以把配额提到 5000 次/小时，避免因为共用出口 IP 被限流。
TOKEN = (os.environ.get("RADAR_GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()


def gh_headers(accept: str = "application/vnd.github+json"):
    h = {"User-Agent": UA, "Accept": accept}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    return h

# —— 分类词表：命中即归类，顺序即优先级 ——
CATEGORY_RULES = [
    # 顺序即优先级：先匹配到的赢，所以具体的排前面，宽泛的排后面
    ("安全与逆向", ["reverse", "malware", "exploit", "drm", "rootkit", "pentest", "frida", "physmem", "bypass", "wmadecrypt", "anti-cheat"]),
    ("游戏与模拟", ["game", "emulator", "emulation", "playstation", "ps2", "psp", "nintendo", "pokemon", "rom", "save editor", "wine"]),
    ("硬件与嵌入式", ["esp32", "esp8266", "arduino", "raspberry pi", "firmware", "embedded", "mcu", "stm32", "iot", "uart", "jtag", "sensor"]),
    ("AI 与模型", ["llm", "gpt", "gemini", "claude", "agent", "mcp", "prompt", "diffusion", "model", "ai-", "tts", "rag", "inference", "openai"]),
    ("系统与美化", ["ios", "macos", "windows", "linux", "desktop", "theme", "widget", "wallpaper", "sandbox", "jailbreak", "tweak", "driver", "kernel", "ipad"]),
    ("图形与影像", ["blender", "webgl", "three", "shader", "render", "graphics", "image", "video", "3d", "canvas", "animation", "hlsl", "texture", "bc7", "dds"]),
    ("开发工具", ["cli", "compiler", "language", "runtime", "framework", "sdk", "debug", "editor", "ide", "linter", "build", "package", "vscode", "git", "json", "encoder", "decoder", "serializ"]),
    ("效率与自动化", ["sync", "clipboard", "automation", "workflow", "bot", "scraper", "monitor", "backup", "note", "todo", "calendar", "search", "browser-extension", "browser"]),
    ("数据与金融", ["crypto", "token", "solana", "ethereum", "trading", "finance", "dataset", "analytics", "chart", "defi", "wallet", "yield"]),
    ("办公小工具", ["pdf", "office", "excel", "word", "markdown", "convert", "file", "compress", "merge", "reader", "screenshot"]),
    ("学习与资料", ["awesome", "tutorial", "course", "book", "notes", "guide", "paper", "cheatsheet", "learn", "research"]),
]

# —— 噪声词表：这些仓库不进「今日新增」主列表 ——
NOISE_PATTERNS = [
    r"\bcheat\b", r"\bhack(ed|ing)?\b", r"mod menu", r"follow bot", r"\bcrack(ed)?\b",
    r"\bkeygen\b", r"free download", r"latest version", r"serial key", r"torrent",
    r"download (the )?latest", r"generator 20\d\d", r"boost ?speed 20\d\d",
]

DIFF_EASY = "直接下载使用"
DIFF_MID = "需要简单配置"
DIFF_HARD = "需要开发环境"


def http_json(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers=gh_headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def scrape_meta(repo_id: str):
    """不走 API 配额：从仓库页面的内嵌 JSON 读 star/fork。失败返回 None。"""
    req = urllib.request.Request(
        "https://github.com/" + repo_id,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=8) as r:
        h = r.read().decode("utf-8", "replace")
    def pick(k):
        m = re.search(r'"%s":(\d+)' % k, h)
        return int(m.group(1)) if m else None
    star, fork = pick("stargazerCount"), pick("forksCount")
    if star is None:
        return None
    return {"star": star, "forks": fork, "lang": "", "license": "", "pushed_at": "",
            "url": "https://github.com/" + repo_id}


def search_new(hours: int = 48, min_stars: int = 15, per_page: int = 100):
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%d")
    q = f"created:>{since} stars:>{min_stars}"
    url = f"{API}/search/repositories?q={urllib.parse.quote(q)}&sort=stars&order=desc&per_page={per_page}"
    data = http_json(url)
    return data.get("items", [])


def norm(repo):
    lic = (repo.get("license") or {}).get("spdx_id") or ""
    return {
        "id": repo["full_name"],
        "owner": (repo.get("owner") or {}).get("login", ""),
        "name": repo["name"],
        "url": repo["html_url"],
        "desc_en": (repo.get("description") or "").strip(),
        "star": repo.get("stargazers_count", 0),
        "forks": repo.get("forks_count", 0),
        "lang": repo.get("language") or "",
        "topics": repo.get("topics") or [],
        "created_at": repo.get("created_at", ""),
        "pushed_at": repo.get("pushed_at", ""),
        "homepage": repo.get("homepage") or "",
        "license": lic,
        "issues": repo.get("open_issues_count", 0),
        "archived": bool(repo.get("archived")),
    }


def is_noise(item):
    blob = (item["id"] + " " + item["desc_en"]).lower()
    for p in NOISE_PATTERNS:
        if re.search(p, blob):
            return True
    # 空描述 + 无语言 + 高 star：典型刷星壳
    if not item["desc_en"] and not item["lang"] and item["star"] >= 30:
        return True
    return False


# 中文描述单独一套词表：不少仓库只写中文，用英文词表永远归不了类
CN_RULES = [
    ("游戏与模拟", ["游戏", "模拟器", "重制", "汉化", "存档", "联机"]),
    ("安全与逆向", ["逆向", "破解", "脱壳", "注入", "抓包", "越权", "木马", "免杀"]),
    ("硬件与嵌入式", ["单片机", "开发板", "传感器", "固件", "嵌入式", "树莓派"]),
    ("系统与美化", ["电池", "美化", "桌面", "主题", "清理", "遥测", "开机启动"]),
    ("数据与金融", ["数据", "地图", "统计", "行情", "量化"]),
    ("办公小工具", ["文档", "表格", "转换", "合并", "压缩", "扫描件"]),
    ("学习与资料", ["教程", "笔记", "资料", "论文", "课程"]),
    ("效率与自动化", ["整理", "刮削", "自动化", "监控", "同步", "批处理"]),
]


def classify(item):
    blob = " ".join([item["name"], item.get("desc_en", ""), item.get("desc_zh", ""),
                     " ".join(item["topics"]), item["lang"]]).lower()
    for cat, keys in CATEGORY_RULES:
        if any(k in blob for k in keys):
            return cat
    for cat, keys in CN_RULES:
        if any(k in blob for k in keys):
            return cat
    # 英文词表、中文词表都没命中，再区分「真的没法归」和「压根没信息」
    if not item.get("desc_en") and not item.get("desc_zh") and not item["topics"]:
        return "信息不足"
    return "其他"


def difficulty(item):
    lang = item["lang"]
    blob = (item["desc_en"] + " " + " ".join(item["topics"])).lower()
    if lang in ("JavaScript", "TypeScript", "HTML", "CSS") and any(k in blob for k in ("web", "browser", "extension", "webapp")):
        return DIFF_EASY
    if lang in ("Python", "Go", "Rust", "C", "C++", "Swift", "Kotlin", "Java", "Solidity"):
        if any(k in blob for k in ("cli", "framework", "runtime", "compiler", "sdk", "library", "fork", "kernel")):
            return DIFF_HARD
        return DIFF_MID
    return DIFF_MID


def cluster(items):
    """同质簇：描述高度相似（同模板批量刷星），只保留 star 最高的那条。"""
    kept, clusters = [], []
    for it in sorted(items, key=lambda x: -x["star"]):
        d = re.sub(r"[^a-z ]", "", it["desc_en"].lower())[:160]
        hit = None
        for k in kept:
            kd = re.sub(r"[^a-z ]", "", k["desc_en"].lower())[:160]
            if d and kd and SequenceMatcher(None, d, kd).ratio() > 0.72:
                hit = k
                break
        if hit:
            hit.setdefault("siblings", []).append(it["id"])
            clusters.append(it["id"])
        else:
            kept.append(it)
    return kept


STATUS = os.path.join(DATA, "status.json")


def status_read():
    try:
        with open(STATUS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def status_write(**kw):
    st = status_read()
    st.update(kw)
    st["updated_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    os.makedirs(DATA, exist_ok=True)
    with open(STATUS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(STATUS + ".tmp", STATUS)
    return st


def write_pending(pending):
    """待整理清单：这些条目暂时不上榜，等写好中文卡再进。"""
    path = os.path.join(DATA, "pending.md")
    if not pending:
        if os.path.exists(path):
            os.remove(path)
        return []
    lines = ["# 待整理（暂未上架）", "",
             f"共 {len(pending)} 条。补进 data/cards.json 后重新构建即可上架。", ""]
    for it in sorted(pending, key=lambda x: -(x.get("star") or 0)):
        lines.append(f"- [ ] `{it['id']}` ★{it.get('star') or 0} — {(it.get('desc_en') or '（无描述）')[:90]}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return [it["id"] for it in pending]


def build(hours=48, min_stars=15):
    status_write(last_attempt=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    raw = search_new(hours=hours, min_stars=min_stars)
    items = [norm(r) for r in raw]
    total_raw = len(items)

    manual = load_cards()
    hidden = set(manual.get("_hidden", []))
    noise = [dict(i, why="噪声/黑名单") for i in items if is_noise(i) or i["id"] in hidden]
    clean = [i for i in items if not is_noise(i) and i["id"] not in hidden]
    clean = cluster(clean)
    for it in clean:
        card0 = manual.get(it["id"], {})
        it["category"] = card0.get("cat") or classify(it)
        it["difficulty"] = difficulty(it)
        card = manual.get(it["id"], {})
        it["title_zh"] = card.get("title", "")
        it["desc_zh"] = card.get("desc", "")
        it["audience"] = card.get("audience", "")
        it["curated"] = bool(card)
        it["updated"] = (it["pushed_at"] or it["created_at"])[:10]

    # 没写中文卡的条目不上榜。
    # 以前的做法是照旧入榜、卡片上挂一个「未整理·原描述」，等于把没做完的活展示给读者，
    # 而且每天新抓的条目都会漏过来。现在一律先在 data/pending.md 里排队，整理完才上架。
    pending = [it for it in clean if not it["curated"]]
    clean = [it for it in clean if it["curated"]]

    for it in clean:
        it["nodesc"] = bool(not it["desc_en"] and not it.get("desc_zh")
                            and not it["topics"] and not it.get("curated"))

    apply_history(clean)
    clean.sort(key=lambda x: -x["star"])
    payload = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "date": dt.date.today().isoformat(),
        "window_hours": hours,
        "counts": {
            "fetched": total_raw,
            "listed": len(clean),
            "filtered": total_raw - len(clean),
            "curated": sum(1 for i in clean if i["curated"]),
            "pending_cards": len(pending),
        },
        "items": clean,
        "filtered_items": noise[:12],
    }
    write_pending(pending)
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "repos.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    due = False
    try:
        upd = json.load(open(USEFUL, encoding="utf-8")).get("updated_at", "")
        due = (dt.date.today() - dt.date.fromisoformat(upd[:10])).days >= 365
    except Exception:
        due = False
    status_write(ok=True, error="", last_success=payload["generated_at"],
                 counts=payload["counts"], useful_due=due)
    return payload


USEFUL = os.path.join(DATA, "useful.json")
USEFUL_CACHE = os.path.join(DATA, "useful_cache.json")


def _one_meta(it):
    """单个仓库的元数据：先扒仓库页，失败再走 API。任何异常都当拿不到。"""
    try:
        got = scrape_meta(it["id"])
    except Exception:
        got = None
    if got is None:
        try:
            r = http_json(f"{API}/repos/{it['id']}", timeout=10)
            got = {
                "star": r.get("stargazers_count"),
                "forks": r.get("forks_count"),
                "lang": r.get("language") or "",
                "license": (r.get("license") or {}).get("spdx_id") or "",
                "pushed_at": r.get("pushed_at", ""),
                "url": r.get("html_url"),
            }
        except Exception:
            return None
    return got


def refresh_useful(budget=45):
    """好用榜的 star 现拉现用：拉不到就沿用上次缓存，首次拉不到就不显示数字。

    原来是一个个串行拉，31 个仓库每个最坏 25 秒，点一次「刷新」能把请求线程挂十几分钟。
    现在 8 路并发 + 总预算 60 秒：没轮到的直接沿用上次缓存，不阻塞页面。
    """
    if not os.path.exists(USEFUL):
        return {}
    with open(USEFUL, encoding="utf-8") as f:
        doc = json.load(f)
    src = doc.get("items", [])
    cache = {}
    if os.path.exists(USEFUL_CACHE):
        with open(USEFUL_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    fails = 0
    from concurrent.futures import ThreadPoolExecutor, wait
    # 不能用 with：它的退出会 shutdown(wait=True)，把「总预算」重新变成「等最慢的那个线程」
    ex = ThreadPoolExecutor(max_workers=8)
    try:
        futs = {ex.submit(_one_meta, it): it for it in src}
        done, pending = wait(futs, timeout=budget)
        for f in done:
            got = f.result() if not f.exception() else None
            if got:
                cache[futs[f]["id"]] = got
            else:
                fails += 1
        for f in pending:
            f.cancel()
            fails += 1
    finally:
        ex.shutdown(wait=False)
    cache["_fetched_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    cache["_fails"] = fails
    os.makedirs(DATA, exist_ok=True)
    with open(USEFUL_CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    return cache


def load_useful():
    if not os.path.exists(USEFUL):
        return {"items": [], "fetched_at": None}
    with open(USEFUL, encoding="utf-8") as f:
        doc = json.load(f)
    src = doc.get("items", [])
    cache = {}
    if os.path.exists(USEFUL_CACHE):
        with open(USEFUL_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    out = []
    for it in src:
        c = cache.get(it["id"], {})
        row = dict(it)
        row["star"] = c.get("star")
        row["forks"] = c.get("forks")
        row["lang"] = c.get("lang", "")
        row["license"] = c.get("license", "")
        row["updated"] = (c.get("pushed_at") or it.get("pushed") or "")[:10]
        row["url"] = c.get("url") or f"https://github.com/{it['id']}"
        row["curated"] = True
        row["difficulty"] = "长期可用"
        out.append(row)
    out.sort(key=lambda x: (x["star"] is None, -(x["star"] or 0)))
    return {"items": out, "fetched_at": cache.get("_fetched_at"), "fails": cache.get("_fails", 0),
            "year": doc.get("year"), "updated_at": doc.get("updated_at", ""),
            "policy": doc.get("policy", "")}


HIST = os.path.join(DATA, "history")


def _snap_path(day):
    return os.path.join(HIST, f"{day}.json")


def apply_history(items):
    """今天的 star - 上次快照的 star = 涨了多少。没有历史就留空，不编。"""
    os.makedirs(HIST, exist_ok=True)
    today = dt.date.today().isoformat()
    prev = None
    snaps = sorted(f[:-5] for f in os.listdir(HIST) if f.endswith(".json") and f[:-5] != today)
    if snaps:
        with open(_snap_path(snaps[-1]), encoding="utf-8") as f:
            prev = json.load(f)
    for it in items:
        if prev and it["id"] in prev:
            it["star_delta"] = max(it["star"] - prev[it["id"]], 0)
        else:
            it["star_delta"] = None
    with open(_snap_path(today), "w", encoding="utf-8") as f:
        json.dump({i["id"]: i["star"] for i in items}, f, ensure_ascii=False)


def load_cards():
    p = os.path.join(DATA, "cards.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    return {k: v for k, v in d.items() if not k.startswith("_")} | {"_hidden": d.get("_hidden", [])}


if __name__ == "__main__":
    import sys
    hours = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    try:
        p = build(hours=hours)
    except Exception as e:
        status_write(ok=False, error=f"{type(e).__name__}: {e}"[:200])
        print(f"[radar] 采集失败：{type(e).__name__}: {e}")
        raise SystemExit(1)
    c = p["counts"]
    print(f"[radar] 抓取 {c['fetched']} → 上架 {c['listed']}（过滤 {c['filtered']}，"
          f"整理卡 {c['curated']}，待整理 {c.get('pending_cards', 0)}）")
    if c.get('pending_cards'):
        print(f"[radar] 有 {c['pending_cards']} 条没写中文卡，已排队到 data/pending.md，暂不上架")
    for it in p["items"][:12]:
        print(f"  {it['star']:>5}★ {it['category']:<7} {it['id']}")
