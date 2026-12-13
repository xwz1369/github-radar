# GitHub 雷达

> 每天早上花三分钟，看完今天值得看的开源项目。

GitHub 上每天新建的仓库有上千个，能用的没几个。官方 Trending 只告诉你「谁在涨」，不告诉你「这东西能不能装、适不适合你」；awesome 表很全，但半年不更新一次。

这个站点只做一件事：**把过去 48 小时新冒出来的仓库筛一遍，按「有没有可能真用得上」排给你看**，每个都配一句人话说明、分类、难度、涨星速度；外加一个只要「反复用得上的老仓库」的年度好用榜，以及一票一票投出来的「好用」信号。

单人自建，纯 Python 标准库 + 原生 JS，没有数据库，没有构建步骤，没有 npm install。

<p>
  <img src="docs/screens/daily.webp" width="31%" alt="今日新增">
  <img src="docs/screens/useful.webp" width="31%" alt="好用榜">
  <img src="docs/screens/detail.webp" width="31%" alt="详情页">
</p>

## 它解决的三个具体问题

1. **「这仓库到底是干嘛的」**：英文描述常常一句话带过，或者干脆没有。站点给每个项目补中文标题、用途说明、适合谁。
2. **「我能装得起来吗」**：详情页有一行部署判断——`要 Docker（一条命令拉起）` / `装个运行时就能跑` / `下载即用（有现成安装包）`，从 README 里读出来，不用你自己翻。
3. **「值不值得看」**：star 只代表热度。所以卡片上同时给涨星增量、最近推送日期、以及本站的「好用 / 不好用」票数——三者不混为一谈。

## 三个视图

**今日新增**：过去 48 小时新建、star 过 15 的仓库，去噪（招聘、课程作业、空壳仓库）后按热度排。支持分类筛选、关键词搜索、三种排序（热度 / 好用 / 最新）。

**好用榜**：不按时间筛，只收长期反复用得上的项目（当前 31 个，人工挑选）。「好用」排序把投票分、人工认可、近期活跃度合起来算，star 只占零头——避免大仓库永远霸榜。

**详情页**：渲染仓库 README（本地缓存，不每次打 GitHub），并给出部署方式、语言、star、最近更新、GitHub 直链。右下角还有个「提建议」入口，收集的意见每月复审一次，采纳的会真的改。

## 快速开始

只需要 Python 3（标准库，无第三方依赖）：

```bash
git clone https://github.com/xwz1369/github-radar && cd github-radar
python3 radar.py 48     # 采集一次：过去 48 小时、star > 15
python3 server.py       # 打开 http://127.0.0.1:8848
```

每天自动更新（采集完刷新页面即可，不用重启）：

```cron
0 8 * * * cd /path/to/github-radar && /usr/bin/python3 radar.py 48 >> data/cron.log 2>&1
```

端口、监听地址、代理信任都用环境变量：

```bash
RADAR_PORT=9000 RADAR_HOST=0.0.0.0 RADAR_TRUST_PROXY=1 python3 server.py
```

默认只听 `127.0.0.1`。要给别的设备看才设 `RADAR_HOST=0.0.0.0`；放在 nginx / Cloudflare 后面才设 `RADAR_TRUST_PROXY=1`，否则代理头可伪造、限流形同虚设。

## 搜索与分享链接

搜索框里的字会写进地址栏，链接可以直接发给别人：

| 链接 | 打开后 |
| --- | --- |
| `?q=剪贴板` | 已填好关键词并显示结果 |
| `?q=pdf&sort=useful` | 按好用度排好序的结果 |
| `?view=useful` | 直接进好用榜 |
| `?repo=owner/name` | 直接弹出这个仓库的详情页 |

浏览器的返回键会关掉详情页，不会把整站退回上一页。

过滤和排序都在浏览器里算：静态托管的那份、离线单文件、本机服务，三处行为一致。
早先版本把关键词交给 `/api/feed?q=` 处理，静态版没有后端，于是搜索框打了字却没反应——这是这一节存在的起因。

## 自建反代（可选，最稳的一条路）

公共镜像都是别人维护的，随时可能失效。自己起一个 Cloudflare Worker，五分钟，免费额度每天 10 万次请求，够个人用。

1. 登录 Cloudflare → Workers & Pages → Create → Worker，起个名字，比如 `gh-mirror`。
2. 把 `workers/github-mirror.js` 的全文粘进编辑器，Deploy。
3. 记下地址（形如 `https://gh-mirror.你的账号.workers.dev`），打开本站页脚「用自己的镜像」填进去。

填完刷新页面，详情页的「镜像打开」就会优先走你自己的反代。留空并确定 = 恢复公共镜像。

也可以用命令行：

```bash
npm i -D wrangler
npx wrangler deploy workers/github-mirror.js --name gh-mirror
```

这个 Worker 只放行 `github.com`、`raw.githubusercontent.com`、`codeload.github.com`、`objects.githubusercontent.com` 四个域，不是通用开放代理——放开的话别人的站点会挂在你域名下刷流量，账单和风险都算你的。路径写法与公共反代一致（`/<完整 github 链接>`），也支持 `/owner/repo` 简写。

