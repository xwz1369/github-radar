"""把站点打成单个 HTML 文件：不依赖服务、不需要联网，双击就开。

为什么需要它：这个站点平时靠 `python3 server.py` 常驻，手机系统清理后台后进程就没了，
每次都要重新拉起。离线包把数据直接塞进 HTML 里，看榜单这件事不再依赖任何进程。

用法：先确保服务在跑（脚本要抓 /api/*），然后
    python3 build_offline.py
产出 dist/radar-offline.html，并复制一份到 /sdcard/Download/DSH-Go/github-radar.html。
数据是抓取那一刻的快照，日期会写在页面上（离线包没有「刷新」能力，投票也不会真的记下来）。
"""
import json
import os
import shutil
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
API = os.environ.get("RADAR_API", "http://127.0.0.1:8848")
OUT_DIR = os.path.join(ROOT, "dist")
OUT = os.path.join(OUT_DIR, "radar-offline.html")
PHONE_COPY = "/sdcard/Download/DSH-Go/github-radar.html"


def get(path):
    with urllib.request.urlopen(API + path, timeout=20) as r:
        return json.load(r)


def build():
    feed = get("/api/feed")
    useful = get("/api/useful")
    status = get("/api/status")

    index = dict((it["id"], it) for it in (feed.get("items") or []) + (useful.get("items") or []))
    data = {
        "status": status,
        "feed": feed,
        "useful": useful,
        "detail": {k: dict(v, readme="") for k, v in index.items()},
        "snapshot_at": feed.get("meta", {}).get("generated_at", ""),
    }

    shim = """
<script>
/* 离线包：拦掉 /api/*，全部用文件里内嵌的快照回答。 */
window.__RADAR__ = %s;
(function () {
  var D = window.__RADAR__;
  var nativeFetch = window.fetch.bind(window);   // 站外的 CDN（如 jsDelivr）要放行
  var replies = {
    '/api/status': function () { return D.status; },
    '/api/feed': function () { return D.feed; },
    '/api/useful': function () { return D.useful; }
  };
  window.fetch = function (url, opt) {
    var s = String(url), q = s.indexOf('?') >= 0 ? s.slice(s.indexOf('?') + 1) : '';
    var path = s.split('?')[0];
    if (path.indexOf('/api/') < 0) return nativeFetch(url, opt);
    var body, code = 200;
    if (/\\/api\\/repo$/.test(path)) {
      var id = decodeURIComponent((q.match(/id=([^&]*)/) || [])[1] || '');
      body = D.detail[id];
      if (!body) { body = { error: '离线包里没有这条' }; code = 404; }
    } else if (replies[path]) {
      body = replies[path]();
    } else if (/\\/api\\/readme$/.test(path)) {
      body = '';            // 让前端去 jsDelivr 取原文，而不是拿到一段错误 JSON
    } else if (/\\/api\\/(vote|suggest|refresh)$/.test(path)) {
      body = { ok: true, offline: true, message: '离线包不联网，这一下没记下来' };
    } else {
      body = { error: '离线包里没有这个接口' };
      code = 404;
    }
    return Promise.resolve(new Response(JSON.stringify(body), {
      status: code, headers: { 'Content-Type': 'application/json' }
    }));
  };
})();
</script>
""" % json.dumps(data, ensure_ascii=False)

    html = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
    css = open(os.path.join(ROOT, "web", "style.css"), encoding="utf-8").read()
    js = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()

    html = html.replace('<link rel="stylesheet" href="/style.css">',
                        "<style>\n" + css + "\n</style>")
    html = html.replace('<script src="/app.js"></script>', shim + "<script>\n" + js + "\n</script>")

    # 离线包里加一条横幅，说清这是哪天的快照
    stamp = data["snapshot_at"].replace("T", " ")[:16]
    banner = ('<div id="offlineTip" style="position:fixed;left:0;right:0;bottom:0;z-index:60;'
              'background:#1d2330;border-top:1px solid #2c3444;color:#8b98ab;font-size:11.5px;'
              'padding:6px 12px;text-align:center;font-family:inherit">'
              '离线快照 · ' + stamp + ' 采集 · 榜单不会自己更新</div>')
    html = html.replace("</body>", banner + "\n</body>")

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)
    size = os.path.getsize(OUT)
    print("已生成 %s（%.0f KB）" % (OUT, size / 1024))

    if os.path.isdir(os.path.dirname(PHONE_COPY)):
        shutil.copy(OUT, PHONE_COPY)
        print("已复制到 " + PHONE_COPY)
    return OUT


if __name__ == "__main__":
    build()
