'use strict';
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => n == null ? '—' : n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n);

const VIEWS = {
  daily: {
    sub: '每天 08:00 更新 · 过去 7 天新建的仓库',
    title: '别再瞎逛 GitHub 了',
    hero: '把新冒出来的开源仓库过一遍：先挑出新鲜的，再把英文简介翻成中文，最后把真好用的标成「精选」。',
    ph: '搜你想解决的问题，比如 剪贴板 / PDF / 越狱',
    foot: '数据来自 GitHub Search API · 每一步都标清楚：精选=人工挑过并写了用途，机翻=英文简介已翻成中文，自动=机器摘要 · GitHub 打不开时，详情页可用「镜像打开」或复制链接',
    api: '/api/feed',
  },
  useful: {
    sub: '不按创建时间筛 · 只收反复用得上的那些',
    title: '真正用得上的，留在这里',
    hero: '老仓库也值得被翻出来：这里收的是长期好用、经得起用的东西。',
    ph: '找你想要的能力，比如 PDF / 传文件 / 笔记 / 录屏',
    foot: '好用榜由人工挑选 · star 数实时从 GitHub 读取，读不到就不显示',
    api: '/api/useful',
  },
};

const state = { view: 'daily', q: '', cat: '全部', sort: 'star' };
const voted = JSON.parse(localStorage.getItem('radar_voted') || '{}');
// GitHub 在国内经常连不上。做法是社区通用的那套：把原始链接套一层公共反代，
// 再多备几个，点击时并发探测、谁先通就跳谁；全都不通则退回复制链接。
const MIRRORS = [
  (id) => `https://gh-proxy.com/https://github.com/${id}`,
  (id) => `https://ghfast.top/https://github.com/${id}`,
  (id) => `https://ghproxy.net/https://github.com/${id}`,
  (id) => `https://hub.gitmirror.com/https://github.com/${id}`,
  (id) => `https://kkgithub.com/${id}`,
];
const MIRROR_CACHE = new Map();

// 自己搭反代（Cloudflare Worker）的人，把地址填进页脚「用自己的镜像」，
// 存在本地，排在公共镜像前面——公共镜像会失效，自建的那条不会。
function customMirror() {
  return (localStorage.getItem('radar_mirror') || '').trim().replace(/\/+$/, '');
}

function mirrorUrls(id) {
  const list = MIRRORS.map((f) => f(id));
  const c = customMirror();
  return c ? [`${c}/https://github.com/${id}`, ...list] : list;
}

function probe(url, ms = 2000) {
  return new Promise((resolve) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => { ctrl.abort(); resolve(false); }, ms);
    fetch(url, { mode: 'no-cors', signal: ctrl.signal, cache: 'no-store' })
      .then(() => { clearTimeout(timer); resolve(true); })
      .catch(() => { clearTimeout(timer); resolve(false); });
  });
}

async function pickMirror(id) {
  if (MIRROR_CACHE.has(id)) return MIRROR_CACHE.get(id);
  const urls = mirrorUrls(id);
  // 并发探测、按清单顺序取第一个通的：整站镜像（如 kkgithub）对没收录的仓库会返回 404，
  // 所以真正的反代必须排在前面，不能谁先回包就用谁。
  const oks = await Promise.all(urls.map((u) => probe(u)));
  const idx = oks.indexOf(true);
  const hit = idx >= 0 ? urls[idx] : null;
  MIRROR_CACHE.set(id, hit);
  return hit;
}
const DEV = (() => {
  let d = localStorage.getItem('radar_dev');
  if (!d) { d = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)); localStorage.setItem('radar_dev', d); }
  return d;
})();

function setView(v) {
  // 切榜要连关键词一起清掉：否则在「今日新增」搜了 iOS 再点「好用榜」，
  // 会拿旧关键词去过滤另一份数据，结果是整页空白，看着像榜单坏了。
  state.view = v; state.cat = '全部'; state.sort = 'star'; state.q = '';
  const qBox = $('#q');
  if (qBox) qBox.value = '';
  const c = VIEWS[v];
  $('#brandSub').textContent = c.sub;
  $('#heroTitle').textContent = c.title;
  $('#heroSub').textContent = c.hero;
  $('#q').placeholder = c.ph;
  $('#footNote').textContent = c.foot;
  document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('on', b.dataset.view === v));
  document.querySelectorAll('.sortbtns button').forEach((b) => b.classList.toggle('on', b.dataset.sort === 'star'));
  const tBtn = document.querySelector('.sortbtns button[data-sort=new]');
  if (tBtn) tBtn.style.display = v === 'useful' ? 'none' : '';
  if (v === 'useful') state.sort = 'star';
  load();
}

// 数据只取一次全量，搜索/分类/排序都在前端算。
// 原因：静态托管（gh-pages）和离线单文件没有后端，`?q=` 过去是发给 /api/feed 的，
// 在那边等于被忽略——搜索框打了字却没反应。现在三种部署方式行为一致。
const CACHE = { daily: null, useful: null };

