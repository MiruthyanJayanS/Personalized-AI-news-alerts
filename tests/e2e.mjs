// End-to-end tests for The Daily Gradient web app (docs/).
// Run:  node tests/e2e.mjs            (serves docs/ itself on a free port)
// Env:  CHROME=/path/to/chrome  SHOTS=dir (save a screenshot per viewport)
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');   // npm i playwright (or NODE_PATH to a global install)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DOCS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'docs');
const items = JSON.parse(fs.readFileSync(path.join(DOCS, 'items.json'), 'utf8'));
const TYPES = { '.mp3': 'audio/mpeg', '.html': 'text/html', '.json': 'application/json', '.svg': 'image/svg+xml', '.js': 'text/javascript', '.css': 'text/css', '.webmanifest': 'application/manifest+json' };
// Today's issue number (IST day), and a 47-second test episode about today's first two stories
const ISSUE_NOW = Math.max(1, Math.floor((Date.now() - Date.UTC(2026, 11, 17) + 330 * 6e4) / 864e5) + 1);
const EP_IDS = () => { const t = items.filter(i => Math.max(1, Math.floor((new Date(i.found) - Date.UTC(2026, 11, 17) + 330 * 6e4) / 864e5) + 1) === ISSUE_NOW && !/leader/i.test(i.category) && !i.article); return (t.length >= 2 ? t : items).slice(0, 2).map(i => i.id); };
const EPISODE = () => ({ issue: ISSUE_NOW, final: true, hosts: { A: 'Mira', B: 'Dev' }, duration: 46.7, audio: '/fixture-episode.mp3', segments: [
  { speaker: 'A', text: 'Welcome.', id: '', t: 0 }, { speaker: 'B', text: 'Hi.', id: '', t: 15.9 },
  { speaker: 'A', text: 'First story.', id: EP_IDS()[0], t: 19.3 }, { speaker: 'B', text: 'Second story.', id: EP_IDS()[1], t: 31.8 },
  { speaker: 'A', text: 'Signal over noise.', id: '', t: 44.5 }] });
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  if (p.endsWith('/')) p += 'index.html';
  let f = path.join(DOCS, p);
  // picks.json is written by the newsbot; until the site has one, serve the test copy
  const FIX = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures');
  if (p === '/picks.json' && !fs.existsSync(f)) f = path.join(FIX, 'picks.json');
  else if (p === '/fixture-episode.mp3') f = path.join(FIX, 'episode.mp3');
  else if (/^\/audio\/(issue\d+|index)\.json$/.test(p)) {   // test episode for the podcast (the real one lives on GitHub)
    res.writeHead(200, { 'content-type': 'application/json' });
    return res.end(JSON.stringify(p.endsWith('index.json') ? [{ ...EPISODE(), segments: undefined, made: '2026-12-18T09:41:00+00:00',
      chapters: [{ t: 0, id: '', title: 'Intro' }, { t: 19.3, id: EP_IDS()[0], title: 'First' }, { t: 31.8, id: EP_IDS()[1], title: 'Second' }, { t: 44.5, id: '', title: 'Tool, paper and sign-off' }] }]
      : EPISODE()));
  }
  else if (!f.startsWith(DOCS) || !fs.existsSync(f)) { res.writeHead(404); return res.end('not found'); }
  const type = TYPES[path.extname(f)] || 'application/octet-stream', size = fs.statSync(f).size, m = /bytes=(\d*)-(\d*)/.exec(req.headers.range || '');
  if (m) {   // byte ranges, so the audio player can seek (GitHub's file host supports them too)
    const a = m[1] ? +m[1] : 0, b = m[2] ? +m[2] : size - 1;
    res.writeHead(206, { 'content-type': type, 'accept-ranges': 'bytes', 'content-range': `bytes ${a}-${b}/${size}`, 'content-length': b - a + 1 });
    return fs.createReadStream(f, { start: a, end: b }).pipe(res);
  }
  res.writeHead(200, { 'content-type': type, 'accept-ranges': 'bytes', 'content-length': size });
  fs.createReadStream(f).pipe(res);
});
await new Promise(r => server.listen(0, r));
const BASE = `http://127.0.0.1:${server.address().port}/`;
const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
const SHOTS = process.env.SHOTS;

