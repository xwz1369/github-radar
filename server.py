#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 雷达 · 站点服务（仅标准库）

GET  /                      前端
GET  /api/feed             今日新增（q / cat / sort=star|new|useful）
GET  /api/useful           好用榜（q / cat / sort=star|useful）
GET  /api/repo?id=         详情（两个榜都查）
GET  /api/readme?id=       README（磁盘缓存）
POST /api/vote             有用/无用投票 {"id":"owner/name","dir":1|-1}
POST /api/refresh          重新采集
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import re
import threading
import urllib.error
import urllib.request
import http.server
import socketserver
import subprocess
import urllib.parse
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
WEB = os.path.join(ROOT, "web")
CACHE = os.path.join(DATA, "readme")
VOTES = os.path.join(DATA, "votes.json")
PORT = int(os.environ.get("RADAR_PORT", "8848"))

_lock = threading.Lock()
_vote_lock = threading.Lock()

SYNONYM = {
    "pdf": ["pdf"], "剪贴板": ["clipboard", "剪贴板"], "翻译": ["translat", "翻译"],
    "桌面": ["desktop", "桌面"], "美化": ["theme", "widget", "美化", "外观"],
    "语音": ["tts", "voice", "语音"], "视频": ["video", "视频"], "写作": ["writ", "写作", "note"],
    "监控": ["monitor", "监控"], "下载": ["download", "下载"], "游戏": ["game", "游戏"],
    "越狱": ["jailbreak", "sandbox", "越狱"], "代理": ["proxy", "代理"], "模型": ["model", "模型", "llm"],
    "图片": ["image", "photo", "图片"], "备份": ["backup", "备份"], "搜索": ["search", "搜索"],
    "笔记": ["note", "笔记", "logseq", "obsidian"], "相册": ["photo", "相册", "immich"],
}

# 整句口语：分词后每个词都太长，跟仓库文本对不上（「不想装环境」曾是 0 条）。
# 命中整句时按「一句话 = 一组同义词」处理，与 web/app.js 的 PHRASE 保持同一张表。
PHRASE = {
    "不想装环境": ["docker", "装", "安装", "deploy", "部署", "本地", "一键", "install", "container", "local"],
    "不用装环境": ["docker", "装", "安装", "deploy", "部署", "本地", "一键", "install", "container", "local"],
    "不想折腾": ["一键", "docker", "install", "deploy", "开箱即用", "local", "standalone"],
    "免安装": ["standalone", "portable", "单文件", "offline", "local", "免"],
    "开箱即用": ["docker", "一键", "install", "deploy", "self-host"],
    "本地部署": ["local", "本地", "deploy", "docker", "self-host"],
    "一键部署": ["docker", "一键", "deploy", "install", "compose"],
    "不用登录": ["local", "offline", "本地", "免"],
}

def valid_id(rid):
    return bool(re.fullmatch(r"[\w.-]+/[\w.-]+", rid or ""))


_known_cache = {"at": 0.0, "ids": set()}


def known_ids():
    """当前两个榜里的仓库 id；带 3 秒缓存，避免每次投票读盘。"""
    import time
    if time.time() - _known_cache["at"] < 3 and _known_cache["ids"]:
        return _known_cache["ids"]
    ids = set()
    for p in (os.path.join(DATA, "repos.json"), os.path.join(DATA, "useful.json")):
        d = load_json(p, {})
        for it in d.get("items", []):
            if it.get("id"):
                ids.add(it["id"])
    _known_cache.update(at=time.time(), ids=ids)
    return ids


# ---------- 数据 ----------

_load_warn = {}


def load_json(p, default):
    """读坏了就退回默认值，并记下是哪一份文件——不让一处损坏连累整站。"""
    if not os.path.exists(p):
        return default
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        _load_warn.pop(os.path.basename(p), None)   # 修好了就撤警告
        return d
    except Exception as e:
        _load_warn[os.path.basename(p)] = f"{type(e).__name__}: {e}"[:120]
        return default


def save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def load_feed():
    return load_json(os.path.join(DATA, "repos.json"), {"items": [], "counts": {}})


def load_useful_raw():
    import radar
    return radar.load_useful()


