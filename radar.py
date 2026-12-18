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
import urllib.error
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
    # 假下载站：没有源码，靠「官方下载 / 已验证文件」这类话术勾人
    r"download hub", r"official download", r"verified files",
]


# —— 三类「页面装成开源项目、其实是引流」的仓库 ——
# 它们描述写得像正经软件，lang/topics 也照填，只有 README 露馅，所以在 build 里对
# 描述含 windows 的条目额外抽一次 README 头部来判（见 software_page_verdict）。
PROMO_HINT = re.compile(
    r"\bnsfw\b|\buncensored\b|\b18\+|\badult\b|\bgirlfriend\b|\bhotstuff\b"
    r"|\bpercent[- ]of\b|\bunlock\s+1\d\d\s*%",
    re.I,
)
# 主页不是项目主页，而是一个「跳到本站」的短链：/g/<owner>/<repo> 这类跳板
REDIRECT_HOMEPAGE = re.compile(r"/g/github\.com|//[^/]+/(g|go|out|to|r)/", re.I)
SOFTWARE_PAGE_HINT = re.compile(r"\bwindows\b", re.I)

# 模板一：假软件目录页。「某某软件 on Windows 10/11」标题 + Status/Windows/Type-Reference
# 徽章 + 下载按钮指向 <账号>.github.io/<仓库>/，星级故意压在 190–240 的窄带里。
README_FAKE = [
    re.compile(r"badge/Type-Reference", re.I),
    re.compile(r"badge/Windows-10%20%7C%2011", re.I),
    re.compile(r"<h1[^>]*>[^<]*\b(for|on)\s+windows\s*10\s*[/|]\s*11", re.I),
    re.compile(r"github\.io/[a-z0-9._-]+/", re.I),
    re.compile(r"Grab the Installer|Open reference page|Download for Windows|reference page", re.I),
]
# 模板二：把已有项目（Sunshine、ReShade、RawAccel、OBS…）的介绍改写成下载页：
# banner + Platform: Windows 徽章 + 加粗的「Download the Windows application」。
README_CLONE = [
    re.compile(r"badge/platform-Windows|\[!\[Platform:\s*Windows\]", re.I),
    re.compile(r"\*\*Download the Windows application\*\*", re.I),
    re.compile(r"is a (free, )?open-source Windows .{0,60}application", re.I),
    re.compile(r"It provides a centralized interface for", re.I),
]
# 模板三：盗版游戏/商业软件诱饵。README 只有下载按钮、解压密码和网盘短链。
README_WAREZ = [
    re.compile(r"installation button|click the (download|installation) button", re.I),
    re.compile(r"unpack its contents|extract the archive", re.I),
    re.compile(r"\*\*password:?\*\*\s*`", re.I),
    re.compile(r"gistgithub|ibb\.co/|mega\.nz|workupload|pixeldrain", re.I),
]


def _keyword_list(desc):
    """描述是不是一串逗号堆起来的关键词，而不是句子。

    典型样本：``dota2, dota2helper, Dota2help, dotahelper, dota2guide, ...``
    SEO 农场就靠这个让搜索命中。判断依据：逗号切出的片段 >= 6 个、平均长度很短、
    且没有任何一句带句号（真句子几乎总会有标点或长片段）。
    """
    if not desc:
        return False
    parts = [p.strip() for p in desc.split(",") if p.strip()]
    if len(parts) < 6 or any("." in p for p in parts):
        return False
    return sum(len(p) for p in parts) / len(parts) < 18

DIFF_EASY = "直接下载使用"
DIFF_MID = "需要简单配置"
DIFF_HARD = "需要开发环境"

# —— 兜底摘要用的中英对照 ——
# 没人写整理卡的仓库也要能上架（不然每天新冒出来的全被挡在门外，榜单会空），
# 但自动摘要翻不了整句英文，只把最常见的名词换成中文，句子骨架保持原样。
# 词表故意做得小：只收「换成中文明显更好读」的词，专有名词一律保留原样。
TERM_ZH = {
    "cli": "命令行", "command line": "命令行", "command-line": "命令行", "tool": "工具",
    "tools": "工具", "library": "库", "framework": "框架", "editor": "编辑器",
    "browser": "浏览器", "extension": "扩展", "plugin": "插件", "app": "应用",
    "application": "应用", "server": "服务端", "client": "客户端", "api": "接口",
    "sdk": "开发包", "runtime": "运行时", "compiler": "编译器", "parser": "解析器",
    "database": "数据库", "proxy": "代理", "downloader": "下载器", "manager": "管理器",
    "viewer": "查看器", "converter": "转换器", "generator": "生成器", "automation": "自动化",
    "monitor": "监控", "monitoring": "监控", "sync": "同步", "backup": "备份",
    "scraper": "抓取", "crawler": "爬虫", "search": "搜索", "chat": "聊天",
    "image": "图片", "video": "视频", "audio": "音频", "game": "游戏",
    "emulator": "模拟器", "bot": "机器人", "llm": "大模型", "model": "模型",
    "prompt": "提示词", "agent": "智能体", "dataset": "数据集", "desktop": "桌面",
    "mobile": "移动端", "web": "网页", "script": "脚本", "terminal": "终端",
    "reverse engineering": "逆向工程", "jailbreak": "越狱", "self-hosted": "自托管",
    "open-source": "开源", "command": "命令", "settings": "设置", "config": "配置",
}