// 与 server.py 的 SYNONYM 同一张表：中文词必须能搜到英文写法的仓库，
// 否则「剪贴板」「越狱」这种词在英文项目上永远打不中。前端本地过滤后，这张表得跟着搬过来。
const SYNONYM = {
  'pdf': ['pdf'], '剪贴板': ['clipboard', '剪贴板'], '翻译': ['translat', '翻译'],
  '桌面': ['desktop', '桌面'], '美化': ['theme', 'widget', '美化', '外观'],
  '语音': ['tts', 'voice', '语音'], '视频': ['video', '视频'], '写作': ['writ', '写作', 'note'],
  '监控': ['monitor', '监控'], '下载': ['download', '下载'], '游戏': ['game', '游戏'],
  '越狱': ['jailbreak', 'sandbox', '越狱'], '代理': ['proxy', '代理'], '模型': ['model', '模型', 'llm'],
  '图片': ['image', 'photo', '图片'], '备份': ['backup', '备份'], '搜索': ['search', '搜索'],
  '笔记': ['note', '笔记', 'logseq', 'obsidian'], '相册': ['photo', '相册', 'immich'],
};

// 返回若干组：组内是「或」（搜 越狱 要能命中写 jailbreak 的英文仓库），
// 组间是「与」（搜 剪贴板 备份 才要求两样都沾）。与 server.py 的 tokens() 同义。

// 整句口语：分词之后每个词都太长，跟仓库文本永远对不上。
// 这类话按「一句话 = 一组同义词」处理，命中任意一项就算匹配。
const PHRASE = {
  '不想装环境': ['docker', '装', '安装', 'deploy', '部署', '本地', '一键', 'install', 'container', 'local'],
  '不用装环境': ['docker', '装', '安装', 'deploy', '部署', '本地', '一键', 'install', 'container', 'local'],
  '不想折腾': ['一键', 'docker', 'install', 'deploy', '开箱即用', 'local', 'standalone'],
  '免安装': ['standalone', 'portable', '单文件', 'offline', 'local', '免'],
  '开箱即用': ['docker', '一键', 'install', 'deploy', 'self-host'],
  '本地部署': ['local', '本地', 'deploy', 'docker', 'self-host'],
  '一键部署': ['docker', '一键', 'deploy', 'install', 'compose'],
  '不用登录': ['local', 'offline', '本地', '免'],
};

function tokenize(q) {
  const compact = (q || '').replace(/\s+/g, '').toLowerCase();
  if (PHRASE[compact]) return [PHRASE[compact]];
  const parts = (q || '').trim().toLowerCase().split(/[\s,，、/]+/).filter(Boolean);
  return parts.map((t) => [...new Set([t].concat(SYNONYM[t] || []))]);
}

function matches(it, groups) {
  if (!groups.length) return true;
  const h = hay(it);
  return groups.every((g) => g.some((t) => h.includes(t)));
}

function hay(it) {
  return [it.id, it.name, it.title_zh, it.title, it.desc_zh, it.desc, it.desc_en, it.why,
    it.category, it.cat, it.lang, it.audience, (it.topics || []).join(' ')]
    .filter(Boolean).join(' ').toLowerCase();
}

// 与 server.py 的 useful_score 保持一致：投票 > 人工筛过 > star 热度 > 近期活跃
function localUsefulScore(it) {
  const v = it.votes || {};
  const score = (v.score || 0) * 3;
  const curated = it.curated ? 3 : 0;
  const star = Math.min((it.star || 0) / 100000, 1) * 0.5;
  let fresh = 0.5;
  const p = String(it.updated || it.pushed || '').slice(0, 10);
  if (p) {
    const days = (Date.now() - new Date(p + 'T00:00:00').getTime()) / 86400000;
    if (!Number.isNaN(days)) fresh = days <= 30 ? 1.0 : 0.2;
  }
  return score + curated + star + fresh;
}

function applyLocal(items, q, cat, sort) {
  let out = items || [];
  if (cat && cat !== '全部') out = out.filter((i) => (i.category || i.cat || '其他') === cat);
  const groups = tokenize(q);
  if (groups.length) out = out.filter((i) => matches(i, groups));
  const by = out.slice();
  if (sort === 'new') {
    by.sort((a, b) => String(b.created_at || b.pushed || '').localeCompare(String(a.created_at || a.pushed || '')));
  } else if (sort === 'useful') {
    by.sort((a, b) => localUsefulScore(b) - localUsefulScore(a) || (b.star || 0) - (a.star || 0));
  } else {
    // 热度榜里精选先排：人工写过卡的确实是这批里更值得看的，star 只在同档内比较
    by.sort((a, b) => (b.curated ? 1 : 0) - (a.curated ? 1 : 0)
      || (a.nodesc ? 1 : 0) - (b.nodesc ? 1 : 0)
      || (b.star || 0) - (a.star || 0));
  }
  return by;
}


// 地址栏就是状态：?q=关键词&view=daily|useful&sort=star|useful|new&cat=分类&repo=owner/name
// 搜索一次就能把链接发人、刷新不回退、浏览器返回键能关详情。
function syncUrl() {
  const u = new URL(location.href);
  const set = (k, v, def) => { if (v && v !== def) u.searchParams.set(k, v); else u.searchParams.delete(k); };
  set('q', state.q, '');
  set('view', state.view, 'daily');
  set('sort', state.sort, 'star');
  set('cat', state.cat, '全部');
  history.replaceState(history.state || {}, '', u);
}

function setRepoParam(id) {
  const u = new URL(location.href);
  if (id) u.searchParams.set('repo', id); else u.searchParams.delete('repo');
  history.pushState({ repo: id || null }, '', u);
}

