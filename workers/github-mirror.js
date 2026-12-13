/**
 * GitHub 反代 Cloudflare Worker
 *
 * 用法：部署后在站点页脚「用自己的镜像」里填 https://<你的worker>.workers.dev
 * 站点会把原来直连 github.com 的链接改成 <你的反代>/https://github.com/owner/repo
 *
 * 只放行 github.com / raw.githubusercontent.com / codeload.github.com 三个域，
 * 不做通用开放代理——否则别人的站点挂在你域名下刷流量，账单和安全都由你承担。
 */

const ALLOW = new Set([
  'github.com',
  'raw.githubusercontent.com',
  'codeload.github.com',
  'objects.githubusercontent.com',
]);

const STRIP_REQ = ['host', 'cf-connecting-ip', 'cf-ipcountry', 'cf-ray', 'cf-visitor', 'x-forwarded-proto'];

export default {
  async fetch(request) {
    const url = new URL(request.url);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: cors() });
    }

    // 支持两种写法：
    //   /https://github.com/owner/repo    （站点默认用这种，和公共反代保持一致）
    //   /owner/repo                       （手敲短一点）
    let raw = decodeURIComponent(url.pathname.replace(/^\/+/, ''));
    if (!/^https?:\/\//i.test(raw)) raw = 'https://github.com/' + raw;

    let target;
    try {
      target = new URL(raw);
    } catch {
      return new Response('bad target', { status: 400, headers: cors() });
    }

    if (!ALLOW.has(target.hostname)) {
      return new Response('只反代 GitHub 的域：' + target.hostname, { status: 403, headers: cors() });
    }

    const headers = new Headers(request.headers);
    STRIP_REQ.forEach((k) => headers.delete(k));
    headers.set('accept-encoding', 'gzip');

    let upstream;
    try {
      upstream = await fetch(target.toString(), {
        method: request.method,
        headers,
        body: ['GET', 'HEAD'].includes(request.method) ? undefined : request.body,
        redirect: 'follow',
        cf: {
          // 同一个仓库页几分钟内可能被点好几次，缓存一下能省掉大半回源
          cacheEverything: true,
          cacheTtl: 300,
        },
      });
    } catch (err) {
      return new Response('反代取不到 ' + target.hostname + '：' + err.message, {
        status: 502,
        headers: cors(),
      });
    }

    const out = new Headers(upstream.headers);
    out.delete('content-security-policy');
    out.delete('content-security-policy-report-only');
    out.delete('x-frame-options');
    Object.entries(cors()).forEach(([k, v]) => out.set(k, v));
    return new Response(upstream.body, { status: upstream.status, headers: out });
  },
};

function cors() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, HEAD, OPTIONS',
    'access-control-allow-headers': '*',
    'access-control-max-age': '86400',
  };
}