def translate_terms(text: str) -> str:
    out = text or ""
    # 长词优先，避免 "command line" 被拆成 "command"+"line"
    for en in sorted(TERM_ZH, key=len, reverse=True):
        out = re.sub(r"(?i)(?<![a-z])" + re.escape(en) + r"(?![a-z])", TERM_ZH[en], out)
    return out


def auto_title(item) -> str:
    """没人工卡时的标题：直接用原文描述首句，半翻的句子比英文更难读。"""
    d = (item.get("desc_en") or "").strip()
    if d:
        first = re.split(r"[.。!！?？;；]", d)[0].strip()
        if 6 <= len(first) <= 62:
            return first
    return item["name"]


def auto_desc(item) -> str:
    """没人工卡时的摘要：中文说清是什么类、用什么写的，原文描述照抄不翻译。

    逐词替换会把 "Open an app" 拼成 "Open an 应用" 这种四不像，比英文更难读；
    技术英文比半吊子中译好懂，所以只给中文框架，正文保持原样。
    """
    lang = item.get("lang") or ""
    cat = item.get("category") or "开源"
    topics = (item.get("topics") or [])[:3]
    head = f"{lang} 写的{cat}项目" if lang else f"{cat}项目"
    if topics:
        head += "（" + "、".join(topics) + "）"
    body = (item.get("desc_en") or "").strip()
    return head + ("：" + body[:130] if body else "。作者没写描述。")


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


def search_new(hours: int = 168, min_stars: int = 15, per_page: int = 100, pages: int = 3):
    """按 star 降序翻几页。

    只抓第一页（100 条）的后果：昨天写过卡、但 star 排在 100 名之后的仓库
    第二天就抓不到了，精选池越用越空。翻 3 页能把窗口内的长尾一起带回来。
    """
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%d")
    q = f"created:>{since} stars:>{min_stars}"
    out = []
    for pg in range(1, max(1, pages) + 1):
        url = (f"{API}/search/repositories?q={urllib.parse.quote(q)}"
               f"&sort=stars&order=desc&per_page={per_page}&page={pg}")
        try:
            data = http_json(url)
        except Exception as e:
            print(f"[radar] 第 {pg} 页抓取失败：{e}")
            break
        items = data.get("items", [])
        out.extend(items)
        if len(items) < per_page:
            break
        time.sleep(2)   # 搜索接口匿名 10 次/分钟，留点余量
    return out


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
        "size": repo.get("size", 0),
    }


