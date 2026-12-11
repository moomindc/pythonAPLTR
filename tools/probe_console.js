/* ============================================================================
 * apltr Phase 0 probe  --  READ-ONLY
 *
 * Paste into DevTools Console on an Amazon Photos tab you are logged into.
 *   Chrome: F12 -> Console. If it warns about pasting, type: allow pasting
 *
 * Makes GET requests only, using the session the page already has.
 * Reads no cookies, prints no credentials, sends nothing anywhere.
 * Answers the five Phase 0 gate questions in SPEC.md section 17.
 * ==========================================================================*/
(async () => {
  const MAX_PAGES = 20, PAGE = 200;      // ~4000 nodes sampled
  const out = [];
  const say = (...a) => { const s = a.join(' '); out.push(s); console.log(s); };
  const pct = (n, d) => d ? (100 * n / d).toFixed(1) + '%' : 'n/a';

  const get = async (url) => {
    const r = await fetch(url, { credentials: 'include', headers: { Accept: 'application/json' } });
    if (!r.ok) throw new Error(`HTTP ${r.status} ${r.statusText} for ${url.slice(0, 120)}`);
    return r.json();
  };

  say('=== apltr Phase 0 probe ===');
  say('origin:', location.origin);

  /* -- Q1: do the endpoints exist, and where? ----------------------------- */
  let meta = location.origin + '/drive/v1/', content = null, ownerId = null;
  try {
    const ep = await get(meta + 'account/endpoint?resourceVersion=V2&ContentType=JSON');
    say('endpoint discovery: OK');
    say('  customerExists:', ep.customerExists);
    say('  metadataUrl   :', ep.metadataUrl);
    say('  contentUrl    :', ep.contentUrl);
    if (ep.metadataUrl) meta = ep.metadataUrl.endsWith('/') ? ep.metadataUrl : ep.metadataUrl + '/';
    content = ep.contentUrl || null;
  } catch (e) { say('endpoint discovery: FAILED --', e.message); }

  try {
    const info = await get(meta + 'account/info?resourceVersion=V2&ContentType=JSON');
    ownerId = info.ownerId || null;
    say('account/info: OK  (ownerId present:', !!ownerId, ')');
  } catch (e) { say('account/info: FAILED --', e.message); }

  /* -- enumerate a sample ------------------------------------------------- */
  const filters = "type:(PHOTOS OR VIDEOS) AND status:(AVAILABLE)";
  const base = (ep, off, tok) => ep
    + `?filters=${encodeURIComponent(filters)}`
    + `&limit=${PAGE}&sort=${encodeURIComponent("['contentProperties.contentDate ASC']")}`
    + `&asset=ALL&tempLink=false&resourceVersion=V2&ContentType=JSON`
    + (tok ? `&startToken=${encodeURIComponent(tok)}` : `&offset=${off}`);

  let nodes = [], endpointUsed = null;
  for (const name of ['search', 'nodes']) {
    try {
      let off = 0, tok = null, got = [];
      for (let p = 0; p < MAX_PAGES; p++) {
        const d = await get(base(meta + name, off, tok));
        const batch = d.data || d.nodes || [];
        got.push(...batch);
        if (p === 0) say(`/${name}: OK  (reported count: ${d.count ?? 'n/a'}, first page: ${batch.length})`);
        tok = d.nextToken || null; off += batch.length;
        if (!batch.length || (!tok && batch.length < PAGE)) break;
      }
      if (got.length) { nodes = got; endpointUsed = name; break; }
    } catch (e) { say(`/${name}: FAILED --`, e.message); }
  }
  if (!nodes.length) { say('NO NODES RETURNED - stopping.'); window.__apltrReport = out.join('\n'); return; }
  say(`sampled ${nodes.length} nodes via /${endpointUsed}`);

  /* -- shape of one node, so we can confirm the schema in SPEC.md --------- */
  const cp0 = nodes[0].contentProperties || {};
  say('node keys        :', Object.keys(nodes[0]).join(','));
  say('contentProps keys:', Object.keys(cp0).join(','));
  if (cp0.image) say('image keys       :', Object.keys(cp0.image).join(','));
  if (cp0.video) say('video keys       :', Object.keys(cp0.video).join(','));

  /* -- Q2: distinct camera models ---------------------------------------- */
  const models = {}, exts = {}, kinds = { photo: 0, video: 0, other: 0 };
  let md5ok = 0, dtoOk = 0, photos = 0, dates = [];
  for (const n of nodes) {
    const cp = n.contentProperties || {}, img = cp.image || {}, vid = cp.video || {};
    const m = (img.model || vid.model || '(none)').trim();
    models[m] = (models[m] || 0) + 1;
    const e = (cp.extension || '?').toLowerCase(); exts[e] = (exts[e] || 0) + 1;
    const ct = cp.contentType || '';
    if (ct.startsWith('image/')) { kinds.photo++; photos++; if (img.dateTimeOriginal) dtoOk++; }
    else if (ct.startsWith('video/')) kinds.video++; else kinds.other++;
    if (cp.md5) md5ok++;
    if (cp.contentDate) dates.push(cp.contentDate);
  }
  dates.sort();

  say('\n--- Q2: distinct camera models (model -> files) ---');
  Object.entries(models).sort((a, b) => b[1] - a[1])
    .forEach(([m, c]) => say(`  ${String(c).padStart(6)}  ${m}`));
  say('\nmedia kinds:', JSON.stringify(kinds));
  say('extensions :', JSON.stringify(exts));
  say('date range :', dates[0], '->', dates[dates.length - 1]);

  /* -- Q4 / Q5: metadata completeness ------------------------------------ */
  say('\n--- Q4: md5 present ---');
  say(`  ${md5ok}/${nodes.length}  (${pct(md5ok, nodes.length)})`);
  say('--- Q5: image.dateTimeOriginal present (stills only) ---');
  say(`  ${dtoOk}/${photos}  (${pct(dtoOk, photos)})`);

  /* -- Q3: THE BIG ONE - Live Photo pairing rate ------------------------- */
  const stems = {};
  for (const n of nodes) {
    const cp = n.contentProperties || {}, ct = cp.contentType || '';
    const stem = (n.name || '').replace(/\.[^.]+$/, '').toUpperCase();
    if (!stem) continue;
    (stems[stem] = stems[stem] || []).push({
      still: ct.startsWith('image/'),
      motion: ct.startsWith('video/'),
      dur: (cp.video || {}).duration ?? null,
      name: n.name
    });
  }
  let stills = 0, shortVids = 0, paired = 0, examples = [];
  for (const [stem, g] of Object.entries(stems)) {
    const s = g.filter(x => x.still), v = g.filter(x => x.motion);
    stills += s.length;
    const shorts = v.filter(x => x.dur !== null && x.dur <= 4.0);
    shortVids += shorts.length;
    if (s.length && shorts.length) {
      paired++;
      if (examples.length < 5) examples.push(`${stem}: ${g.map(x => x.name).join(' + ')}`);
    }
  }
  say('\n--- Q3: LIVE PHOTO PAIRING (the decision gate) ---');
  say(`  stills sampled              : ${stills}`);
  say(`  short videos (<=4s)         : ${shortVids}`);
  say(`  stems with still + short vid: ${paired}`);
  say(`  => pairing rate             : ${pct(paired, stills)}`);
  if (examples.length) { say('  examples:'); examples.forEach(e => say('   ', e)); }
  else say('  NO PAIRS FOUND -> Live Photo motion likely absent from Amazon.');

  /* -- does a content fetch actually return the original? ---------------- */
  const probe = nodes.find(n => (n.contentProperties || {}).md5);
  if (probe && content) {
    const u = `${content.endsWith('/') ? content : content + '/'}nodes/${probe.id}/content?download=true`
            + (ownerId ? `&ownerId=${encodeURIComponent(ownerId)}` : '');
    try {
      const r = await fetch(u, { credentials: 'include', method: 'GET', headers: { Range: 'bytes=0-1023' } });
      say('\n--- content endpoint check ---');
      say('  status            :', r.status);
      say('  content-type      :', r.headers.get('content-type'));
      say('  content-length    :', r.headers.get('content-length'));
      say('  accept-ranges     :', r.headers.get('accept-ranges'));
      say('  node size expected:', probe.contentProperties.size);
      r.body && r.body.cancel && r.body.cancel();
    } catch (e) { say('content endpoint check: FAILED --', e.message); }
  }

  say('\n=== done ===');
  window.__apltrReport = out.join('\n');
  console.log('%cRun this next, then paste the clipboard to Claude:  copy(window.__apltrReport)',
              'font-weight:bold;font-size:13px;color:#0a0');
})();