async function load() {
  syncUrl();
  const c = VIEWS[state.view];
  let d = CACHE[state.view];
  if (!d) {
    try {
      const r = await fetch(`${c.api}?q=&cat=&sort=star&dev=${encodeURIComponent(DEV)}`);
      d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.status);
      CACHE[state.view] = d;
    } catch (err) {
      $('#empty').hidden = false;
      $('#empty').textContent = `加载失败：${err.message}。稍后重试，或刷新页面。`;
      $('#feed').innerHTML = '';
      $('#hot48').hidden = true;
      return;
    }
  }
  const items = applyLocal(d.items, state.q, state.cat, state.sort);
  renderMeta(d.meta, items);
  renderCats(d.cats, d.meta.cat_counts);
  renderHot48((d.hot48 || []).filter((i) => matches(i, tokenize(state.q))));
  renderFeed(items);
}

function renderBanner(m) {
  const el = $('#banner');
  if (m && m.rotate_due) {
    el.innerHTML = `<b>好用榜该换新一年的了</b> · 现在还是 ${esc(m.year || '')} 版（${esc(String(m.updated_at || '').slice(0, 10))} 整理）。把近一年真正用得上的换进去，旧版已在 data/useful-archive/ 留档。`;
    el.hidden = false;
    return;
  }
  const warn = m && m.data_warnings && Object.keys(m.data_warnings).length
    ? Object.entries(m.data_warnings).map(([f, e]) => `${f}（${e}）`).join('；') : '';
  if (warn) {
    el.innerHTML = `<b>有一份数据读不出来</b> · ${esc(warn)}。坏掉的那部分暂时按空处理，其它照常显示；修好文件后这条提示会自动消失。`;
    el.hidden = false;
    return;
  }
  if (m && m.last_failed) {
    el.innerHTML = `<b>今天的采集没跑成</b> · 上次尝试 ${esc(String(m.last_attempt || '').replace('T', ' ').slice(5, 16))}，报错：${esc(m.last_error || '未知')}。下面是最近一次成功（${esc(String(m.last_success || '').slice(5, 16))}）的数据，还能看，但新仓库暂时进不来。`;
    el.hidden = false;
    return;
  }
  if (!m || !m.stale) { el.hidden = true; return; }
  const when = m.last_success ? String(m.last_success).replace('T', ' ').slice(5, 16) : '未知时间';
  const why = m.last_error ? `采集报错：${m.last_error}` : `已经 ${m.age_hours ?? '?'} 小时没更新`;
  el.innerHTML = `<b>这份数据不是今天的</b> · 最近一次成功是 ${esc(when)}。${esc(why)}。下面的榜单照旧可看，但新仓库还没进来。`;
  el.hidden = false;
}

function renderMeta(m, items) {
  renderBanner(m);
  if (state.view === 'daily') {
    const c = m.counts || {};
    // 「过滤」这种数字读者看不懂也不关心，改成说清榜上有什么：
    // 精选（人工写过卡）多少条、自动（机器摘要）多少条。
    const trN = c.translated ?? 0;
    $('#stats').innerHTML = `<b>${c.listed ?? 0}</b> 个在榜<br>精选 ${c.curated ?? 0}${trN ? ` · 机翻 ${trN}` : ''} · 自动 ${c.auto ?? 0}`;
    $('#today').textContent = `${m.date} · 过去 ${Math.round((m.window_hours || 48) / 24)} 天新建`;
    $('#gen').textContent = '生成于 ' + String(m.generated_at || '').replace('T', ' ').slice(0, 16);
  } else {
    const total = (m.counts && m.counts.listed) || items.length;
    $('#stats').innerHTML = `<b>${total}</b> 个长期好用<br>${m.year ? m.year + ' 版' : '人工挑选'}`;
    const tag = m.year ? `${m.year} 版` : '';
    $('#today').textContent = (items.length === total ? `好用榜 · 共 ${total} 个` : `好用榜 · 筛出 ${items.length} / 共 ${total} 个`) + (tag ? ` · ${tag} · 每年换一次` : '');
    $('#gen').textContent = m.generated_at ? 'star 更新于 ' + String(m.generated_at).replace('T', ' ').slice(0, 16) : '';
  }
}

function renderCats(cats, counts) {
  const box = $('#cats');
  const total = Object.values(counts || {}).reduce((a, b) => a + b, 0);
  const tail = ['其他', '信息不足'];
  const ordered = (cats || ['全部']).slice().sort((a, b) => {
    if (a === '全部') return -1;
    if (b === '全部') return 1;
    const ta = tail.includes(a), tb = tail.includes(b);
    if (ta !== tb) return ta ? 1 : -1;          // 归不了类的放最后
    return ((counts || {})[b] || 0) - ((counts || {})[a] || 0);
  });
  box.innerHTML = ordered.map((c) => {
    const n = c === '全部' ? total : (counts || {})[c] || 0;
    return `<button class="${c === state.cat ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}${n ? ` ${n}` : ''}</button>`;
  }).join('');
  box.querySelectorAll('button').forEach((b) => b.onclick = () => { state.cat = b.dataset.cat; load(); });
}

function diffCls(d) { return d === '直接下载使用' ? 'easy' : d === '需要简单配置' ? 'mid' : ''; }

