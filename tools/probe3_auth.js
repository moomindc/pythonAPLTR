/* ============================================================================
 * apltr Phase 0 probe #3  --  AUTH SCHEME  --  READ-ONLY
 *
 * Confirmed from the Network tab that the real app calls:
 *   https://www.amazon.co.uk/drive/v1/account/usage?resourceVersion=V2&ContentType=JSON&_=<ms>
 * So /drive/v1/ is right, but our cookie-only fetch got 401. This finds out why.
 *
 * Part 1: GETs a matrix of candidate routes, prints status codes only.
 * Part 2: watches the APP's own requests to see which header carries auth.
 *         Header VALUES matching auth/token/cookie/session/key are REDACTED
 *         to a length - I need the scheme, never the secret.
 *
 * Patches window.fetch/XHR for observation only; a page reload undoes it.
 * Paste into DevTools Console on the Amazon Photos tab.
 * ==========================================================================*/
(async () => {
  const out = [];
  const say = (...a) => { const s = a.join(' '); out.push(s); console.log(s); };
  const ms = () => Date.now();
  const B = location.origin + '/drive/v1/';

  say('=== apltr probe #3: auth scheme ===');

  /* -- PART 1: route matrix ---------------------------------------------- */
  const F = "type:(PHOTOS OR VIDEOS) AND status:(AVAILABLE)";
  const tests = [
    ['usage (exact app URL)',     `account/usage?resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['account/endpoint',          `account/endpoint?resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['account/info',              `account/info?resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['nodes isRoot',              `nodes?filters=${encodeURIComponent('isRoot:true')}&resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['nodes bare',                `nodes?limit=1&resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['nodes photos filter',       `nodes?filters=${encodeURIComponent(F)}&limit=1&asset=ALL&tempLink=false&resourceVersion=V2&ContentType=JSON&_=${ms()}`],
    ['search photos filter',      `search?filters=${encodeURIComponent(F)}&limit=1&asset=ALL&searchContext=customer&tempLink=false&resourceVersion=V2&ContentType=JSON&_=${ms()}`],
  ];

  say('\n--- PART 1: route status matrix (cookie auth only) ---');
  for (const [label, path] of tests) {
    try {
      const r = await fetch(B + path, {
        credentials: 'include',
        headers: { Accept: 'application/json, text/plain, */*', 'X-Requested-With': 'XMLHttpRequest' }
      });
      let hint = '';
      if (r.ok) {
        const t = (await r.text()).slice(0, 220).replace(/\s+/g, ' ');
        hint = '  body: ' + t;
      }
      say(`  ${String(r.status).padEnd(4)} ${label.padEnd(24)}${hint}`);
    } catch (e) {
      say(`  ERR  ${label.padEnd(24)}  ${e.message}`);
    }
  }

  /* -- PART 2: intercept the app's own requests -------------------------- */
  const SENSITIVE = /authoriz|token|cookie|session|csrf|secret|signature|apikey|api-key/i;
  const caps = [];
  const redact = (k, v) => SENSITIVE.test(k)
    ? `<REDACTED ${String(v).length} chars, starts "${String(v).slice(0, 4)}...">`
    : String(v).slice(0, 120);

  if (!window.__apltrPatched) {
    const origFetch = window.fetch;
    window.fetch = function (input, init) {
      try {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        if (/\/drive\/v1\//.test(url)) {
          const hdrs = {};
          const h = (init && init.headers) || (input && input.headers);
          if (h) {
            if (typeof h.forEach === 'function') h.forEach((v, k) => hdrs[k] = redact(k, v));
            else Object.entries(h).forEach(([k, v]) => hdrs[k] = redact(k, v));
          }
          caps.push({ via: 'fetch', method: (init && init.method) || 'GET',
                      url: url.split('?')[0], headers: hdrs });
        }
      } catch {}
      return origFetch.apply(this, arguments);
    };

    const origOpen = XMLHttpRequest.prototype.open;
    const origSet  = XMLHttpRequest.prototype.setRequestHeader;
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) {
      this.__apltr = { via: 'xhr', method: m, url: String(u).split('?')[0],
                       full: String(u), headers: {} };
      return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.setRequestHeader = function (k, v) {
      if (this.__apltr) this.__apltr.headers[k] = redact(k, v);
      return origSet.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      if (this.__apltr && /\/drive\/v1\//.test(this.__apltr.url)) {
        const rec = this.__apltr;
        this.addEventListener('load', () => { rec.status = this.status; });
        caps.push(rec);
      }
      return origSend.apply(this, arguments);
    };
    window.__apltrPatched = true;
    say('\n--- PART 2: interceptor installed ---');
  } else {
    say('\n--- PART 2: interceptor already installed ---');
  }

  window.__apltrCaps = caps;
  window.__apltrDump = () => {
    const lines = [...out, '', `--- captured /drive/v1/ requests: ${caps.length} ---`];
    caps.slice(0, 25).forEach((c, i) => {
      lines.push(`\n[${i}] ${c.via} ${c.method} ${c.url}  -> status ${c.status ?? '?'}`);
      if (c.full && c.full !== c.url) lines.push(`    query: ${c.full.split('?')[1]?.slice(0, 300) || ''}`);
      const ks = Object.keys(c.headers || {});
      lines.push(ks.length ? '    headers:' : '    headers: (none set explicitly)');
      ks.forEach(k => lines.push(`      ${k}: ${c.headers[k]}`));
    });
    if (!caps.length) lines.push('  NONE CAPTURED - scroll the photo grid or click an album, then re-run.');
    return lines.join('\n');
  };

  say('');
  say('NEXT: scroll your photo grid / click an album so the app makes requests,');
  say('      then run:   copy(window.__apltrDump())');
  console.log('%cNow scroll the photo grid, then run:  copy(window.__apltrDump())',
              'font-weight:bold;font-size:13px;color:#0a0');
})();
