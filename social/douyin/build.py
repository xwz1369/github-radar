import asyncio, json, os, subprocess
from PIL import Image, ImageDraw, ImageFont
import edge_tts

SRC, TMP = "shots", "build"   # SRC=页面截图原件，TMP=配音与分段中间件
os.makedirs(TMP, exist_ok=True)

W, H = 1080, 1920
FONT = "/system/fonts/NotoSansCJK-Regular.ttc"
REG, BOLD = 2, 262146
BG_TOP, BG_BOT = (11, 15, 20), (18, 25, 33)
WHITE, DIM, YEL, GREEN = (240, 245, 250), (130, 142, 155), (255, 205, 90), (63, 185, 80)

def font(sz, bold=False):
    return ImageFont.truetype(FONT, sz, index=BOLD if bold else REG)

def bg():
    im = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(im)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOT)))
    # 右上角一抹绿光，和站点同一套视觉
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for r in range(680, 0, -12):
        gd.ellipse([W - 180 - r, -260 - r // 2, W - 180 + r, -260 + r], fill=(0, int(46 * (1 - r / 700)), int(28 * (1 - r / 700))))
    return Image.blend(im, glow, 0.55)

def kicker(d):
    d.rounded_rectangle([96, 232, 96 + 300, 232 + 56], 28, fill=(24, 32, 40), outline=(38, 50, 60), width=2)
    d.text((96 + 26, 232 + 13), "GITHUB 雷达", font=font(26, True), fill=GREEN)
    d.text((96 + 300 + 22, 232 + 15), "过去 48 小时的新货", font=font(24), fill=DIM)

def rich(d, x, y, parts, sz, lh=None):
    f = font(sz, True)
    lh = lh or int(sz * 1.34)
    for text, color in parts:
        d.text((x, y), text, font=f, fill=color)
        x += int(d.textlength(text, font=f))
    return y + lh

def title_frame(lines, foot=""):
    im = bg(); d = ImageDraw.Draw(im); kicker(d)
    y = 700
    for parts in lines:
        y = rich(d, 96, y, parts, 96)
    if foot:
        d.text((96, 1560), foot, font=font(34), fill=DIM)
    return im

def shot_frame(png, caption, sub=""):
    im = bg(); d = ImageDraw.Draw(im); kicker(d)
    shot = Image.open(png).convert("RGB")
    tw = 820; th = int(shot.height * tw / shot.width)
    shot = shot.resize((tw, th), Image.LANCZOS)
    if th > 1000:
        shot = shot.crop((0, 0, tw, 1000))
    x, y = (W - tw) // 2, 340
    card = Image.new("RGB", (tw + 12, shot.height + 12), (30, 40, 50))
    card.paste(shot, (6, 6))
    mask = Image.new("L", card.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, card.width - 1, card.height - 1], 28, fill=255)
    im.paste(card, (x - 6, y - 6), mask)
    d.rounded_rectangle([x - 7, y - 7, x + tw + 6, y + shot.height + 6], 30, outline=(44, 58, 70), width=2)
    d.text((96, y + shot.height + 46), caption, font=font(42, True), fill=WHITE)
    if sub:
        d.text((96, y + shot.height + 106), sub, font=font(32), fill=DIM)
    return im

async def say(text, path):
    await edge_tts.Communicate(text, "zh-CN-YunxiNeural", rate="+15%").save(path)

def dur(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                         "-of", "csv=p=0", p]).strip())

SEGS = [
    ("刷 GitHub 你是不是也这样？", title_frame([[("刷 GitHub", WHITE)], [("你是不是", WHITE), ("也这样？", YEL)]]), None),
    ("榜单上全是三个月前就火的，点进去，热度早过了。",
     title_frame([[("榜单上全是", WHITE)], [("三个月前的", WHITE), ("爆款", YEL)], [("点进去，早凉了", DIM)]]), None),
    ("我做了个站，只抓过去四十八小时新建的仓库。",
     title_frame([[("我只抓", WHITE)], [("过去 48 小时", YEL)], [("新建的仓库", WHITE)]]), None),
    ("今天上架八十三个，每个都写了中文说明：这是干嘛的，一眼就懂。",
     shot_frame(f"{SRC}/cap_top.png", "83 个今日上架", "每个都配了中文说明，不用点进去猜"), None),
    ("好用榜那些，是我自己装过、确实用得下去的，一个都没凑数。",
     shot_frame(f"{SRC}/cap_useful.png", "好用榜 21 个", "我自己装过、用得下去的，不凑数"), None),
    ("点开还会告诉你，它要 Docker，还是下载就能用。",
     shot_frame(f"{SRC}/cap_detail.png", "点开就知道怎么装", "要 Docker、pip 安装，还是下载即用"), None),
    ("纯 Python 写的，开源免费，跑自己电脑上就行。",
     title_frame([[("开源免费", GREEN)], [("无数据库 · 无构建", WHITE)], [("python3 server.py", WHITE)], [("就能跑", DIM)]],
                 "开源免费 · GitHub 上搜得到"), None),
]

async def main():
    clips, audios = [], []
    for i, (text, frame, _) in enumerate(SEGS):
        mp3 = f"{TMP}/seg{i}.mp3"; await say(text, mp3)
        d = dur(mp3) + 0.45
        png = f"{TMP}/seg{i}.png"; frame.save(png)
        mp4 = f"{TMP}/seg{i}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", png,
                        "-t", f"{d:.2f}", "-vf",
                        "zoompan=z='min(zoom+0.00035,1.05)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30,format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", mp4], check=True)
        clips.append(mp4); audios.append((mp3, d)); print(f"seg{i} {d:.2f}s {text[:12]}")

    for i, (mp3, d) in enumerate(audios):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3,
                        "-af", f"apad=whole_dur={d:.2f}", "-c:a", "aac", "-b:a", "128k", f"{TMP}/a{i}.m4a"], check=True)
    with open(f"{TMP}/alist.txt", "w") as f:
        for i in range(len(audios)):
            f.write(f"file 'a{i}.m4a'\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{TMP}/alist.txt",
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,apad=pad_dur=0.4", "-c:a", "aac", "-b:a", "128k", f"{TMP}/voice.m4a"], check=True)
    with open(f"{TMP}/vlist.txt", "w") as f:
        for c in clips:
            f.write(f"file '{os.path.basename(c)}'\n")   # 清单在 TMP 内，路径相对清单目录
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{TMP}/vlist.txt",
                    "-c", "copy", f"{TMP}/video.mp4"], check=True)
    print("total", dur(f"{TMP}/video.mp4"))

asyncio.run(main())