function voteHtml(it) {
  const v = it.votes || { up: 0, down: 0, total: 0 };
  const mine = (it.mine !== undefined ? it.mine : voted[it.id]) || 0;
  const r = v.total ? ` ${Math.round(v.ratio * 100)}%` : '';
  return `<div class="votebar" data-id="${esc(it.id)}">
    <button class="up ${mine === 1 ? 'on' : ''}" data-dir="1">有用 <b>${v.up}</b></button>
    <button class="down ${mine === -1 ? 'on' : ''}" data-dir="-1">无用 <b>${v.down}</b></button>
    ${v.total ? `<span class="ratio">${v.total} 人评${r} 说有用</span>` : '<span class="ratio dim">还没人评</span>'}
  </div>`;
}

// ---------- 全库兜底：榜单里搜不到时去 GitHub 搜索 ----------
// 站点是纯静态托管（gh-pages / 离线单文件），没有 /api/*，所以这里前端直接调
// GitHub 的搜索接口（它带 CORS）。只在用户点按钮时发请求，搜索本身仍走本地过滤。
const FB_MIRROR = 'https://gh-proxy.com/#';

function fbCandidates(q) {
  const out = [];
  tokenize(q).forEach((g) => {
    const ascii = g.filter((t) => /^[\x00-\x7f]+$/.test(t) && t.length >= 2);
    const zh = g.filter((t) => !/^[\x00-\x7f]+$/.test(t) && t.length >= 2);
    out.push(...ascii.slice(0, 2), ...zh.slice(0, 2));
  });
  return [...new Set(out)].slice(0, 4);
}

async function ghSearch(term) {
  const u = `https://api.github.com/search/repositories?q=${encodeURIComponent(term)}`
    + '&sort=stars&order=desc&per_page=30';
  const r = await fetch(u, { headers: { Accept: 'application/vnd.github+json' } });
  if (!r.ok) {
    throw new Error(r.status === 403 || r.status === 429
      ? '查得太频繁了，等一分钟再试' : `GitHub 返回 ${r.status}`);
  }
  const d = await r.json();
  return d.items || [];
}

function renderFallbackHint(show) {
  const el = $('#fallback');
  if (!el) return;
  if (!show) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;
  el.innerHTML = `<div class="fbhead">
      <b>榜单里没有「${esc(state.q)}」</b>
      <span>今日榜只收最近 7 天新建的仓库，老项目不在这里。</span>
      <button id="fbGo" type="button">从 GitHub 全库搜一遍</button>
    </div>`;
  $('#fbGo').onclick = () => loadFallback(state.q);
}

// GitHub 描述里大量 :scissors: 这类 emoji 短码，原样显示很脏。
function stripEmoji(s) {
  return String(s || '').replace(/:[a-z0-9_+-]+:/gi, '').replace(/\s{2,}/g, ' ').trim();
}

function fbCard(it, i) {
  const url = it.html_url || `https://github.com/${it.full_name}`;
  const upd = (it.pushed_at || '').slice(0, 10);
  return `<article class="card fbcard" data-url="${esc(url)}">
      <div class="card-top">
        <span class="idx">${String(i + 1).padStart(2, '0')}</span>
        <span class="rname">${esc(it.full_name)}</span>
        <span class="star">★ ${fmt(it.stargazers_count)}</span>
      </div>
      <h3>${esc(it.name)}</h3>
      <p>${esc(stripEmoji(it.description) || '作者没有写描述。')}</p>
      <div class="tags">
        <span class="tag fb">来自全库</span>
        ${it.language ? `<span class="tag">${esc(it.language)}</span>` : ''}
        ${upd ? `<span class="tag">更新于 ${esc(upd)}</span>` : ''}
      </div>
      <div class="fbacts">
        <button type="button" data-act="mirror">镜像打开</button>
        <button type="button" data-act="open">GitHub 打开</button>
      </div>
    </article>`;
}

async function loadFallback(q) {
  const el = $('#fallback');
  if (!el) return;
  el.hidden = false;
  const cands = fbCandidates(q);
  if (!cands.length) {
    el.innerHTML = `<div class="fbhead"><b>这句话里没有能拿去搜的词</b></div>`;
    return;
  }
  el.innerHTML = `<div class="fbhead"><b>正在 GitHub 全库搜「${esc(q)}」…</b></div>`;
  let rows = [], used = '';
  try {
    for (const term of cands.slice(0, 3)) {
      const got = await ghSearch(term);
      // GitHub 搜索是模糊匹配，按 star 排完常把无关大盘顶上来（搜 note 第一个是 awesome）。
      const keep = got.filter((it) =>
        cands.some((c) => `${it.name} ${it.description || ''}`.toLowerCase().includes(c)));
      if (keep.length) { rows = keep; used = term; break; }
    }
  } catch (e) {
    el.innerHTML = `<div class="fbhead bad"><b>全库搜索没成功</b><span>${esc(e.message)}</span></div>`;
    return;
  }
  if (!rows.length) {
    el.innerHTML = `<div class="fbhead"><b>全库也没有对口的仓库</b><span>换个说法试试，比如用英文关键词。</span></div>`;
    return;
  }
  rows.sort((a, b) => {
    const ra = cands.some((c) => (a.name || '').toLowerCase().includes(c)) ? 0 : 1;
    const rb = cands.some((c) => (b.name || '').toLowerCase().includes(c)) ? 0 : 1;
    return ra - rb || b.stargazers_count - a.stargazers_count;
  });
  el.innerHTML = `<div class="fbhead ok"><b>以下是 GitHub 全库里的老项目</b>
      <span>按 star 排，不在今日榜单内 · 搜索词：${esc(used)}</span></div>`
    + rows.slice(0, 12).map(fbCard).join('');
  el.querySelectorAll('.fbacts button').forEach((b) => {
    b.onclick = (e) => {
      e.stopPropagation();
      const url = b.closest('.fbcard').dataset.url;
      const target = b.dataset.act === 'mirror' ? FB_MIRROR + url : url;
      const w = window.open(target, '_blank', 'noreferrer');
      if (!w) location.href = target;
    };
  });
}