页脚入口只是把地址存进浏览器本地（`localStorage` 的 `radar_mirror`），不上传任何地方，换设备要重填一次。

## 三种打开方式

| 方式 | 地址 | 适合 |
| --- | --- | --- |
| 本机服务 | `http://127.0.0.1:8848` | 自己电脑上看，数据实时 |
| 局域网 | `RADAR_HOST=0.0.0.0 ./start.sh` 后访问 `http://<本机内网IP>:8848` | 同一 Wi-Fi 下的手机、平板 |
| 公网静态版 | `https://xwz1369.github.io/github-radar/` | 发给别人看；是快照，投票与刷新不可用 |
| 离线单文件 | `dist/radar-offline.html`（也复制到手机 Download/DSH-Go/） | 完全断网；数据打包在文件里 |
| 离线单文件 | `python3 build_offline.py` 生成的 `dist/radar-offline.html` | 断网演示、拷到别的设备直接双击打开 |

静态版与离线包里投票按钮会退化成只读：没有后端就没有投票，这一点在页面上不隐藏。

## 国内网络下打不开，怎么办

GitHub 在国内时通时不通，用户卡住的地方通常不是「站点没打开」，而是「点进仓库页白屏 / 报 Oops」。所以站点把两件事拆开了：**看内容不依赖跳转，跳转失败有备用路径**。

| 场景 | 页面上怎么走 |
| --- | --- |
| README 想看 | 详情页直接渲染：先读本站缓存的 README，取不到就退到 jsDelivr 的 GitHub 镜像（`cdn.jsdelivr.net/gh/<owner>/<repo>@main/README.md`），离线单文件里同样有效 |
| 要 star / 提 issue | 详情页三个按钮：「打开 GitHub」（直连）、「镜像打开」、「复制链接」 |
| 「镜像打开」怎么选 | 点击时并发探测 5 个公共反代，**按清单顺序**取第一个通的，不按响应快慢挑 |
| 所有镜像都不通 | 自动把 `https://github.com/<owner>/<repo>` 复制到剪贴板，换网络或换客户端打开 |

镜像清单（顺序即优先级）：

```
https://gh-proxy.com/https://github.com/<id>      反代，实测可用
https://ghfast.top/https://github.com/<id>        反代
https://ghproxy.net/https://github.com/<id>       反代
https://hub.gitmirror.com/https://github.com/<id> 反代
https://kkgithub.com/<id>                          整站镜像，排在最后
```

前四条是把原始链接当参数转发，目标仓库存在与否由 GitHub 回答，所以路径一定对；最后一条是整站镜像，未收录的仓库会返回 404，因此即便它响应更快也排在后面。

**两条边界，写在这里免得被当成 bug：**

1. 镜像都是第三方公共服务，随时可能失效；失效时「镜像打开」会自动跳过它，页面不会因此白屏。
2. 探测只能判断「这个域名连得上」，判断不了「这个仓库在你的网络里能不能加载完整页面」。要完全可控，就自己反代：Cloudflare Worker 里把 `https://github.com/` 换成自己的域名转发一次，把地址填进 `web/app.js` 的 `MIRRORS` 数组第一位即可。

站点自身若被墙（`github.io` 域名在国内不稳定），可以直接用离线单文件 `dist/radar-offline.html`，或把同一个文件放到任意能访问的静态托管上——它不依赖后端、不依赖 GitHub。

## 数据从哪来（不花钱）

| 用途 | 来源 | 说明 |
| --- | --- | --- |
| 候选仓库 | GitHub Search API | 每次采集 1–2 次请求，远低于配额 |
| 中文说明 | `data/cards.json` 人工整理 | 只给值得读的项目写，其余保留英文 |
| star 走势 | `data/history/YYYY-MM-DD.json` 每日快照 | 少于两次快照就不画线，不编数字 |
| 好用榜 star | 仓库页内嵌 JSON（`stargazerCount`） | 不吃 API 配额，失败才退回 API |
| 部署方式 | 已缓存的 README 文本 | 关键词判断，不额外抓取 |
| 投票 | 本地 `data/votes.json` | 本站信号，与 GitHub star 分开显示 |

## 目录结构

| 路径 | 作用 |
| --- | --- |
| `radar.py` | 采集 → 去噪 → 分类定级 → 合并人工卡 → 写 `data/repos.json` |
| `server.py` | 静态页 + `/api/feed`、`/api/useful`、`/api/repo`、`/api/readme`、`/api/vote`、`/api/suggest`、`/api/refresh` |
| `review.py` | 建议箱复审工具（`--cats` 可看分类漂移） |
| `REVIEW-POLICY.md` | 建议被采纳 / 不采纳的判定标准 |
| `data/cards.json` | 今日新增的人工卡（标题 / 说明 / 适合谁 / 分类），`_hidden` 是打回名单 |
| `data/useful.json` | 好用榜清单 |
| `data/votes.json` · `data/history/` | 投票记录、每日 star 快照 |
| `check_cards.py` | 自检：榜上有条目没写中文卡就报错退出（`--rebuild` 连好用榜一起查） |
| `build_offline.py` | 把当前数据打包成单文件 `dist/radar-offline.html`，断网也能看 |
| `start.sh` | 一键启动：已在跑就只打印地址，没跑才拉起 |
| `deploy_pages.sh` | 重新抓快照 → 打包 → 推 `gh-pages`，更新公网静态版 |
| `social/douyin/` | 推广短视频的脚本、素材与成品，见目录内 README |
| `web/` | 前端：暗色雷达风、移动优先、详情弹层渲染 README |
| `docs/DEVLOG.md` | 工程日志：每轮复查改了什么、哪些判断后来推翻了 |

