/* ============================================================================
 * apltr Phase 0 probe #2  --  ENDPOINT DISCOVERY  --  READ-ONLY
 *
 * The /drive/v1/ guesses all returned 401, so this asks the page what it
 * ACTUALLY calls, using the browser's own Resource Timing buffer.
 * Makes NO network requests at all. Prints cookie NAMES only, never values.
 *
 * Paste into DevTools Console on the Amazon Photos tab, then:
 *   copy(window.__apltrEndpoints)
 * ==========================================================================*/
(() => {
  const out = [];
  const say = (...a) => { const s = a.join(' '); out.push(s); console.log(s); };

  say('=== apltr probe #2: endpoint discovery ===');
  say('location:', location.href.split('?')[0]);
  say('');

  /* -- 1. every resource the page has fetched ----------------------------- */
  const res = performance.getEntriesByType('resource') || [];
  say(`resource timing entries: ${res.length}`);

  const STATIC = /\.(js|css|png|jpe?g|gif|svg|woff2?|ttf|ico|webp|mp4|avif)(\?|$)/i;
  const apiish = [];
  const originCount = {};

  for (const r of res) {
    let u; try { u = new URL(r.name); } catch { continue; }
    originCount[u.origin] = (originCount[u.origin] || 0) + 1;
    if (STATIC.test(u.pathname)) continue;
    if (/\/(drive|api|graphql|photos|cdproxy|v1|v2)\//i.test(u.pathname)
        || /graphql|\/api$/i.test(u.pathname)
        || r.initiatorType === 'xmlhttprequest' || r.initiatorType === 'fetch') {
      apiish.push({ origin: u.origin, path: u.pathname, q: u.search, it: r.initiatorType });
    }
  }

  say('\n--- origins contacted (origin -> request count) ---');
  Object.entries(originCount).sort((a,b) => b[1]-a[1])
    .forEach(([o,c]) => say(`  ${String(c).padStart(5)}  ${o}`));

  /* -- 2. distinct API path prefixes -------------------------------------- */
  const prefixes = {};
  for (const a of apiish) {
    const key = a.origin + '/' + a.path.split('/').filter(Boolean).slice(0, 3).join('/');
    (prefixes[key] = prefixes[key] || { n: 0, it: new Set(), sample: null });
    prefixes[key].n++;
    prefixes[key].it.add(a.it);
    if (!prefixes[key].sample) prefixes[key].sample = a.path + a.q.slice(0, 200);
  }

  say(`\n--- API-ish path prefixes (${apiish.length} matching requests) ---`);
  if (!Object.keys(prefixes).length) {
    say('  NONE FOUND. The buffer may have been cleared, or the app uses');
    say('  websockets / service workers. Reload the page, then re-run this.');
  }
  Object.entries(prefixes).sort((a,b) => b[1].n-a[1].n).forEach(([p,v]) => {
    say(`  ${String(v.n).padStart(4)}  [${[...v.it].join(',')}]  ${p}`);
    say(`        e.g. ${v.sample}`);
  });

  /* -- 3. full URLs of the most API-looking calls ------------------------- */
  const strong = apiish.filter(a => /drive|graphql|cdproxy|\/api\//i.test(a.path));
  say(`\n--- full paths of strongest candidates (${strong.length}) ---`);
  [...new Set(strong.map(a => a.origin + a.path + a.q))].slice(0, 40)
    .forEach(u => say('  ' + u.slice(0, 300)));

  /* -- 4. cookie NAMES visible to JS (values never printed) -------------- */
  const names = document.cookie.split(';').map(c => c.split('=')[0].trim()).filter(Boolean);
  say('\n--- cookie names visible to JS (NOT httpOnly; no values shown) ---');
  say('  ' + (names.sort().join(', ') || '(none)'));
  say('  note: session-id / at-* / ubid-* are httpOnly, so absence here is');
  say('        expected and does not mean they are missing.');

  /* -- 5. globals that might hold endpoints or tokens -------------------- */
  say('\n--- candidate config globals ---');
  const hits = [];
  for (const k of Object.keys(window)) {
    if (!/photo|drive|config|endpoint|token|csrf|cdn|api|marketplace|customer/i.test(k)) continue;
    let t; try { t = typeof window[k]; } catch { continue; }
    if (t === 'function') continue;
    hits.push(`${k} : ${t}`);
  }
  say(hits.length ? '  ' + hits.slice(0, 60).join('\n  ') : '  (none matched)');

  /* -- 6. CSRF token hunt in the DOM ------------------------------------- */
  say('\n--- CSRF-ish markers in DOM (names/attrs only) ---');
  const csrf = [];
  document.querySelectorAll('[name*="csrf" i],[id*="csrf" i],[data-csrf],meta[name*="token" i]')
    .forEach(el => csrf.push(`${el.tagName.toLowerCase()}[${el.name || el.id || 'data-csrf'}]`));
  say(csrf.length ? '  ' + csrf.join(', ') : '  (none found)');
  const inline = [...document.scripts].filter(s => !s.src && /csrf|endpoint|ownerId/i.test(s.textContent||''));
  say(`  inline scripts mentioning csrf/endpoint/ownerId: ${inline.length}`);

  say('\n=== done ===');
  window.__apltrEndpoints = out.join('\n');
  console.log('%cNow run:  copy(window.__apltrEndpoints)',
              'font-weight:bold;font-size:13px;color:#0a0');
})();