_refreshing = {"busy": False}
VOTER_TTL = 24 * 3600      # 同一个人对同一个仓库，24 小时内只算一票
VOTER_KEEP = 30 * 86400    # 30 天后清掉投票记录（计数也随之消失）
_rate = {}
_rate_lock = threading.Lock()


def health():
    """数据新鲜度：采集失败或超过 26 小时没更新，就让页面挂黄条。"""
    import radar
    st = radar.status_read()
    g = load_feed().get("generated_at")
    age = None
    try:
        age = round((datetime.now().astimezone() - datetime.fromisoformat(g)).total_seconds() / 3600, 1)
    except Exception:
        pass
    failed = st.get("ok") is False
    stale = bool(age is not None and age > 26)
    return {"age_hours": age, "stale": stale, "data_warnings": dict(_load_warn),
            # failed 与 stale 是两件事：这次采集失败了，不代表手上这份数据是旧的
            "last_failed": failed and not stale,
            "last_success": st.get("last_success") or g,
            "last_attempt": st.get("last_attempt"), "last_error": st.get("error", "")}


def get_votes():
    """v2 结构：{"v":2,"votes":{repo:{voter_key:[dir,ts]}}}；旧格式一律当空。"""
    try:
        d = load_json(VOTES, {})
    except Exception:
        return {"v": 2, "votes": {}}   # 文件坏了也别连累首页，投票只是附加信息
    v = d.get("votes")
    if not isinstance(v, dict):
        return {"v": 2, "votes": {}}
    return {"v": 2, "votes": v}


def voter_key(ip, dev):
    """IP + 设备 id 的散列。设备 id 由前端生成存在 localStorage，可被清掉——见 README 的局限说明。"""
    raw = f"{(ip or '').strip()}|{(dev or '')[:64]}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


TRUST_PROXY = os.environ.get("RADAR_TRUST_PROXY", "") in ("1", "true", "yes")


def client_ip(handler):
    """默认只信 TCP 来源地址。放在 Cloudflare/nginx 后面才设 RADAR_TRUST_PROXY=1，
    否则任何人塞一个 X-Forwarded-For 就能换身份，限流形同虚设。"""
    if TRUST_PROXY:
        for name in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
            v = handler.headers.get(name)
            if v:
                return v.split(",")[0].strip()
    return handler.client_address[0]


RATE_MAX_KEYS = 4000    # 上限只防内存，不参与业务判断


def rate_ok(ip, limit=30, window=60, bucket="default"):
    """按用途分桶计数。以前投票、提建议共用一个 key，投够 30 票的人一分钟内提不了建议。

    清理改成每次调用先按时间扫一遍（单人站点，几千个键扫起来是微秒级），
    不再等字典撞到 2000 键才动手——那样在公网上被扫时，内存会先涨上去。
    """
    import time
    now = time.time()
    k = f"{bucket}|{ip}"
    with _rate_lock:
        # 过期键：最后一条记录都超过 max(window, 300) 秒没动
        for key in [key for key, v in _rate.items() if not v or now - v[-1] > max(window, 300)]:
            _rate.pop(key, None)
        arr = [t for t in _rate.get(k, []) if now - t < window]
        if len(arr) >= limit:
            _rate[k] = arr
            return False
        arr.append(now)
        _rate[k] = arr
        if len(_rate) > RATE_MAX_KEYS:   # 兜底：按最近活跃时间丢最旧的
            for key, _v in sorted(_rate.items(), key=lambda kv: kv[1][-1] if kv[1] else 0)[:len(_rate) - RATE_MAX_KEYS]:
                _rate.pop(key, None)
        return True


def tally(m):
    up = sum(1 for d, _t in m.values() if d == 1)
    down = sum(1 for d, _t in m.values() if d == -1)
    total = up + down
    return {"up": up, "down": down, "total": total,
            "score": up - down, "ratio": round(up / total, 2) if total else None}


def attach_votes(items, key=None):
    db = get_votes()["votes"]
    for it in items:
        m = db.get(it["id"], {})
        it["votes"] = tally(m)
        if key:
            rec = m.get(key)
            it["mine"] = int(rec[0]) if rec else 0
    return items


# ---------- 检索 ----------