## 数据文件里哪些进仓库

`data/` 大部分是运行期产物，不进版本库（投票、star 快照、README 缓存、建议箱、采集结果）。只有两份人工整理的种子数据会跟着仓库走：

- `data/cards.json` —— 今日新增的中文卡片（标题 / 说明 / 适合谁 / 分类）
- `data/useful.json` —— 好用榜清单

克隆下来直接 `python3 server.py` 就能看到带中文说明的界面；不想用我这份，删掉它们照样能跑，只是卡片回到英文原文。想加自己的：改这两份 JSON，或在页面上提建议等每月复审。

## 接口

```
GET  /api/feed?q=&cat=&sort=star|useful|new
GET  /api/useful?q=&cat=&sort=star|useful
GET  /api/repo?id=owner/name
GET  /api/readme?id=owner/name
GET  /api/status
POST /api/vote    {"id":"owner/name","dir":1|-1,"dev":"<uuid>"}
POST /api/suggest {"text":"...","page":"daily|useful"}
POST /api/refresh            # 仅 loopback 或带 X-Radar-Key；后台跑，立刻回 202
```

## 已知局限（写在这里，免得被当成 bug 提）

- **单人站点，没有账号体系**。投票去重靠「IP + 浏览器设备 id」，清掉本地存储就能再投一次。要更严就得引入登录，那是另一个产品。
- **分类靠关键词词表**，中文词表只覆盖见过的那批数据，新领域会有项目掉进「其他」。每月复审时跑 `python3 review.py --cats` 顺手补词，不追 0。
- **涨星要攒数据**。刚部署时没有历史快照，卡片上不显示增量，跑几天才有曲线。
- **没写卡的不上榜**。`radar.py` 构建时会剔除没有中文卡的条目，并把它们写进 `data/pending.md` 排队等人补；`check_cards.py` 在有缺卡时直接报错。宁可少上几条，也不拿未整理的半成品充数，更不用机器翻译顶替整理。
- **榜单只有 48 小时窗口**。想要更长周期的，改 `radar.py 48` 里的小时数即可，但窗口越长噪声越多。

## 设计上的取舍

完整的工程日志（三轮复查、被推翻的判断、踩过的坑）在 [docs/DEVLOG.md](docs/DEVLOG.md)。几个关键决定摘出来：

- **不做账号、不做评论、不做在线试用**：站点职责是「帮你更快判断一个项目好不好用」，超出这条就变成另一个产品。
- **默认不引入新的数据抓取源**，除非结论能从已缓存数据推导（比如部署方式），或者能替代相当一部分人工判断。
- **收录标准和展示顺序是两件事**：噪声和黑名单是硬门槛；「没有描述」这类信息不足只在采集阶段降权，进了候选还得写好中文卡才允许出现在榜上。
- **失败要看得见**：采集失败、数据超过 26 小时没更新、某份 JSON 读不出来，页面顶部挂黄条，不假装一切正常；文件修好，黄条自己消失。

## 版权与来源

代码、样式、中文卡片文案、站点文案与文档由作者（xwz1369）撰写；仓库列表、star 数、描述等字段来自 GitHub 公开数据，版权归各仓库作者。首次公开发布于 2026-12-13，提交 `0bd4f29`，时间与文件指纹记录在 [docs/PROVENANCE.txt](docs/PROVENANCE.txt)。若在其他地方看到本项目被抹去署名后宣称为原创，可对照该文件与本页的提交历史。

页面里带一处不可见的来源标记（`radar-origin:xwz1369/github-radar`），用于在他人整站搬运时快速确认出处；它不采集任何访客信息。

## 来源、商标与免责

- **数据**：仓库名称、描述、star、更新时间等来自 GitHub 公开接口与其公开页面，版权归各仓库作者；本站只做简介与跳转，不转载源码、不提供下载。
- **中文说明**：卡片上的中文简介、适用人群、上手难度、部署方式由本站依据仓库 README 与实测整理，属二次整理；如原作者认为表述不当，可在仓库提 issue 要求改写或下架。
- **商标**：本项目为个人自建的非官方工具，与 GitHub 公司无隶属或合作关系；「GitHub」名称与标识归 GitHub, Inc. 所有，本站仅在描述性范围内使用。
- **抓取**：只读取公开页面与公开接口，遵守 robots.txt，单日请求量在百次量级，不做绕过限制的抓取。
- **页面免责**：以上四点同样写在站点页脚，读者在页面上能直接看到。

## 许可证

MIT，见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。
