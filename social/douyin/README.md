# 抖音成片素材

这个目录是用来做「GitHub 雷达」推广短视频的。成品已经发布过，这里保留可复现的源料。

## 目录

| 路径 | 说明 |
| --- | --- |
| `build.py` | 主脚本：合成 7 段画面 → edge-tts 配音 → ffmpeg 拼接 → `final.mp4` |
| `cover.py` | 生成封面 `cover.png` |
| `final.mp4` | 成片（1080×1920，约 33 秒，无字幕烧录、无人声以外音效） |
| `cover.png` | 竖版封面 |
| `caption.md` | 发布用的标题、正文、话题标签 |
| `shots/` | 站点页面截图原件（`cap_top.png` / `cap_useful.png` / `cap_detail.png` / `cap_scroll.png`） |
| `build/` | 配音 mp3、分段 mp4、中间帧，可随时删除后重新生成（不进版本库） |

## 重新生成

```bash
pip install edge-tts
python3 build.py
python3 cover.py       # 可选，重画封面
```

依赖：`ffmpeg`、`ffprobe`、`Pillow`、`edge-tts`；中文字体走 `/system/fonts/NotoSansCJK-Regular.ttc`（Android 自带）。

## 口径

- 画面里不出现网址链接，只在口播里说「GitHub 上搜得到」。
- 数字跟着站点走：卡片数、好用榜条数以页面当时为准，重做视频前先核对 `data/repos.json`。
- 不使用绝对化承诺（「最好」「第一」），平台规则与广告法都不允许。