def tokens(q):
    """按空格/标点切成若干组，每组 = 原词 + 它的同义词。
    组内是「或」（搜 越狱 就该命中写 jailbreak 的英文仓库），
    组间是「与」（搜 剪贴板 备份 才是同时要两样）。
    早先版本把同义词摊平成一维、再对每个词做 AND，「越狱」于是要求仓库同时出现
    越狱、jailbreak、sandbox 三个词，实际等于搜不到。"""
    q = (q or "").strip().lower()
    if not q:
        return []
    compact = re.sub(r"\s+", "", q)
    if compact in PHRASE:
        return [list(dict.fromkeys(PHRASE[compact]))]
    parts = [t for t in re.split(r"[\s,，、/]+", q) if t]
    return [list(dict.fromkeys([t] + SYNONYM.get(t, []))) for t in parts]


def matches(it, groups):
    h = haystack(it)
    return all(any(x in h for x in g) for g in groups)


def haystack(it):
    return " ".join([
        it.get("id", ""), it.get("name", ""), it.get("title_zh", ""), it.get("title", ""),
        it.get("desc_zh", ""), it.get("desc", ""), it.get("desc_en", ""), it.get("why", ""),
        it.get("category", ""), it.get("cat", ""), it.get("lang", ""), it.get("audience", ""),
        " ".join(it.get("topics", [])),
    ]).lower()


def useful_score(it):
    """好用度：投票分权重最高，其次人工推荐，最后才看 star。
    投票是「用过的人说好不好」，人工卡是「我筛过」，star 只是热度——顺序不能反。"""
    v = it.get("votes") or {}
    score = (v.get("score") or 0) * 3          # 用过的人说好不好，权重最高
    curated = 3 if it.get("curated") else 0    # 人工筛过（比自动摘要高 3 分，投票仍压得住）
    star = min((it.get("star") or 0) / 100000, 1) * 0.5   # 热度只占零头，避免大仓库霸榜
    fresh = 0.5
    p = (it.get("updated") or it.get("pushed") or "")[:10]
    try:
        import datetime as _dt
        fresh = 1.0 if (_dt.date.today() - _dt.date.fromisoformat(p)).days <= 30 else 0.2
    except Exception:
        pass
    return score + curated + star + fresh


def order(items, sort):
    if sort == "new":
        return sorted(items, key=lambda x: x.get("created_at", "") or x.get("pushed", ""), reverse=True)
    if sort == "useful":
        return sorted(items, key=lambda x: (-useful_score(x), -(x.get("star") or 0)))
    # 默认热度榜：精选先排，其次有描述的，最后才比 star。
    # 无描述的仓库不是不能看，但不该抢写过卡的位置。
    return sorted(items, key=lambda x: (not x.get("curated"), bool(x.get("nodesc")),
                                        -(x.get("star") or 0)))


_hist_cache = {"sig": None, "at": 0.0, "data": {}}


def history_series(limit=8):
    """近几天的 star 快照 → 每条仓库的走势。少于两个点就没有曲线，不画假线。
    按文件名+mtime 做 5 分钟缓存：83 条卡片每刷新一次都要读一遍快照，没必要。"""
    hist = os.path.join(DATA, "history")
    if not os.path.isdir(hist):
        return {}
    files = sorted(f for f in os.listdir(hist) if f.endswith(".json"))[-limit:]
    if not files:
        return {}
    sig = tuple(files) + tuple(os.path.getmtime(os.path.join(hist, f)) for f in files)
    if sig == _hist_cache["sig"] and time.time() - _hist_cache["at"] < 300:
        return _hist_cache["data"]
    snaps = []
    for f in files:
        d = load_json(os.path.join(hist, f), None)
        if isinstance(d, dict):
            snaps.append(d)
    out = {}
    if len(snaps) >= 2:
        for rid in set().union(*[set(s) for s in snaps]):
            vals = [s[rid] for s in snaps if rid in s]
            if len(vals) >= 2 and vals[-1] != vals[0]:
                out[rid] = vals
    _hist_cache.update({"sig": sig, "at": time.time(), "data": out})
    return out


# ---------- 建议箱 ----------

SUGGEST = os.path.join(DATA, "suggestions.json")
_sug_lock = threading.Lock()


def sug_load():
    d = load_json(SUGGEST, None)
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        return {"v": 1, "items": []}
    return d