function sparkSvg(vals) {

  if (!Array.isArray(vals) || vals.length < 2) return '';
  const w = 46, h = 14, min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
  const pts = vals.map((v, i) => `${((i / (vals.length - 1)) * w).toFixed(1)},${(h - 1 - ((v - min) / span) * (h - 2)).toFixed(1)}`);
  const cls = vals[vals.length - 1] >= vals[0] ? 'up' : 'down';
  return `<svg class="spark ${cls}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><polyline points="${pts.join(' ')}"/></svg>`;
}

function renderHot48(list) {
  const el = $('#hot48');
  if (state.view !== 'useful' || !list || !list.length) { el.hidden = true; el.innerHTML = ''; return; }
  el.innerHTML = `<h3>这一周也好用 <span>人工挑过的新仓库</span></h3>
    <ul>${list.map((it) => `<li data-id="${esc(it.id)}">
        <b>${esc(it.title_zh || it.title || it.name || it.id)}</b>
        <i>${esc(it.category || it.cat || '')}</i>
        <em>★ ${fmt(it.star)}${it.votes && it.votes.total ? ` · ${it.votes.total} 人评` : ''}</em>
      </li>`).join('')}</ul>`;
  el.hidden = false;
  el.querySelectorAll('li').forEach((li) => li.onclick = () => openRepo(li.dataset.id));
}

function renderFeed(items) {
  $('#empty').hidden = items.length > 0;
  if (!items.length) $('#empty').textContent = state.q || state.cat !== '全部'
    ? '没有匹配的仓库。换个关键词，或点「全部」看所有分类。'
    : '今天的榜单是空的。下一次 08:00 采集后会自动更新。';
  // 榜单只收「过去 7 天新建」的仓库，所以「剪贴板」这种常用词经常一条都没有。
  // 空结果时给一个去全库找的入口，但不自动发请求——那是额外一次联网。
  renderFallbackHint(items.length === 0 && state.q.trim());
  $('#feed').innerHTML = items.map((it, i) => {
    const title = it.title_zh || it.title || it.name || it.id;
    const desc = it.desc_zh || it.desc || it.desc_en || '作者没有写描述。';
    const cat = it.category || it.cat;
    const delta = it.star_delta ? `<span class="delta">+${fmt(it.star_delta)}</span>` : '';
    const why = it.why ? `<p class="why">留给：${esc(it.why)}</p>` : '';
    // 精选 = 人工写过卡；自动 = 机器摘要。必须让人一眼看出哪条没被人工看过。
    const tag = it.curated
      ? `<span class="tag pick">精选</span><span class="tag ${diffCls(it.difficulty)}">${esc(it.difficulty)}</span>`
      : (it.translated
        ? '<span class="tag auto">机翻整理</span>'
        : '<span class="tag auto">自动摘要</span>');
    const spark = sparkSvg(it.trend);
    const votesN = (it.votes && it.votes.total) ? `<span class="tag vote-tag">${it.votes.total} 人评过</span>` : '';
    return `<article class="card ${it.curated ? 'curated' : ''}" data-id="${esc(it.id)}">
      <div class="card-top">
        <span class="idx">${String(i + 1).padStart(2, '0')}</span>
        <span class="rname">${esc(it.id)}</span>
        <span class="star">${spark}★ ${fmt(it.star)}${delta}</span>
      </div>
      <h3>${esc(title)}</h3>
      <p>${esc(desc)}</p>
      ${why}
      <div class="tags">
        <span class="tag cat">${esc(cat || '其他')}</span>
        ${tag}
        ${it.lang ? `<span class="tag">${esc(it.lang)}</span>` : ''}
        ${votesN}
        ${it.nodesc ? '<span class="tag nodesc">无描述，看仓库名</span>' : ''}
      </div>
      ${voteHtml(it)}
    </article>`;
  }).join('');

  $('#feed').querySelectorAll('.card').forEach((c) => {
    c.addEventListener('click', (e) => {
      if (e.target.closest('.votebar')) return;
      openRepo(c.dataset.id);
    });
  });
  $('#feed').querySelectorAll('.votebar button').forEach((b) => {
    b.onclick = async (e) => {
      e.stopPropagation();
      const bar = b.closest('.votebar'), id = bar.dataset.id, dir = Number(b.dataset.dir);
      if (voted[id] === dir) { flash(b, '你已经投过这一票了'); return; }
      let r, d;
      try {
        r = await fetch('/api/vote', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, dir, dev: DEV }),
        });
        d = await r.json().catch(() => ({}));
      } catch (err) {
        flash(b, '网络没通，这一票没记上');
        return;
      }
      if (!r.ok) { flash(b, d.error || '没投上，稍后再试'); return; }
      if (d.locked) { flash(b, '24 小时内已经投过这一票'); return; }
      voted[id] = dir; localStorage.setItem('radar_voted', JSON.stringify(voted));
      bar.querySelectorAll('button').forEach((x) => x.classList.toggle('on', Number(x.dataset.dir) === dir));
      bar.querySelector('.up b').textContent = d.votes.up;
      bar.querySelector('.down b').textContent = d.votes.down;
      const ratio = bar.querySelector('.ratio');
      ratio.className = 'ratio';
      ratio.textContent = `${d.votes.total} 人评 ${Math.round(d.votes.ratio * 100)}% 说有用`;
    };
  });
}

