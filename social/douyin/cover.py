from build import bg, font, kicker, W, H, WHITE, DIM, YEL, GREEN
from PIL import ImageDraw
im = bg(); d = ImageDraw.Draw(im); kicker(d)
y = 620
for parts, sz in (([[("别再瞎刷", WHITE)], [("GitHub", YEL)]], 104),
                  ([[("过去 48 小时的", WHITE)], [("新仓库", YEL)]], 104)):
    for line in parts:
        rich_y = y
        x = 96
        f = font(sz, True)
        for t, c in line:
            d.text((x, rich_y), t, font=f, fill=c); x += int(d.textlength(t, font=f))
        y += int(sz * 1.3)
d.text((96, 1120), "83 个今日上架 · 全部中文说明", font=font(40, True), fill=WHITE)
d.text((96, 1188), "好用榜 21 个 · 自己装过才上榜", font=font(36), fill=DIM)
d.text((96, 1600), "开源免费 · 无数据库 · 无构建", font=font(34), fill=GREEN)
im.save("cover.png")
print("cover ok")