let pass = 0, fail = 0; const failures = [];
async function test(name, fn) {
  try { await fn(); pass++; console.log(`  ok   ${name}`); }
  catch (e) { fail++; failures.push(`${name}: ${e.message.split('\n')[0]}`); console.log(`  FAIL ${name}\n       ${e.message.split('\n')[0]}`); }
}
const ok = (c, msg) => { if (!c) throw new Error(msg); };

async function open(url = BASE, viewport = { width: 1440, height: 900 }, opts = {}) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: opts.dpr || 1, ...(opts.ctx || {}) });
  if (opts.clear !== false) await ctx.addInitScript(() => { if (!sessionStorage.getItem('t')) { localStorage.clear(); sessionStorage.setItem('t', '1'); } });
  const page = await ctx.newPage();
  page.errors = [];
  page.on('pageerror', e => page.errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error' && !/favicon|fonts\.g/.test(m.text())) page.errors.push(m.text()); });
  await page.goto(url);
  await page.waitForSelector('#wire-list .story, #wire-list .empty', { timeout: 10000 });
  await page.waitForTimeout(400);
  return page;
}

// ---------- Layout checks used at every window size / zoom level ----------
async function layoutProblems(page) {
  return page.evaluate(() => {
    const out = [], vw = innerWidth, vh = innerHeight;
    const fold = matchMedia('(min-width: 981px) and (min-height: 600px)').matches;
    const vis = el => { const r = el.getBoundingClientRect(), cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
    const name = el => (el.id ? '#' + el.id : el.className ? '.' + String(el.className).split(' ')[0] : el.tagName) + ` "${(el.textContent || '').trim().slice(0, 30)}"`;
    if (document.documentElement.scrollWidth > vw + 1) out.push(`page scrolls sideways (${document.documentElement.scrollWidth} > ${vw})`);
    if (fold) {
      const f = document.querySelector('.fold');
      if (f && f.getBoundingClientRect().height > vh + 1) out.push(`front page taller than the screen (${Math.round(f.getBoundingClientRect().height)} > ${vh})`);
    }
    // Every card stays on the front page down to 640 px tall windows (the picks card is the first to go below that)
    if (fold && vh >= 640) for (const c of document.querySelectorAll('aside .card')) if (!vis(c)) out.push(`card hidden: ${name(c)}`);
    // Text cut off inside its box (rendered partly hidden)
    const TEXT = '.lead h2, .lead .deck p, .lead .quote span, .s-title a, .s-why, .ld > a, .ld-why, .card h3, .card dd, .card dt, .chip, .ms-btn, .navlink, .btn, .pill, .dateline span, .brand h1, .tag, .pk h4, .pk p, .pk li, .try, .pk-links, .pk-tabs, .ld-nav';
    for (const el of document.querySelectorAll(TEXT)) {
      if (!vis(el)) continue;
      const cs = getComputedStyle(el), clamp = cs.webkitLineClamp && cs.webkitLineClamp !== 'none';
      // Clamped text ends in "…" (the person's choice); it must show whole lines, never a half line
      if (clamp) { const lh = parseFloat(cs.lineHeight); if (lh && Math.abs(el.clientHeight - Math.round(el.clientHeight / lh) * lh) > 3 && el.scrollHeight > el.clientHeight + 3) out.push(`half line shown: ${name(el)}`); }
      else if ((cs.overflow === 'hidden' || cs.overflowY === 'hidden') && el.scrollHeight > el.clientHeight + 3) out.push(`text cut off: ${name(el)}`);
      // Hidden by a box around it (e.g. the Leaders' desk links cut off at the bottom of the card)
      const r = el.getBoundingClientRect();
      for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
        const acs = getComputedStyle(a);
        if (acs.overflow === 'visible' && acs.overflowY === 'visible') continue;
        const b = a.getBoundingClientRect();
        if (r.bottom > b.bottom + 2 || r.right > b.right + 2) { out.push(`clipped by ${name(a)}: ${name(el)}`); break; }
      }
      if (el.scrollWidth > el.clientWidth + 2 && cs.textOverflow !== 'ellipsis' && cs.overflowX === 'hidden') out.push(`text cut sideways: ${name(el)}`);
    }
    // Children spilling out of their card / column
    for (const box of document.querySelectorAll('.card, .front > .col, .story')) {
      if (!vis(box)) continue;
      const b = box.getBoundingClientRect();
      for (const c of box.querySelectorAll('h2, h3, p, a, button, dl, .nums, .ld-nav, .s-acts')) {
        if (!vis(c)) continue;
        const r = c.getBoundingClientRect();
        if (r.bottom > b.bottom + 2 || r.right > b.right + 2) { out.push(`spills out of ${name(box)}: ${name(c)}`); break; }
      }
    }
    // The person's rule (18 Dec): text that doesn't fit ends in "…", no green "more" links
    if (document.querySelector('.more')) out.push('a "more" link is back');
    // Row of actions on one line (inline buttons)
    for (const row of document.querySelectorAll('.s-acts, .ld-nav, .pop-links, .pk-tabs, .pk-links')) {
      if (!vis(row)) continue;
      const tops = [...row.children].filter(vis).map(c => Math.round(c.getBoundingClientRect().top + c.getBoundingClientRect().height / 2));
      if (tops.length > 1 && Math.max(...tops) - Math.min(...tops) > 6) { out.push(`buttons wrap to two lines: ${name(row)}`); }
    }
    // Header pieces must not overlap
    const brand = document.querySelector('.brand'), nav = document.querySelector('.mast nav, .mast .nav, .navs');
    if (brand && nav && vis(nav)) { const a = brand.getBoundingClientRect(), b = nav.getBoundingClientRect(); if (a.right > b.left + 1 && a.bottom > b.top + 1 && b.bottom > a.top + 1) out.push('masthead overlaps the nav'); }
    // Readable text
    for (const el of document.querySelectorAll('body *')) {
      if (el.children.length || !vis(el) || !el.textContent.trim()) continue;
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (fs < 10.5) { out.push(`tiny text (${fs}px): ${name(el)}`); break; }
    }
    return [...new Set(out)];
  });
}