def sug_add(text, page, dev, ip):
    """只存「说得清」的建议：4–800 字，去掉控制字符，保留提出时的页面与时间。"""
    now = datetime.now().astimezone()
    with _sug_lock:
        db = sug_load()
        rec = {
            "id": f"sg-{int(now.timestamp())}-{len(db['items'])+1:03d}",
            "at": now.isoformat(timespec="seconds"),
            "text": text,
            "page": page if page in ("daily", "useful") else "unknown",
            "dev": hashlib.sha256(dev.encode()).hexdigest()[:8] if dev else "",
            "ip": hashlib.sha256(ip.encode()).hexdigest()[:8],
            "status": "new",          # new / accepted / rejected / done
            "reviewed_at": "",
            "note": "",
        }
        db["items"].append(rec)
        save_json(SUGGEST, db)
        return rec, len(db["items"])


def cat_counts(items):
    """分类编号只看全量，不受搜索/筛选影响——否则一搜索每个分类都变 0。"""
    out = {}
    for it in items:
        c = it.get("category") or it.get("cat") or "其他"
        out[c] = out.get(c, 0) + 1
    return out


def feed(q="", cat="", sort="star", key=None):
    if sort not in ("star", "useful", "new"):
        sort = "star"
    p = load_feed()
    items = p.get("items", [])
    all_cats = sorted({i.get("category", "其他") for i in items})
    if cat and cat not in ("全部", ""):
        items = [i for i in items if i.get("category", "其他") == cat]
    ts = tokens(q)
    if ts:
        items = [i for i in items if matches(i, ts)]
    items = attach_votes(order(items, sort), key)
    series = history_series()
    for it in items:
        if it["id"] in series:
            it["trend"] = series[it["id"]]
    meta = {k: v for k, v in p.items() if k not in ("items", "filtered_items")}
    return {"kind": "daily", "meta": {**meta, **health(), "cat_counts": cat_counts(p.get("items", []))},
            "items": items,
            "cats": ["全部"] + all_cats}


def useful(q="", cat="", sort="star", key=None):
    if sort not in ("star", "useful"):
        sort = "star"
    u = load_useful_raw()
    items = u.get("items", [])
    listed = len(items)
    import datetime as _dt
    year = u.get("year")
    upd = u.get("updated_at") or ""
    due = False
    try:
        due = (_dt.date.today() - _dt.date.fromisoformat(upd[:10])).days >= 365
    except Exception:
        due = False
    all_cats = sorted({i.get("cat", "其他") for i in items})
    if cat and cat not in ("全部", ""):
        items = [i for i in items if i.get("cat", "其他") == cat]
    ts = tokens(q)
    if ts:
        items = [i for i in items if matches(i, ts)]
    items = attach_votes(order(items, sort), key)
    hot = [i for i in load_feed().get("items", []) if i.get("curated")]
    if cat and cat not in ("全部", ""):
        hot = [i for i in hot if (i.get("category") or i.get("cat")) == cat]
    if ts:
        hot = [i for i in hot if matches(i, ts)]
    hot = attach_votes(order(hot, "useful"), key)[:6]
    return {"kind": "useful", "hot48": hot, "meta": {"counts": {"listed": listed, "shown": len(items)},
                                      "year": year, "updated_at": upd, "rotate_due": due,
                                      "policy": u.get("policy", ""),
                                      "generated_at": u.get("fetched_at"), **health(),
                                      "cat_counts": cat_counts(u.get("items", []))},
            "items": items, "cats": ["全部"] + all_cats}


def find_repo(rid):
    for i in load_feed().get("items", []):
        if i["id"] == rid:
            return {**i, "kind": "daily"}
    for i in load_useful_raw().get("items", []):
        if i["id"] == rid:
            return {**i, "kind": "useful", "name": i["id"].split("/")[1], "forks": i.get("forks") or 0,
                    "category": i.get("cat"), "difficulty": "长期可用"}
    return None


# ---------- README ----------

RAW_NAMES = ["README.md", "readme.md", "Readme.md", "README.rst", "README", "README.txt", "README.markdown"]


