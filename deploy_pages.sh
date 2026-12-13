#!/bin/sh
# 更新公网静态版：重新抓快照 → 打包单文件 → 推到 gh-pages
# 页面地址 https://xwz1369.github.io/github-radar/
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
cd "$SRC"
./start.sh > /dev/null 2>&1 || true
python3 build_offline.py

WT=/tmp/ghp-pages
rm -rf "$WT"
git worktree prune
rm -rf "$WT"
git branch -D gh-pages-tmp >/dev/null 2>&1 || true
git worktree add --detach "$WT" > /dev/null
cd "$WT"
git checkout -q --orphan gh-pages-tmp
cp "$SRC/dist/radar-offline.html" index.html
touch .nojekyll
git add -A
git -c user.email=xwz1369@users.noreply.github.com -c user.name=xwz1369 \
    commit -qm "静态快照 $(date '+%Y-%m-%d %H:%M')"
git push -q -f origin HEAD:gh-pages
echo "已更新：https://xwz1369.github.io/github-radar/"