def star_velocity(item):
    """每天涨多少星。创建时间按小时兜底，避免新仓库除零算出无穷大。"""
    try:
        t = dt.datetime.fromisoformat((item.get("created_at") or "").replace("Z", "+00:00"))
    except Exception:
        return 0.0
    hours = max((dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600, 1.0)
    return (item.get("star") or 0) / hours * 24


def readme_head(item, timeout=12, tries=3):
    """取 README 前 4KB。raw.githubusercontent 按出口 IP 限流，403/429 就退让重试。"""
    url = f"https://raw.githubusercontent.com/{item['id']}/HEAD/README.md"
    for attempt in range(tries):
        req = urllib.request.Request(url, headers=gh_headers("text/plain"))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(4000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ""
            if e.code in (403, 429):
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return None


def software_page_verdict(item):
    """描述像 Windows 软件页的条目，抽一次 README：同时命中两条模板特征才判假。
    宁可漏掉一条，也不误杀真项目；README 抓不到时保守放行。"""
    head = readme_head(item)
    if head is None:
        return None
    if head == "":
        return "README 不存在（空壳仓库）"
    # 只有十几字节的 README（常见是一个标题或一句推广语），配上高星就是空壳
    if len(head.strip()) < 80:
        return "README 只有寥寥几行（空壳仓库）"
    head = head[:2000]
    for patterns, why in (
        (README_FAKE, "假软件目录页（README 是站外下载引流文案，没有源码说明）"),
        (README_CLONE, "假冒上游项目的下载页（README 改写成 Windows 应用介绍，仓库没有对应源码）"),
        (README_WAREZ, "盗版软件/游戏诱饵页（README 只有下载按钮和解压密码）"),
    ):
        if sum(1 for p in patterns if p.search(head)) >= 2:
            return why
    return None


def is_noise(item):
    blob = (item["id"] + " " + item["desc_en"]).lower()
    for p in NOISE_PATTERNS:
        if re.search(p, blob):
            return True
    # 批量 fork 农场：同一模板换个号发一遍 ``-Enhanced``，描述固定是
    # ``Unofficial enhanced fork of <原项目>``。它们不是新项目，只是复制品。
    if "-enhanced" in item["id"].lower() and "fork of" in (item["desc_en"] or "").lower():
        return True
    # 仓库名就叫 .github：整个仓库只是一页 README，装成某个软件的主页
    if item["name"].lower() == ".github":
        return True
    # 描述里直接挂 NSFW/擦边/「解锁 1xx%」话术的，不是工具
    if PROMO_HINT.search(item["desc_en"] or ""):
        return True
    # 刷星 + 空壳：一天内冲到 300★ 以上，仓库体积却不到 200 KB（连一份 README 都装不下）
    if star_velocity(item) >= 300 and (item.get("size") or 0) < 200:
        return True
    # 主页是「跳到本站」的短链跳板
    if REDIRECT_HOMEPAGE.search(item.get("homepage") or ""):
        return True
    # 空仓库：GitHub 的 size 是 KB，0 表示连一个文件都没提交过，
    # 这种仓库还能攒到几十上百星，只可能是刷的
    if (item.get("size") or 0) == 0 and (item.get("star") or 0) >= 50:
        return True
    if _keyword_list(item["desc_en"]):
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
    """待整理清单：这些条目已经用自动摘要上架了，这里记的是「还欠哪些人工卡」。"""
    path = os.path.join(DATA, "pending.md")
    if not pending:
        if os.path.exists(path):
            os.remove(path)
        return []
    lines = ["# 待整理（已在榜，但用的是自动摘要）", "",
             f"共 {len(pending)} 条。给其中任意一条补进 data/cards.json，它下次构建就会变成「精选」。", ""]
    for it in sorted(pending, key=lambda x: -(x.get("star") or 0)):
        lines.append(f"- [ ] `{it['id']}` ★{it.get('star') or 0} — {(it.get('desc_en') or '（无描述）')[:90]}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return [it["id"] for it in pending]


def build(hours=168, min_stars=15):
    status_write(last_attempt=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    raw = search_new(hours=hours, min_stars=min_stars)
    items = [norm(r) for r in raw]
    total_raw = len(items)

    manual = load_cards()
    zhmap = load_zh()
    hidden = set(manual.get("_hidden", [])) | load_exclude()
    noise = [dict(i, why="噪声/黑名单") for i in items if is_noise(i) or i["id"] in hidden]
    clean = [i for i in items if not is_noise(i) and i["id"] not in hidden]

    # 页面引流类假仓库：描述干净、lang/topics 照填、star 压在 190–240 的窄带里，
    # 全靠 README 露馅。只对描述含 windows 的条目抽一次 README（每天 20–40 条，
    # 串行 + 退让重试，raw.githubusercontent 会按出口 IP 限流）。
    flagged = {}
    # 只按「描述提到 Windows」挑样本会漏人：这个家族有大量条目的描述只有
    # 「…for film and game composers」这种正常话术，Windows 藏在 README 里；
    # 它们的共同点是主页挂 <账号>.github.io/<仓库>/、以及 100★ 以上却 0 fork。
    # 真项目几乎不会只有 star 没有 fork，所以把这条也当成抽检理由。
    def _suspect_rank(it):
        desc_hit = 2 if SOFTWARE_PAGE_HINT.search(it.get("desc_en") or "") else 0
        hp = it.get("homepage") or ""
        hp_hit = 0
        if re.search(r"^https?://" + re.escape(it["owner"]) + r"\.github\.io/", hp, re.I):
            # 主页是自己账号下的 github.io 页面、又零 fork、星数还过了百：
            # 这是「README 引流页 + 下载按钮」那一套的签名，排最高优先级抽检
            hp_hit = 3 if (it.get("forks") or 0) == 0 and (it.get("star") or 0) >= 100 else 2
        fork_odd = 1 if (it.get("star") or 0) >= 100 and (it.get("forks") or 0) <= 1 else 0
        return max(desc_hit, hp_hit, fork_odd)

    suspects = [(r, it) for it in clean if (r := _suspect_rank(it)) > 0]
    suspects.sort(key=lambda x: (-x[0], -(x[1].get("star") or 0)))
    for _, it in suspects[:90]:
        why = software_page_verdict(it)
        time.sleep(0.3)
        if why:
            flagged[it["id"]] = why
    if flagged:
        known = {n["id"] for n in noise}
        noise += [dict(i, why=flagged[i["id"]]) for i in items
                  if i["id"] in flagged and i["id"] not in known]
        clean = [i for i in clean if i["id"] not in flagged]

    before_cluster = len(clean)
    clean = cluster(clean)
    clustered = before_cluster - len(clean)
    for it in clean:
        card0 = manual.get(it["id"], {})
        it["category"] = card0.get("cat") or classify(it)
        it["difficulty"] = difficulty(it)
        card = manual.get(it["id"], {})
        it["title_zh"] = card.get("title", "")
        it["desc_zh"] = card.get("desc", "")
        it["audience"] = card.get("audience", "")
        it["curated"] = bool(card)
        it["translated"] = False
        it["updated"] = (it["pushed_at"] or it["created_at"])[:10]

    # 没写中文卡的条目照样上架，用自动摘要兜底，卡片上标「自动」，不冒充人工整理。
    # 早先的规则是「没写卡不上架」，结果每天 48 小时窗口一滚动，榜上只剩个位数——
    # 人工卡永远追不上每天新冒出来的仓库。所以改成：人工卡=精选，无卡=自动。
    #
    # 但“全部无卡条目都上”会把榜单灌成 300 条：抓 3 页就是为了不漏掉已写卡的长尾，
    # 顺带也把一堆 30 星的半成品拖进来了。所以自动条目过两道闸：
    # 有描述的 + star 不低于 AUTO_MIN_STARS，且总数封顶 AUTO_LIMIT 条。
    AUTO_MIN_STARS = 60
    AUTO_LIMIT = 80
    auto_pool = [it for it in clean if not it["curated"]
                 and (it.get("star") or 0) >= AUTO_MIN_STARS
                 and (it.get("desc_en") or "").strip()]
    auto_pool.sort(key=lambda x: -(x.get("star") or 0))
    keep_auto = {it["id"] for it in auto_pool[:AUTO_LIMIT]}
    kept = [it for it in clean if it["curated"] or it["id"] in keep_auto]
    dropped_auto = len(clean) - len(kept)
    clean = kept

    pending = [it for it in clean if not it["curated"]]
    for it in clean:
        it["auto"] = not it["curated"]
        if it["auto"]:
            # 自动条目的中文优先用 data/zh.json 里的人工翻译；没有才退回机械摘要，
            # 前端靠 translated 标记区分「机翻整理」和「自动摘要」，不混为一谈。
            tr = zhmap.get(it["id"]) or {}
            if tr:
                it["title_zh"] = it["title_zh"] or tr.get("title") or auto_title(it)
                it["desc_zh"] = it["desc_zh"] or tr.get("desc") or auto_desc(it)
                it["audience"] = it["audience"] or "还没写整理卡，上面这段是翻好的英文简介"
                it["translated"] = True
            else:
                it["title_zh"] = it["title_zh"] or auto_title(it)
                it["desc_zh"] = it["desc_zh"] or auto_desc(it)
                it["audience"] = it["audience"] or "还没写整理卡，下面这段是自动摘要"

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
            "auto": sum(1 for i in clean if not i["curated"]),
            "translated": sum(1 for i in clean if i.get("translated")),
            "noise": len(noise),
            "clustered": clustered,
            "auto_dropped": dropped_auto,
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


def load_exclude():
    """人工下架清单：data/exclude.txt，一行一个 owner/repo。

    巡检报告里列出可疑条目后，把要下架的复制进这个文件，下次跑就会连同历史
    条目一起从榜上消失；比改规则安全，误判时删掉一行即可恢复。
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "exclude.txt")
    if not os.path.exists(path):
        return set()
    out = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                out.add(line)
    return out


def load_cards():
    p = os.path.join(DATA, "cards.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    return {k: v for k, v in d.items() if not k.startswith("_")} | {"_hidden": d.get("_hidden", [])}

def load_zh():
    p = os.path.join(DATA, "zh.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    return {k: v for k, v in d.items() if not k.startswith("_")}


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
          f"精选 {c['curated']}，自动 {c.get('auto', 0)}）")
    if c.get('pending_cards'):
        print(f"[radar] 其中 {c['pending_cards']} 条走自动摘要，写卡清单见 data/pending.md")
    for it in p["items"][:12]:
        print(f"  {it['star']:>5}★ {it['category']:<7} {it['id']}")