def fetch_readme(repo_id):
    """优先 raw.githubusercontent（不吃 API 配额），失败再退回 API；错误不落盘。"""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, repo_id.replace("/", "__") + ".md")
    if os.path.exists(p):
        return open(p, encoding="utf-8").read()

    txt = None
    for branch in ("HEAD", "main"):
        for fn in RAW_NAMES:
            try:
                req = urllib.request.Request(
                    f"https://raw.githubusercontent.com/{repo_id}/{branch}/{fn}",
                    headers={"User-Agent": "github-radar/1.0"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    txt = r.read().decode("utf-8", "replace")
                break
            except Exception:
                continue
        if txt:
            break
    if not txt:
        try:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo_id}/readme",
                headers={"User-Agent": "github-radar/1.0", "Accept": "application/vnd.github.raw"})
            with urllib.request.urlopen(req, timeout=12) as r:
                txt = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "__ERROR__ 这个仓库没有可读的 README"
            if e.code in (403, 429):
                return "__ERROR__ GitHub 接口配额用尽，过一会儿再看，或直接点上面的按钮"
            return f"__ERROR__ GitHub 返回 {e.code}，稍后重试"
        except Exception as e:
            return f"__ERROR__ 网络没通（{type(e).__name__}），稍后重试"
    if len(txt) > 60000:
        txt = txt[:60000] + "\n\n...（README 过长，已截断）"
    with open(p, "w", encoding="utf-8") as f:
        f.write(txt)
    return txt


