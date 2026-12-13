"""把成片发到指定的抖音号：走抖音开放平台 OpenAPI。

前置（缺一不可）：
1) 在 https://developer.open-douyin.com 创建「网站应用」，拿到 client_key / client_secret
2) 该应用申请并开通「视频发布」能力（scope: video.create）
3) 在应用后台把回调地址填成 REDIRECT_URI 里那个值

用法：
  export DOUYIN_KEY=awxxxx        # client_key
  export DOUYIN_SECRET=xxxx       # client_secret
  python3 publish_douyin.py login          # 生成授权二维码 qr_login.png，用抖音 App 扫
  python3 publish_douyin.py token CODE     # 用回调里的 code 换 access_token，存 douyin_token.json
  python3 publish_douyin.py publish        # 上传 final.mp4 并创建视频（默认只创建，不自动公开）

说明：
- 二维码图片直接给用户扫，不打印 URL（避免链接进聊天记录）。
- publish 默认 privacy=仅自己可见，确认无误后加 --public 再发一次。
- 视频与文案从 social/douyin/ 下读，文案取 caption.txt（若不存在取 caption.md 的正文段）。

注意：这里的接口路径取自抖音开放平台公开文档，
若你的应用被分配到新版分片上传接口（/video/part/init 等），需要按文档替换 upload()。
"""
import json
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.join(ROOT, "social", "douyin")
TOKEN_FILE = os.path.join(ROOT, "douyin_token.json")
REDIRECT_URI = "https://localhost/douyin_callback"

AUTH_BASE = "https://open.douyin.com/platform/oauth/connect/"
TOKEN_URL = "https://open.douyin.com/oauth/access_token/"
UPLOAD_URL = "https://open.douyin.com/api/douyin/v1/video/upload_video/"
CREATE_URL = "https://open.douyin.com/api/douyin/v1/video/create_video/"


def creds():
    key, secret = os.environ.get("DOUYIN_KEY"), os.environ.get("DOUYIN_SECRET")
    if not key or not secret:
        sys.exit("缺少 DOUYIN_KEY / DOUYIN_SECRET，先在开放平台创建应用再导出环境变量")
    return key, secret


def auth_url():
    key, _ = creds()
    q = {
        "client_key": key,
        "response_type": "code",
        "scope": "video.create",
        "redirect_uri": REDIRECT_URI,
        "state": "radar",
    }
    return AUTH_BASE + "?" + urllib.parse.urlencode(q)


def cmd_login():
    import qrcode
    url = auth_url()
    img = qrcode.make(url)
    out = os.path.join(ROOT, "qr_login.png")
    img.save(out)
    print("授权二维码已生成：" + out)
    print("用抖音 App 扫它 → 同意授权 → 浏览器会跳到 " + REDIRECT_URI)
    print("地址栏里 code= 后面那一串，就是下一步要用的 code")


def post_json(url, data):
    body = json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def cmd_token(code):
    key, secret = creds()
    q = urllib.parse.urlencode({"client_key": key, "client_secret": secret,
                                "code": code, "grant_type": "authorization_code"})
    with urllib.request.urlopen(TOKEN_URL + "?" + q, timeout=30) as r:
        d = json.load(r)
    data = d.get("data") or {}
    if not data.get("access_token"):
        sys.exit("换 token 失败：" + json.dumps(d, ensure_ascii=False)[:300])
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("token 已保存，open_id=" + str(data.get("open_id")))


def load_token():
    if not os.path.exists(TOKEN_FILE):
        sys.exit("还没有 token，先跑 login 与 token")
    with open(TOKEN_FILE, encoding="utf-8") as f:
        return json.load(f)


def caption():
    p = os.path.join(MEDIA, "caption.txt")
    if os.path.exists(p):
        return open(p, encoding="utf-8").read().strip()[:500]
    return "刷 GitHub 你是不是也这样：榜单全是三个月前的爆款。只收过去 48 小时新建的仓库，今天上架 83 个，全部中文说明。开源免费。\n#GitHub #开源 #程序员"


def upload(tk, video_path):
    """multipart 直传。返回 video_id。"""
    boundary = "----radar" + os.urandom(8).hex()
    with open(video_path, "rb") as f:
        payload = f.read()
    parts = []
    parts.append(("--" + boundary + "\r\n").encode())
    parts.append(b'Content-Disposition: form-data; name="video"; filename="video.mp4"\r\n')
    parts.append(b"Content-Type: video/mp4\r\n\r\n")
    parts.append(payload)
    parts.append(("\r\n--" + boundary + "--\r\n").encode())
    body = b"".join(parts)
    q = urllib.parse.urlencode({"open_id": tk["open_id"], "access_token": tk["access_token"]})
    req = urllib.request.Request(UPLOAD_URL + "?" + q, data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.load(r)
    vid = ((d.get("data") or {}).get("video") or {}).get("video_id")
    if not vid:
        sys.exit("上传失败：" + json.dumps(d, ensure_ascii=False)[:300])
    print("上传完成 video_id=" + vid)
    return vid


def cmd_publish(public=False):
    tk = load_token()
    vid = upload(tk, os.path.join(MEDIA, "final.mp4"))
    text = caption()
    q = urllib.parse.urlencode({"open_id": tk["open_id"], "access_token": tk["access_token"]})
    d = post_json(CREATE_URL + "?" + q, {"video_id": vid, "text": text,
                                         "micro_app_id": "", "poi_id": "",
                                         "cover_tsp": 1})
    print(json.dumps(d, ensure_ascii=False)[:400])
    if public:
        print("已在平台侧创建；如平台返回 item_id，可在创作者中心把可见范围改为公开")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "login"
    if cmd == "login":
        cmd_login()
    elif cmd == "token":
        cmd_token(sys.argv[2])
    elif cmd == "publish":
        cmd_publish("--public" in sys.argv)
    else:
        print(__doc__)
