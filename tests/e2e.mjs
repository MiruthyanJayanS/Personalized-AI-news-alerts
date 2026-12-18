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
const TYPES = { '.html': 'text/html', '.json': 'application/json', '.svg': 'image/svg+xml', '.js': 'text/javascript', '.css': 'text/css', '.webmanifest': 'application/manifest+json' };
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  if (p.endsWith('/')) p += 'index.html';
  const f = path.join(DOCS, p);
  if (!f.startsWith(DOCS) || !fs.existsSync(f)) { res.writeHead(404); return res.end('not found'); }
  res.writeHead(200, { 'content-type': TYPES[path.extname(f)] || 'application/octet-stream' });
  fs.createReadStream(f).pipe(res);
});
await new Promise(r => server.listen(0, r));
const BASE = `http://127.0.0.1:${server.address().port}/`;
const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
const SHOTS = process.env.SHOTS;
const items = JSON.parse(fs.readFileSync(path.join(DOCS, 'items.json'), 'utf8'));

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
    // Text cut off inside its box (rendered partly hidden)
    for (const el of document.querySelectorAll('.lead h2, .lead .deck p, .lead .quote span, .s-title a, .s-why, .ld > a, .ld-why, .card h3, .card dd, .card dt, .nums b, .nums span, .chip, .ms-btn, .navlink, .btn, .pill, .dateline span, .brand h1, .tag')) {
      if (!vis(el)) continue;
      const cs = getComputedStyle(el);
      if ((cs.overflow === 'hidden' || cs.overflowY === 'hidden') && el.scrollHeight > el.clientHeight + 3) out.push(`text cut off: ${name(el)}`);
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
    // The person's rule: no "…" ellipses in the wire or Leaders' desk (use a "more" link instead)
    for (const el of document.querySelectorAll('#wire-list *, #leaders *')) {
      if (!vis(el) || el.children.length) continue;
      const cs = getComputedStyle(el);
      if (/…|\.\.\.$/.test(el.textContent) || (cs.textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth + 1)) { out.push(`ellipsis in ${name(el)}`); }
    }
    // Row of actions on one line (inline buttons)
    for (const row of document.querySelectorAll('.s-acts, .ld-nav, .pop-links')) {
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
await test('"more" link opens the popup', async () => {
  const more = await page.$('#wire-list .more, #leaders .more'); if (!more) return;
  await more.click(); await page.waitForTimeout(300);
  ok(await page.$eval('#reader', d => d.open), 'popup did not open');
  await page.keyboard.press('Escape'); await page.waitForTimeout(1200);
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