async function openRepo(id, fromHistory) {
  let it;
  try {
    const r = await fetch(`/api/repo?id=${encodeURIComponent(id)}&dev=${encodeURIComponent(DEV)}`);
    it = await r.json();
    if (!r.ok || it.error) throw new Error(it.error || '仓库不在榜里了');
  } catch (err) {
    $('#sheetBody').innerHTML = `<button class="close" data-close>✕</button>
      <h2>打不开这个仓库</h2><p class="lead">${esc(err.message)}。它可能已经从今天的榜单里掉出去了，刷新页面再找找。</p>`;
    $('#sheet').hidden = false;
    $('#sheetBody').querySelectorAll('[data-close]').forEach((b) => b.onclick = closeSheet);
    return;
  }
  if (!fromHistory) setRepoParam(id);
  const body = $('#sheetBody');
  const isUseful = it.kind === 'useful';
  body.innerHTML = `
    <button class="close" data-close>✕</button>
    <div class="rid">${esc(it.id)} ${isUseful ? '<span class="pill">好用榜</span>' : ''}</div>
    <h2>${esc(it.title_zh || it.title || it.name)}</h2>
    <p class="lead">${esc(it.desc_zh || it.desc || it.desc_en || '作者没有写描述。')}</p>
    ${it.why ? `<p class="lead why2">留给：${esc(it.why)}</p>` : ''}
    <dl class="kv">
      ${it.curated
        ? `<dt>适合谁</dt><dd>${esc(it.audience || it.why || '作者未说明，看 README 判断')}</dd>
           <dt>上手难度</dt><dd>${esc(it.difficulty || '未评级')}</dd>`
        : (it.translated
          ? `<dt>整理状态</dt><dd class="auto-note">简介已按原文翻成中文，但还没人工写卡——「适合谁」「上手难度」这类判断要等写卡才有</dd>`
          : `<dt>整理状态</dt><dd class="auto-note">自动摘要，还没人工整理过——「适合谁」「上手难度」这类判断要等写卡才有</dd>`)}
      <dt>项目类型</dt><dd>${esc(it.category || it.cat || '其他')}</dd>
      <dt>数据</dt><dd>★ ${fmt(it.star)} · Fork ${fmt(it.forks)} · ${esc(it.lang || '未标注语言')} · ${esc(it.license || '未声明协议')}</dd>
      <dt>数据更新</dt><dd>${esc(it.updated || '—')}</dd>
    </dl>
    <p class="deploy" id="deploy" hidden></p>
    ${voteHtml(it)}
    <div class="btns">
      <a class="p" href="${esc(it.url)}" target="_blank" rel="noreferrer">打开 GitHub</a>
      <button class="s" type="button" data-mirror="${esc(it.id)}">镜像打开</button>
      <button class="s" type="button" data-copy="${esc(it.url)}">复制链接</button>
    </div>
    <p class="ghint">GitHub 打不开很常见：下面的 README 是站内渲染的，不跳转也能看；要 star 或提 issue，再用「镜像打开」或复制链接到能访问的环境。</p>
    ${it.homepage ? `<p class="ghint"><a href="${esc(it.homepage)}" target="_blank" rel="noreferrer">项目主页 ↗</a></p>` : ''}
    <div class="md" id="md">正在读取 README…（一般一两秒；超过十秒就点上面的「镜像打开」直接去 GitHub）</div>`;
  $('#sheet').hidden = false;
  body.querySelectorAll('[data-close]').forEach((b) => b.onclick = closeSheet);
  body.querySelectorAll('[data-mirror]').forEach((btn) => {
    btn.onclick = () => {
      const id = btn.dataset.mirror;
      // 手机浏览器只认「点击这一瞬间」的跳转：任何 await 之后的 window.open
      // 都被当广告拦掉，预开空窗口再改地址在 Chrome Android 上也会留在空白页。
      // 所以这里同步、直接打开地址；探测只放到后台，用来给下一次挑更好的镜像。
      const list = [MIRROR_CACHE.get(id)].concat(mirrorUrls(id)).filter(Boolean);
      const target = list[0];
      const win = window.open(target, '_blank', 'noreferrer');
      if (!win) location.href = target;
      if (!MIRROR_CACHE.has(id)) {
        pickMirror(id).then((hit) => {
          if (hit && hit !== target) MIRROR_CACHE.set(id, hit);
        }).catch(() => {});
      }
    };
  });
  body.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.onclick = async () => {
      const link = btn.dataset.copy;
      try {
        await navigator.clipboard.writeText(link);
        btn.textContent = '已复制';
      } catch {
        btn.textContent = '长按复制失败';
        window.prompt('复制这个链接：', link);
      }
      setTimeout(() => { btn.textContent = '复制链接'; }, 2200);
    };
  });
  body.querySelectorAll('.votebar button').forEach((b) => {
    b.onclick = async () => {
      const dir = Number(b.dataset.dir);
      const r = await fetch('/api/vote', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, dir, dev: DEV }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) { flash(b, d.error || '没投上，稍后再试'); return; }
      if (d.locked) { flash(b, '24 小时内已经投过这一票'); return; }
      voted[id] = dir; localStorage.setItem('radar_voted', JSON.stringify(voted));
      const bar = b.closest('.votebar');
      bar.querySelectorAll('button').forEach((x) => x.classList.toggle('on', Number(x.dataset.dir) === dir));
      bar.querySelector('.up b').textContent = d.votes.up;
      bar.querySelector('.down b').textContent = d.votes.down;
      const ratio = bar.querySelector('.ratio');
      if (ratio && d.votes.total) {
        ratio.className = 'ratio';
        ratio.textContent = `${d.votes.total} 人评 ${Math.round(d.votes.ratio * 100)}% 说有用`;
      }
    };
  });

  const txt = await readmeText(it);
  const dep = $('#deploy');
  if (dep && !txt.startsWith('__ERROR__')) {
    const hint = deployHint(txt);
    if (hint) { dep.textContent = '部署方式：' + hint; dep.hidden = false; }
  }
  $('#md').innerHTML = txt.startsWith('__ERROR__')
    ? `<p>README 读取失败：${esc(txt.slice(10, 160))}</p><p>可以直接点上面的按钮去 GitHub 看。</p>`
    : (md2html(txt) + '<p class="ghint">以上内容来自仓库 README 的缓存或 jsDelivr 镜像，与 GitHub 上的原文一致。</p>');
}