# ---------- HTTP ----------

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB, **kw)

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        # 静态文件也要有基本响应头：别让浏览器猜类型，也别把 Referer 带出去
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("X-Radar-Build", "github-radar/1.0 (c) 2026 xwz1369")
        super().end_headers()

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self):
        try:
            self._route_get()
        except Exception as e:  # 不让栈回溯露给前端
            self._json({"error": "server error", "detail": f"{type(e).__name__}: {e}"[:200]}, 500)

    def _route_get(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        g = lambda k, d="": (qs.get(k) or [d])[0]
        dev = g("dev")
        key = voter_key(client_ip(self), dev) if dev else None
        if u.path in ("/api/feed", "/api/useful", "/api/repo") and not rate_ok(
                client_ip(self), 200, 60, "read"):
            self._json({"error": "刷得太快了，歇一分钟", "retry_after": 60}, 429)
            return
        if u.path == "/api/feed":
            self._json(feed(g("q"), g("cat"), g("sort", "star"), key))
            return
        if u.path == "/api/useful":
            self._json(useful(g("q"), g("cat"), g("sort", "star"), key))
            return
        if u.path == "/api/status":
            self._json(health())
            return
        if u.path == "/api/repo":
            if not valid_id(g("id")):
                self._json({"error": "bad id"}, 400)
                return
            it = find_repo(g("id"))
            if not it:
                self._json({"error": "not found"}, 404)
                return
            self._json(attach_votes([it], key)[0])
            return
        if u.path == "/api/readme":
            rid = g("id")
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", rid):
                self._json({"error": "bad id"}, 400)
                return
            if not rate_ok(client_ip(self), 20, 60, "readme"):
                self._json({"error": "读得太密了，歇一分钟", "retry_after": 60}, 429)
                return
            self._send(200, fetch_readme(rid).encode(), "text/plain; charset=utf-8")
            return
        if u.path == "/":
            self.path = "/index.html"
        elif u.path.startswith("/api/"):
            self._json({"error": "not found"}, 404)
            return
        return super().do_GET()

    def do_POST(self):
        try:
            self._route_post()
        except Exception as e:  # 与 do_GET 一致：出错给 JSON，不把栈回溯露出去
            self._json({"error": "server error", "detail": f"{type(e).__name__}: {e}"[:200]}, 500)

    def _route_post(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/vote":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._json({"error": "bad length"}, 400)
                return
            if n > 65536:
                self._json({"error": "body too large"}, 413)
                return
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                self._json({"error": "bad json"}, 400)
                return
            rid = body.get("id", "")
            dev = str(body.get("dev", ""))[:64]
            try:
                d = int(body.get("dir", 0))
            except (TypeError, ValueError):
                d = 0
            if not valid_id(rid) or d not in (1, -1) or rid not in known_ids():
                self._json({"error": "bad vote"}, 400)
                return
            ip = client_ip(self)
            if not rate_ok(f"{ip}|{dev}", 30, 60, "vote"):
                self._json({"error": "投得太快了，歇一分钟", "retry_after": 60}, 429)
                return
            key, now = voter_key(ip, dev), time.time()
            with _vote_lock:
                db = get_votes()
                all_v = db["votes"]
                m = all_v.setdefault(rid, {})
                prev = m.get(key)
                locked = changed = False
                if prev and now - float(prev[1]) < VOTER_TTL:
                    if int(prev[0]) == d:
                        locked = True                      # 24 小时内同向：不重复计
                    else:
                        m[key] = [d, now]                   # 改主意：仍只算一票，重新计时
                        changed = True
                else:
                    m[key] = [d, now]
                    changed = True
                # 清理过期记录，顺带让计数自然回落到真实值
                cutoff = now - VOTER_KEEP
                for r, mv in list(all_v.items()):
                    kept = {k: v for k, v in mv.items() if float(v[1]) >= cutoff}
                    if kept:
                        all_v[r] = kept
                    else:
                        all_v.pop(r, None)
                save_json(VOTES, {"v": 2, "votes": all_v})
                t = tally(all_v.get(rid, {}))
            self._json({"ok": True, "id": rid, "changed": changed, "locked": locked,
                        "votes": t, "mine": d})
            return
        if path == "/api/suggest":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._json({"error": "bad length"}, 400)
                return
            if n > 8192:
                self._json({"error": "body too large"}, 413)
                return
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                self._json({"error": "bad json"}, 400)
                return
            ip = client_ip(self)
            if not rate_ok(f"{ip}|{str(body.get('dev', ''))[:64]}", 5, 60, "suggest"):
                self._json({"error": "提得太密了，歇一分钟再提", "retry_after": 60}, 429)
                return
            text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(body.get("text", ""))).strip()
            if len(text) < 4:
                self._json({"error": "再多写几个字，我好判断你说的是什么"}, 400)
                return
            if len(text) > 800:
                text = text[:800]
            rec, total = sug_add(text, str(body.get("page", "")), str(body.get("dev", ""))[:64], ip)
            self._json({"ok": True, "id": rec["id"], "total": total})
            return
        if path == "/api/refresh":
            ip = client_ip(self)
            key_ok = os.environ.get("RADAR_KEY") and self.headers.get("X-Radar-Key") == os.environ.get("RADAR_KEY")
            if not key_ok and ip not in ("127.0.0.1", "::1", "localhost"):
                self._json({"error": "refresh 只允许本机或带 X-Radar-Key"}, 403)
                return
            if not rate_ok(ip, 2, 60, "refresh"):
                self._json({"error": "刚刷过，等一分钟", "retry_after": 60}, 429)
                return
            if _refreshing["busy"]:
                self._json({"ok": True, "started": False, "busy": True,
                            "message": "上一次刷新还没跑完，等它结束再看"}, 202)
                return
            _refreshing["busy"] = True

            def run():
                import radar
                try:
                    with _lock:
                        p = radar.build()
                        radar.refresh_useful()
                    print(f"[refresh] ok {p['generated_at']} {p['counts']}")
                except Exception as e:
                    radar.status_write(ok=False, error=f"{type(e).__name__}: {e}"[:200])
                    print(f"[refresh] failed {type(e).__name__}: {e}")
                finally:
                    _refreshing["busy"] = False

            # 采集要打网络、可能几十秒，同步跑会把请求线程挂住；改成后台跑，立刻回 202
            threading.Thread(target=run, daemon=True).start()
            self._json({"ok": True, "started": True,
                        "message": "已经在后台刷新，几十秒后刷新页面即可"}, 202)
            return
        self._json({"error": "not found"}, 404)


def main():
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    host = os.environ.get("RADAR_HOST", "127.0.0.1")  # 想给局域网看再设 RADAR_HOST=0.0.0.0
    with socketserver.ThreadingTCPServer((host, PORT), Handler) as httpd:
        print(f"GitHub雷达 running: http://{host}:{PORT}  ({datetime.now():%Y-%m-%d %H:%M})")
        httpd.serve_forever()


if __name__ == "__main__":
    main()