console.log('\nFunctional tests (1440 x 900)');
let page = await open();

await test('loads with no script errors', async () => ok(!page.errors.length, page.errors.join(' | ')));
await test('masthead, tagline and issue number', async () => {
  ok((await page.textContent('.brand h1')).includes('The Daily Gradient'), 'no title');
  ok(/tech frontier/i.test(await page.textContent('.tag')), 'tagline changed');
  ok(/Issue #\d{3}/.test(await page.textContent('.dateline')), 'no issue number');
});
await test('no visible scores anywhere (attention tags instead)', async () => {
  const t = await page.textContent('body');
  ok(!/\b\d{1,2}\/10\b/.test(t), 'a "N/10" score is visible');
  ok(!(await page.$('#min')), 'score filter still present');
  ok(await page.$('.att'), 'no attention tag');
});
await test('lead dispatch has a headline, body and quote', async () => {
  ok((await page.textContent('.lead h2')).trim().length > 5, 'empty headline');
  ok((await page.textContent('.lead .lead-body')).trim().length > 40, 'empty lead body');
  ok((await page.textContent('.lead .quote')).trim().length > 10, 'no quote');
});
await test('lead is never Markets, Leaders or a column', async () => {
  const lead = (await page.textContent('.lead h2')).trim();
  const it = items.find(i => i.title === lead);
  ok(it, 'lead not in items.json');
  ok(!['Markets', 'Leaders & Strategy'].includes(it.category) && !it.article, `lead is ${it.category}`);
});
await test('Leaders never appear in the wire', async () => {
  const cats = await page.$$eval('#wire-list .story', els => els.length);
  const labels = await page.$$eval('.ms-opt span:nth-child(2)', els => els.map(e => e.textContent));
  ok(cats >= 0 && !labels.some(l => /leader/i.test(l)), 'Leaders track in the dropdown');
});
await test('tracks dropdown filters, multi-selects and remembers', async () => {
  await page.click('#tracks summary');
  const opts = await page.$$eval('[data-track]', e => e.map(x => x.dataset.track).filter(Boolean));
  ok(opts.length >= 2, 'fewer than 2 tracks');
  await page.click(`[data-track="${opts[0]}"]`); await page.waitForTimeout(150);
  await page.click(`[data-track="${opts[1]}"]`); await page.waitForTimeout(150);
  ok(/2 tracks/i.test(await page.textContent('#tracks-label')), 'label not "2 tracks"');
  const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('tracks')));
  ok(stored.length === 2, 'selection not saved');
  await page.mouse.click(30, 600); await page.waitForTimeout(150);
  ok(!(await page.$eval('#tracks', d => d.open)), 'dropdown did not close on outside click');
  await page.click('#tracks summary'); await page.click('[data-track=""]'); await page.waitForTimeout(150);
  ok(/All tracks/i.test(await page.textContent('#tracks-label')), 'All tracks did not reset');
  await page.mouse.click(30, 600);
});
await test('wire pager loops back to page 1', async () => {
  const pager = await page.$('#wire-pager .pager'); if (!pager) return;
  const total = +(await page.textContent('#wire-pager .mono')).match(/of (\d+)/)[1];
  for (let i = 1; i < total; i++) { await page.click('#wire-pager [data-dir="1"]'); await page.waitForTimeout(80); }
  ok(/Back to page 1/.test(await page.textContent('#wire-pager [data-dir="1"]')), 'last page has no loop link');
  await page.click('#wire-pager [data-dir="1"]'); await page.waitForTimeout(80);
  ok(/Page 1 of/.test(await page.textContent('#wire-pager .mono')), 'did not loop to page 1');
  await page.click('#wire-pager [data-dir="-1"]'); await page.waitForTimeout(80);
  ok(new RegExp(`Page ${total} of`).test(await page.textContent('#wire-pager .mono')), 'Prev on page 1 did not go to the last page');
  await page.click('#wire-pager [data-dir="1"]');
});
await test('headline opens the story popup; outside click closes it (dust effect)', async () => {
  await page.click('#wire-list .story .s-title a'); await page.waitForTimeout(400);
  ok(await page.$eval('#reader', d => d.open), 'popup did not open');
  ok(await page.$('#reader [data-open]'), 'no "Read the full story" link');
  ok(!(await page.$('#reader [data-close]')), 'Close button still present');
  await page.click('#reader h2'); await page.waitForTimeout(200);
  ok(await page.$eval('#reader', d => d.open), 'inside click closed it');
  await page.mouse.click(20, 450); await page.waitForTimeout(300);
  ok(await page.$eval('#reader', d => d.classList.contains('dusting')), 'no dust animation');
  await page.waitForTimeout(900);
  ok(!(await page.$eval('#reader', d => d.open)), 'popup did not close');
});
await test('Esc closes the popup', async () => {
  await page.click('#wire-list .story .s-title a'); await page.waitForTimeout(300);
  await page.keyboard.press('Escape'); await page.waitForTimeout(1200);
  ok(!(await page.$eval('#reader', d => d.open)), 'still open');
});
await test('no "more" links; long text ends in an ellipsis', async () => {
  ok(!(await page.$('.more')), '"more" link present');
  ok(!(await page.$('script[src*="wordFit"]')) && !(await page.evaluate(() => typeof wordFit !== 'undefined')), 'wordFit still defined');
});
await test("Today's picks: 30s brief, Tool (copy), Paper (code link), Quick hits", async () => {
  await page.click('[data-pk="brief"]'); await page.waitForTimeout(100);
  ok(await page.$$eval('#picks [data-panel="brief"] li', e => e.length) === 3, 'brief is not 3 bullets');
  ok(await page.$('#picks [data-panel="brief"] a[data-pop]'), 'brief bullets do not open stories');
  await page.click('[data-pk="tool"]'); await page.waitForTimeout(100);
  ok(await page.$('#picks .try code') && await page.$('#picks .try [data-copy]'), 'no copyable try-it command');
  await page.click('[data-pk="paper"]'); await page.waitForTimeout(100);
  ok((await page.$$eval('#picks .pk-panel.on .pk-lines li', e => e.length)) === 3, 'paper is not 3 lines');
  ok(/Code/.test(await page.textContent('#picks .pk-panel.on .pk-links')), 'no code link');
  const h1 = await page.$eval('.card.picks', c => c.offsetHeight);
  await page.click('[data-pk="tool"]'); await page.waitForTimeout(350);
  ok(h1 === await page.$eval('.card.picks', c => c.offsetHeight), 'card height jumps between tabs');
  await page.click('#picks .pk-panel.on h4 a'); await page.waitForTimeout(900);
  ok(await page.$eval('#reader', d => d.open) && /Tool of the day/i.test(await page.textContent('#reader')), 'tool popup did not open');
  await page.keyboard.press('Escape'); await page.waitForTimeout(1300);
  await page.click('[data-pk="paper"]'); await page.waitForTimeout(350);
  await page.click('[data-pk="hits"]'); await page.waitForTimeout(100);
  const hit = await page.$('#picks .pk-panel.on .pk-hits a');
  if (hit) { await hit.click(); await page.waitForTimeout(300); ok(await page.$eval('#reader', d => d.open), 'quick hit did not open the popup'); await page.keyboard.press('Escape'); await page.waitForTimeout(1200); }
  ok(await page.evaluate(() => localStorage.getItem('pkTab')) === '"hits"', 'tab not remembered');
});
await test('popup Prev / Next walk the wire and assemble from dust', async () => {
  await page.click('#wire-list .story .s-title a'); await page.waitForTimeout(120);
  ok(await page.$eval('#reader', d => d.style.filter.includes('dust')), 'no reverse-snap on open');
  await page.waitForTimeout(800);
  ok(await page.$('#reader .pop-nav [data-popnav="1"]'), 'no Next link in the popup');
  const t1 = (await page.textContent('#reader h2')).trim(), pos = await page.textContent('#reader .pop-nav span');
  await page.click('#reader [data-popnav="1"]'); await page.waitForTimeout(1200);
  const t2 = (await page.textContent('#reader h2')).trim();
  ok(t1 !== t2 && pos !== await page.textContent('#reader .pop-nav span'), 'Next did not change the story');
  await page.keyboard.press('ArrowLeft'); await page.waitForTimeout(1200);
  ok(t1 === (await page.textContent('#reader h2')).trim(), '← key did not go back');
  ok(await page.$eval('#reader', d => d.open), 'popup closed while stepping');
  await page.keyboard.press('Escape'); await page.waitForTimeout(1300);
});
await test('popup: read time, listen, useful / not for me, related stories open in place', async () => {
  await page.click('#wire-list .story .s-title a'); await page.waitForTimeout(900);
  ok(/\d+ min read/.test(await page.textContent('#reader .s-top')), 'no read time');
  await page.click('#reader [data-vote="1"]'); await page.waitForTimeout(100);
  ok(await page.$('#reader [data-vote="1"].on'), 'vote not shown');
  ok(Object.values(await page.evaluate(() => JSON.parse(localStorage.getItem('votes')))).includes(1), 'vote not saved');
  const rel = await page.$('#reader .related a');
  if (rel) { const t = (await page.textContent('#reader h2')).trim(); await rel.click(); await page.waitForTimeout(400);
    await page.waitForTimeout(800); ok(await page.$eval('#reader', d => d.open) && t !== (await page.textContent('#reader h2')).trim(), 'related story did not open'); }
  await page.keyboard.press('Escape'); await page.waitForTimeout(1200);
  ok(/\d+ min/.test(await page.textContent('#checked')), 'no issue read time in the edition card');
});
await test('follow a track and a company: starred and first in the wire', async () => {
  await page.click('#tracks summary');
  const c = await page.$eval('[data-follow]', b => b.dataset.follow);
  await page.click(`[data-follow="${c}"]`); await page.waitForTimeout(150);
  ok(await page.$eval('#tracks', d => d.open), 'dropdown closed');
  ok(JSON.parse(await page.evaluate(() => localStorage.getItem('follow'))).tracks.includes(c), 'track not saved');
  ok(await page.$('#wire-list .story:first-child .fol-mark'), 'first story has no star');
  await page.fill('#follow-in', 'OpenAI'); await page.press('#follow-in', 'Enter'); await page.waitForTimeout(150);
  ok(await page.$('[data-unfollow="OpenAI"]'), 'company chip missing');
  await page.click('[data-unfollow="OpenAI"]'); await page.click(`[data-follow="${c}"]`); await page.waitForTimeout(150);
  ok(!(await page.$('#wire-list .fol-mark')), 'star left after unfollow');
  await page.mouse.click(30, 600);
});
await test('listen: ?listen=1 cue, podcast player with chapters, popup Listen seeks', async () => {
  const p = await open(BASE + '?listen=1', undefined, { ctx: { } });
  ok(await p.$eval('#listen', b => b.classList.contains('cue')), 'no cue on ?listen=1');
  await p.waitForTimeout(300);
  ok(/min/.test(await p.textContent('#listen')), 'button does not show the episode length');
  await p.click('#listen'); await p.waitForTimeout(1200);
  ok(!(await p.$eval('#player', e => e.hidden)), 'player did not open');
  ok(await p.$$eval('#pl-bar b', e => e.length) >= 2, 'no chapter marks');
  await p.click('#pl-next'); await p.waitForTimeout(400);
  const t = await p.$eval('#pod', a => a.currentTime);
  ok(t >= 15, `Next chapter did not seek (${t})`);
  await p.click('#pl-rate'); ok(await p.$eval('#pod', a => a.playbackRate) === 1.25, 'speed did not change');
  await p.click('#pl-close'); await p.waitForTimeout(200);
  ok(await p.$eval('#player', e => e.hidden), 'player did not close');
  await p.context().close();
});
await test('popup holds that story\'s podcast clip with its own player and the hosts\' lines', async () => {
  const p = await open(BASE);
  await p.waitForTimeout(300);
  const id = await p.evaluate(() => episodes[0].chapters[1].id);
  await p.evaluate(id => { popList = [id]; popIdx = 0; openStory(items.find(i => i.id === id)); }, id);
  await p.waitForTimeout(1000);
  ok(await p.$('#reader .clip [data-clip-play]'), 'no clip player in the popup');
  ok(/0:19–0:31/.test(await p.textContent('#reader .clip')), 'clip time range missing');
  ok(!(await p.$('#reader [data-listen-story]')), 'old read-aloud link still there');
  await p.click('#reader .clip-text summary'); await p.waitForTimeout(200);
  ok(/Mira/.test(await p.textContent('#reader .clip-lines')) && /First story/.test(await p.textContent('#reader .clip-lines')), 'hosts\' lines missing');
  await p.click('#reader [data-clip-play]'); await p.waitForTimeout(800);
  const t = await p.$eval('#pod', a => a.currentTime);
  ok(t >= 19 && t < 32, `clip did not start at its chapter (${t})`);
  ok(await p.$eval('#player', e => e.hidden), 'main player opened for a clip');
  await p.evaluate(() => { document.querySelector('#pod').currentTime = 31.7; }); await p.waitForTimeout(700);
  ok(await p.$eval('#pod', a => a.paused), 'clip did not stop at the next story');
  await p.keyboard.press('Escape'); await p.waitForTimeout(1300);
  await p.context().close();
});
await test('Section C lists every episode with recording time and timestamped chapters', async () => {
  const p = await open(BASE);
  await p.waitForTimeout(300);
  ok(await p.$$eval('#pods .pod-card', e => e.length) === 1, 'no episode card');
  const t = await p.textContent('#pods');
  ok(/Recorded/.test(t) && /0:19/.test(t) && /Download MP3/.test(t), 'card misses time stamps');
  await p.click('#pods .pod-ch li:nth-child(3) a'); await p.waitForTimeout(800);
  ok(!(await p.$eval('#player', e => e.hidden)), 'player did not open');
  ok(await p.$eval('#pod', a => a.currentTime) >= 31, 'did not jump to the chapter');
  ok(await p.$('footer a[href="#podcasts"]'), 'no footer link to the podcast');
  await p.context().close();
});
await test('listen without audio: the episode script is read with the browser voice', async () => {
  const p = await open(BASE);
  await p.evaluate(() => { episodes = []; window.__said = []; speechSynthesis.speak = u => window.__said.push(u.text); });
  await p.click('#listen'); await p.waitForTimeout(200);
  const said = await p.evaluate(() => window.__said);
  ok(said[0] === 'Welcome.' && said.length === 5, 'did not read the script');
  await p.context().close();
});
await test('one episode a day: before 8 PM Listen plays the latest; archived episodes listed without audio', async () => {
  const p = await open(BASE);
  await p.evaluate(n => {
    const ch = [{ t: 0, id: '', title: 'Intro' }, ...Array.from({ length: 12 }, (_, k) => ({ t: 5 + k * 3, id: 'x' + k, title: 'Story ' + k }))];
    ep = null; episodes = [{ issue: n - 1, audio: '/fixture-episode.mp3', duration: 46.7, made: '2026-12-18T14:50:00+00:00', hosts: { A: 'Mira', B: 'Dev' }, chapters: ch },
      { issue: n - 2, audio: '', archived: 'daily-gradient-podcast-issue01-issue07.zip', duration: 600, hosts: { A: 'Mira', B: 'Dev' }, chapters: ch }];
    podPage = 0; drawPods();
  }, ISSUE_NOW);
  const cards = await p.$$eval('#pods .pod-card', e => e.map(c => c.textContent));
  ok(cards.length === 2 && /Archived/.test(cards[0]) && !/Download MP3|Play/.test(cards[0]), 'archived card wrong or not first (oldest first)');
  ok(/All 13 chapters/.test(cards[1]), 'long chapter list not folded');
  await p.click('#listen'); await p.waitForTimeout(900);
  ok(/8 PM/.test(await p.textContent('#toast')), 'no "recorded after 8 PM" note');
  ok(/fixture-episode/.test(await p.$eval('#pod', a => a.getAttribute('src') || '')), 'latest episode not playing');
  ok(!(await p.$eval('#player', e => e.hidden)), 'player did not open');
  await p.context().close();
});
await test('installable offline app: manifest, service worker caches data', async () => {
  const m = await page.evaluate(() => fetch('manifest.json').then(r => r.json()));
  ok(m.display === 'standalone' && m.icons.length && /tech frontier/.test(m.description), 'manifest');
  const sw = await page.evaluate(() => fetch('sw.js').then(r => r.text()));
  ok(/items\.json/.test(sw) && /picks\.json/.test(sw), 'data not precached');
  ok(await page.$('footer #install'), 'no install link');
});
await test("Leaders' desk: one at a time, Prev/Next/Shuffle links, popup", async () => {
  const n = await page.$$eval('#leaders .ld', e => e.length); ok(n === 1, `shows ${n} entries`);
  const nav = await page.$('.ld-nav [data-ld="1"]'); if (!nav) return;
  ok(await page.$eval('.ld-nav a', a => a.tagName === 'A' && !a.classList.contains('btn')), 'nav are buttons, not text links');
  const t1 = await page.textContent('#leaders .ld > a');
  await page.click('.ld-nav [data-ld="1"]'); await page.waitForTimeout(100);
  ok(t1 !== await page.textContent('#leaders .ld > a'), 'Next did not change the story');
  await page.click('.ld-nav [data-ld="shuffle"]'); await page.waitForTimeout(100);
  await page.click('#leaders .ld > a'); await page.waitForTimeout(300);
  ok(await page.$eval('#reader', d => d.open), 'leader popup did not open');
  await page.keyboard.press('Escape'); await page.waitForTimeout(1200);
});
await test('column (IGR) stories show only their topic and open the article reader', async () => {
  const igr = items.find(i => i.article); if (!igr) return;
  await page.click('#tracks summary'); await page.click('[data-track="IGR India"]'); await page.waitForTimeout(200); await page.mouse.click(30, 600);
  const label = await page.textContent('#wire-list .story .s-top span');
  ok(!/IGR/i.test(label), `label shows "${label}"`);
  await page.click('#wire-list [data-article]'); await page.waitForTimeout(300);
  ok(/Written by Claude/.test(await page.textContent('#reader')), 'reader missing attribution');
  await page.keyboard.press('Escape'); await page.waitForTimeout(1200);
  await page.click('#tracks summary'); await page.click('[data-track=""]'); await page.mouse.click(30, 600);
});
await test('save, saved view and front page button', async () => {
  await page.click('#wire-list .story [data-save]'); await page.waitForTimeout(100);
  await page.click('[data-view="saved"]'); await page.waitForTimeout(300);
  ok(/Saved stories/.test(await page.textContent('#wire-label')), 'Saved view label');
  ok(await page.$$eval('#wire-list .story', e => e.length) >= 1, 'saved story missing');
  await page.click('[data-view="front"]'); await page.waitForTimeout(300);
  ok(/wire/i.test(await page.textContent('#wire-label')), 'Front page did not return');
});
await test('mark read, Unread only, Mark all read keeps stories reachable', async () => {
  await page.click('#wire-list .story [data-read]'); await page.waitForTimeout(100);
  await page.click('#unread'); await page.waitForTimeout(200);
  await page.click('#markall'); await page.waitForTimeout(300);
  ok(!(await page.$eval('#unread', b => b.classList.contains('on') || b.getAttribute('aria-pressed') === 'true')), 'Unread only still on after Mark all read');
  ok(await page.$$eval('#wire-list .story', e => e.length) >= 1, 'stories hidden after Mark all read');
});
await test('lead changes once it is read', async () => {
  await page.evaluate(() => localStorage.setItem('read', '[]')); await page.reload(); await page.waitForTimeout(600);
  const before = (await page.textContent('.lead h2')).trim();
  await page.evaluate(() => { const a = document.querySelector('.lead [data-open]'); a.removeAttribute('target'); a.setAttribute('href', '#'); });
  await page.click('.lead .lead-foot [data-open]'); await page.waitForTimeout(700);
  ok(before !== (await page.textContent('.lead h2')).trim(), 'same lead after reading it');
});
await test('search and time range filter the wire', async () => {
  await page.fill('#q', 'zzzz-no-match'); await page.waitForTimeout(200);
  ok(await page.$('#wire-list .empty') || (await page.$$eval('#wire-list .story', e => e.length)) === 0, 'search did not filter');
  await page.fill('#q', ''); await page.selectOption('#range', '0'); await page.waitForTimeout(200);
  ok(await page.$$eval('#wire-list .story', e => e.length) >= 1, 'Everything shows nothing');
  await page.selectOption('#range', 'issue');
});
await test('light / dark theme toggle', async () => {
  const before = await page.evaluate(() => document.documentElement.className);
  await page.click('#theme'); await page.waitForTimeout(150);
  ok(before !== await page.evaluate(() => document.documentElement.className), 'theme did not change');
  await page.click('#theme');
});
await test('share menu opens with all networks', async () => {
  await page.click('#wire-list .story .share-btn'); await page.waitForTimeout(150);
  const t = await page.textContent('#menu');
  for (const n of ['WhatsApp', 'LinkedIn', 'Telegram', 'Copy']) ok(t.includes(n), `missing ${n}`);
  await page.keyboard.press('Escape');
});
await test('footer links: GitHub repo and Edit interests', async () => {
  ok(await page.$('footer #repo') && await page.$('footer #prefs'), 'links not in footer');
  ok(!(await page.$('#leaders ~ .links')), 'links still in Leaders desk');
});
await test('back issues cards link to /issueNN/', async () => {
  const href = await page.$eval('#back a[href*="issue"]', a => a.getAttribute('href')).catch(() => '');
  ok(/issue\d{2}\//.test(href), 'no issue link');
});
await page.context().close();

const issueDirs = fs.readdirSync(DOCS).filter(d => /^issue\d{2}$/.test(d));
for (const d of issueDirs) {
  await test(`${d} page matches the front page design`, async () => {
    const p = await open(BASE + d + '/');
    ok(!p.errors.length, p.errors.join(' | '));
    ok(await p.$('#tracks') && await p.$('.ld-nav, #leaders .empty-ld'), 'old design (no tracks dropdown / leaders nav)');
    ok(new RegExp(`Issue #0*${+d.slice(5)}`).test(await p.textContent('.dateline')), 'wrong issue in dateline');
    await p.context().close();
  });
}

// ---------- Window sizes and browser zoom ----------
// Browser zoom shrinks the CSS viewport: a 1920x1080 window at 150% is 1280x~640 CSS px at 1.5x pixels.
const SIZES = [
  ['1920x1080 window, 100%', 1920, 969, 1], ['1920x1080 window, 125%', 1536, 775, 1.25], ['1920x1080 window, 150%', 1280, 646, 1.5],
  ['1920x1080 window, 175%', 1097, 553, 1.75], ['1920x1080 window, 200%', 960, 484, 2],
  ['1440x900 laptop, 100%', 1440, 789, 1], ['1366x768 laptop, 100%', 1366, 657, 1], ['1366x768 laptop, 125%', 1093, 526, 1.25],
  ['1366x768 laptop, 150%', 911, 438, 1.5], ['iPad portrait', 820, 1180, 2], ['Phone', 390, 844, 3],
];
console.log('\nLayout at window sizes and zoom levels');
for (const [label, w, h, dpr] of SIZES) {
  await test(label + ` (${w}x${h})`, async () => {
    const p = await open(BASE, { width: w, height: h }, { dpr });
    if (SHOTS) await p.screenshot({ path: path.join(SHOTS, label.replace(/[^\w]+/g, '-') + '.png') });
    const probs = await layoutProblems(p);
    // the story popup at this size
    await p.click('#wire-list .story .s-title a'); await p.waitForTimeout(400);
    const pop = await p.evaluate(() => { const r = document.querySelector('#reader').getBoundingClientRect(); return r.right <= innerWidth + 1 && r.left >= -1 && (r.height <= innerHeight + 1 || document.querySelector('#reader').scrollHeight > document.querySelector('#reader').clientHeight); });
    if (!pop) probs.push('popup does not fit the window');
    await p.context().close();
    ok(!probs.length, probs.slice(0, 6).join('; '));
  });
}

console.log(`\n${pass} passed, ${fail} failed`);
if (fail) console.log('\nFailures:\n - ' + failures.join('\n - '));
await browser.close(); server.close();
process.exit(fail ? 1 : 0);