// README 取文顺序：本站缓存（/api/readme）→ jsDelivr 的 GitHub 镜像（国内通常比 github.com 好连）
function fetchT(url, opt, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  return fetch(url, { ...opt, signal: ctrl.signal }).finally(() => clearTimeout(timer));
}

async function readmeText(it) {
  try {
    const r = await fetchT(`/api/readme?id=${encodeURIComponent(it.id)}`, {}, 9000);
    if (!r.ok) throw new Error('no-backend');   // 静态版/离线包会 404，别把错误页当 README
    const t = await r.text();
    if (t && !t.startsWith('__ERROR__') && t.trim().length > 20 && !/^\s*\{/.test(t)) return t;
  } catch { /* 静态版没有后端，继续往下 */ }
  for (const ref of ['main', 'master']) {
    try {
      // main 分支给 8 秒、master 只给 4 秒：两个分支都挂住时，读者最多等 12 秒就该看到结论
      const r = await fetchT(`https://cdn.jsdelivr.net/gh/${it.id}@${ref}/README.md`, { cache: 'no-store' }, ref === 'main' ? 8000 : 4000);
      if (r.ok) {
        const t = await r.text();
        if (t.trim().length > 20) return t;
      }
    } catch { /* 换下一个分支名 */ }
  }
  return '__ERROR__ README 没能取到（本站缓存与 jsDelivr 都不可用）';
}

function closeSheet() {
  $('#sheet').hidden = true;
  const u = new URL(location.href);
  if (u.searchParams.get('repo')) {
    u.searchParams.delete('repo');
    history.replaceState({}, '', u);
  }
}

window.addEventListener('popstate', () => {
  const repo = new URL(location.href).searchParams.get('repo');
  if (repo) openRepo(repo, true); else closeSheet();
});

/* 部署成本：只看已经下载到本地的 README，不引入新的抓取源 */
function deployHint(txt) {
  const t = txt.slice(0, 20000).toLowerCase();
  if (/docker[ -]?compose/.test(t)) return '要 Docker Compose（有自己的服务栈）';
  if (/docker run|dockerfile|docker build|\bdocker\b/.test(t)) return '要 Docker（一条命令拉起）';
  if (/pip install|npm i |npm install|brew install|cargo install|go install/.test(t)) return '装个运行时就能跑';
  if (/download|release|appimage|\.dmg|\.exe|install\.sh/.test(t)) return '下载即用（有现成安装包）';
  return 'README 里没写清楚，去仓库看一眼';
}

/* ---- 提建议 ---- */
const sug = { $sheet: null };
function openSug() {
  sug.$sheet = sug.$sheet || $('#sugSheet');
  sug.$sheet.hidden = false;
  $('#sugTip').textContent = '';
  $('#sugTip').className = 'sugtip';
  setTimeout(() => $('#sugText').focus(), 60);
}
function closeSug() { if (sug.$sheet) sug.$sheet.hidden = true; }
$('#sugBtn').onclick = openSug;
$('#sugSheet').querySelectorAll('[data-close-sug]').forEach((b) => b.onclick = closeSug);
$('#sugSend').onclick = async () => {
  const ta = $('#sugText'), tip = $('#sugTip'), btn = $('#sugSend');
  const text = ta.value.trim();
  if (text.length < 4) { tip.className = 'sugtip bad'; tip.textContent = '再多写几个字，我好判断你说的是什么'; return; }
  btn.disabled = true; tip.className = 'sugtip'; tip.textContent = '正在提交…';
  try {
    const r = await fetch('/api/suggest', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, page: state.view, dev: DEV }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || '没提交上');
    ta.value = '';
    tip.className = 'sugtip ok';
    tip.textContent = `已收到（第 ${d.total} 条）· 每月 1 号统一看`;
    setTimeout(closeSug, 1400);
  } catch (err) {
    tip.className = 'sugtip bad';
    tip.textContent = `没提交上：${err.message}。稍后再试。`;
  } finally {
    btn.disabled = false;
  }
};

/* 极简 Markdown：标题/代码块/行内码/粗体/链接/列表，先转义再渲染 */
function md2html(src) {
  const lines = src.replace(/\r/g, '').split('\n');
  let out = [], inCode = false, inList = false;
  for (let raw of lines) {
    if (/^```/.test(raw)) {
      if (inCode) { out.push('</code></pre>'); inCode = false; }
      else { if (inList) { out.push('</ul>'); inList = false; } out.push('<pre><code>'); inCode = true; }
      continue;
    }
    if (inCode) { out.push(esc(raw)); continue; }
    let l = esc(raw);
    l = l.replace(/!\[[^\]]*\]\([^)]*\)/g, '');
    l = l.replace(/\[([^\]]+)\]\(([^)\s]+)[^)]*\)/g, (m, t, u) => /^https?:/.test(u) ? `<a href="${u}" target="_blank" rel="noreferrer">${t}</a>` : t);
    l = l.replace(/`([^`]+)`/g, '<code>$1</code>');
    l = l.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
    if (/^#{1,6}\s/.test(l)) {
      if (inList) { out.push('</ul>'); inList = false; }
      const lv = Math.min(l.match(/^#+/)[0].length, 3);
      out.push(`<h${lv}>${l.replace(/^#+\s*/, '')}</h${lv}>`);
    } else if (/^\s*[-*+]\s/.test(l)) {
      if (!inList) { out.push('<ul>'); inList = true; }
      out.push(`<li>${l.replace(/^\s*[-*+]\s/, '')}</li>`);
    } else if (!l.trim()) {
      if (inList) { out.push('</ul>'); inList = false; }
      out.push('');
    } else {
      if (inList) { out.push('</ul>'); inList = false; }
      out.push(`<p>${l}</p>`);
    }
  }
  if (inCode) out.push('</code></pre>');
  if (inList) out.push('</ul>');
  return out.join('\n');
}

$('#q').addEventListener('input', debounce((e) => { state.q = e.target.value; load(); }, 220));
$('#q').addEventListener('keydown', (e) => { if (e.key === 'Enter') { state.q = e.target.value; load(); } });
$('#go').onclick = () => { state.q = $('#q').value; load(); };
$('#tabs').querySelectorAll('button').forEach((b) => b.onclick = () => setView(b.dataset.view));
document.querySelectorAll('.sortbtns button').forEach((b) => b.onclick = () => {
  document.querySelectorAll('.sortbtns button').forEach((x) => x.classList.remove('on'));
  b.classList.add('on'); state.sort = b.dataset.sort; load();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });

function flash(el, msg) {
  const host = el.closest('.votebar') || el.parentElement;
  let tip = host.querySelector('.hint');
  if (!tip) { tip = document.createElement('span'); tip.className = 'hint'; host.appendChild(tip); }
  tip.textContent = msg;
  clearTimeout(tip._t);
  tip._t = setTimeout(() => tip.remove(), 2600);
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

// 页脚「用自己的镜像」：填完存本地，排在公共镜像前面；清空即恢复默认
(function mirrorSetting() {
  const btn = document.getElementById('setMirror');
  const hint = document.getElementById('mirrorHint');
  if (!btn || !hint) return;
  const paint = () => {
    const c = customMirror();
    hint.textContent = c ? ` 当前：${c}` : ' 未设置，走公共镜像';
  };
  paint();
  btn.onclick = () => {
    const cur = customMirror();
    const v = prompt('填你自己的反代地址（例如 https://gh.你的名字.workers.dev）\n留空并确定 = 恢复公共镜像', cur);
    if (v === null) return;
    const t = v.trim().replace(/\/+$/, '');
    if (!t) {
      localStorage.removeItem('radar_mirror');
      MIRROR_CACHE.clear();
      paint();
      return;
    }
    if (!/^https?:\/\//i.test(t)) {
      hint.textContent = ' 要写完整的 https:// 地址';
      return;
    }
    localStorage.setItem('radar_mirror', t);
    MIRROR_CACHE.clear();
    paint();
  };
})();

(function initFromUrl() {
  const u = new URL(location.href);
  const q = u.searchParams.get('q');
  const view = u.searchParams.get('view');
  const sort = u.searchParams.get('sort');
  const cat = u.searchParams.get('cat');
  const repo = u.searchParams.get('repo');
  setView(VIEWS[view] ? view : 'daily');
  // q 必须在 setView 之后设：setView 会清空关键词（那是切榜时防串数据用的）。
  // 分享链接 ?q=剪贴板 之前打开是空白页，就是被这一步吃掉了。
  if (q) { state.q = q; const el = document.getElementById('q'); if (el) el.value = q; }
  if (sort && ['star', 'useful', 'new'].includes(sort) && !(view === 'useful' && sort === 'new')) {
    state.sort = sort;
    document.querySelectorAll('.sortbtns button').forEach((b) => b.classList.toggle('on', b.dataset.sort === sort));
  }
  if (cat) state.cat = cat;
  syncUrl();
  load();
  if (repo) openRepo(repo, true);
})();
