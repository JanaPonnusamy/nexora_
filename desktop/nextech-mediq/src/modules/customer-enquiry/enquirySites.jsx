// Customer Enquiry -> supplier websites: search every enquiry product on every
// supplier portal saved in the DB (this store's first, then other stores'),
// report the results product × supplier, put chosen products in a site's cart,
// and -- only after the user confirms -- place the order on that site.
//
// Built on the same page primitives as Procurement's website check
// (procurement-workspace/siteCheck.js): generic sites and RetailOrders
// (<distributor>.retailorders.in), including picking the right distributor
// when several suppliers share one RetailOrders host (Annai / Thanthai).
import { useCallback, useRef, useState } from 'react';
import {
  pageAdd, pageHighlight, pageOpenCart, pageResults, pageSearch, roAdd, roCart, roEnter, roPick, roResults, roSearch,
  siteBestMatch, siteDecide, siteInCart, siteKind, siteOffer, siteQuery, siteScript, siteStock, siteTokens,
} from '../procurement-workspace/siteCheck.js';
import { legacySupplierPortals } from '../../services/legacyOrderService.js';

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };
const hostOf = (u) => { try { return new URL(u).host.toLowerCase(); } catch { return ''; } };

const ADAPTERS = {
  generic: { search: pageSearch, results: pageResults, pick: null, add: pageAdd, cart: null },
  retailorders: { search: roSearch, results: roResults, pick: roPick, add: roAdd, cart: roCart },
};

export const CELL_LABEL = {
  searching: 'Searching…', available: 'Available', partial: 'Short stock', check: 'Found — check',
  none: 'Not available', cart: 'In cart', blocked: 'Not readable', adding: 'Adding…',
};
const BLOCK_TEXT = {
  login: 'Sign in on the site — it shows its login page',
  'pick-distributor': 'Open this distributor’s New Order page on the site',
  'no-search': 'No product search box on this page',
};

// Runs INSIDE a RetailOrders site (self-contained). Several suppliers can share
// one RetailOrders host (annaipharmadistributor.retailorders.in lists ANNAI and
// THANTHAI under My Distributors), so the right distributor must be active
// before searching. Order of attempts:
//   1. New Order page with a distributor <select>: pick the matching option;
//   2. My Distributors list: click the card whose NAME (first line -- the
//      card also carries the address) matches. The site header/nav also shows
//      a distributor name, so anything inside header/nav is ignored.
// Returns { ok, how } or { ok: false, reason, seen } with the names it saw.
export function roSelectDistributor(supplierName) {
  const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
  const want = norm(supplierName);
  if (!want) return { ok: false, reason: 'no-name' };
  const words = want.split(' ');
  const score = (text) => {
    const t = norm(text);
    if (!t) return 0;
    if (t === want) return 3;
    if (t.startsWith(want) || want.startsWith(t)) return 2;
    const have = new Set(t.split(' '));
    const hit = words.filter((w) => have.has(w)).length;
    return hit >= Math.min(2, words.length) && hit / words.length >= 0.6 ? 1 : 0;
  };
  const visible = (el) => el.getClientRects().length > 0;
  const inChrome = (el) => Boolean(el.closest('header, nav, .navbar, [class*="navbar" i], [class*="header" i], [class*="topbar" i]'));

  // 1. a distributor dropdown on the New Order page
  for (const sel of document.querySelectorAll('select')) {
    if (!visible(sel)) continue;
    const opts = [...sel.options].map((o) => ({ o, s: score(o.text) })).filter((x) => x.s > 0).sort((a, b) => b.s - a.s);
    if (!opts.length) continue;
    const pick = opts[0].o;
    if (sel.value !== pick.value) {
      sel.value = pick.value;
      sel.dispatchEvent(new Event('input', { bubbles: true }));
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    return { ok: true, how: 'select', picked: pick.text.trim() };
  }

  // 2. the My Distributors list
  if (!/nav\/distributors/.test(location.hash)) return { ok: false, reason: 'not-distributors' };
  const seen = [];
  let best = null;
  for (const el of document.querySelectorAll('h1, h2, h3, h4, h5, h6, p, span, div, a, li, label, strong, b')) {
    if (!visible(el) || inChrome(el) || el.children.length > 3) continue;
    const first = String(el.innerText || '').split('\n').map((s) => s.trim()).find(Boolean) || '';
    if (!/PHARMA|MEDICAL|AGENC|DISTRIBUT|SUPPL|TRADER|ENTERPRIS|HEALTH|DRUG/i.test(first) || /approved suppliers/i.test(first)) continue;
    if (!seen.includes(first)) seen.push(first);
    const s = score(first);
    // Prefer the strongest match, then the smallest (innermost) element.
    if (s > 0 && (!best || s > best.s || (s === best.s && best.el.contains(el)))) best = { el, s };
  }
  if (!best) return { ok: false, reason: 'distributor-not-found', seen: seen.slice(0, 8) };
  // Click the innermost element (the name): the click bubbles up, so it
  // reaches a handler on the name itself AND on the card around it.
  // (Clicking the card would never reach a handler sitting on the name.)
  best.el.scrollIntoView({ block: 'center' });
  ['mousedown', 'mouseup', 'click'].forEach((type) => best.el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window })));
  return { ok: true, how: 'list', picked: String(best.el.innerText || '').split('\n')[0].trim() };
}

// Which distributor the New Order page has selected: a native <select>, or
// the custom dropdown button beside the Product Search box ("THANTHAI PHARMA
// DI… ▾"). { known: false } when the page does not show one.
export function roActiveDistributor(supplierName) {
  const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
  const want = norm(supplierName);
  const same = (text) => {
    const t = norm(text); // a cut-off "THANTHAI PHARMA DI" still matches by prefix
    return Boolean(t) && t.length >= 6 && (t === want || want.startsWith(t) || t.startsWith(want));
  };
  const NAMEISH = /PHARMA|MEDICAL|AGENC|DISTRIBUT|SUPPL|TRADER|ENTERPRIS|DRUG|HEALTH/i;
  const visible = (el) => el.getClientRects().length > 0;
  const inChrome = (el) => Boolean(el.closest('header, nav, .navbar, [class*="navbar" i], [class*="header" i], [class*="topbar" i]'));
  const sel = [...document.querySelectorAll('select')].find((s) => visible(s) && s.selectedIndex >= 0 && NAMEISH.test(s.options[s.selectedIndex]?.text || ''));
  if (sel) {
    const name = sel.options[sel.selectedIndex].text.trim();
    return { known: true, name, match: same(name) };
  }
  const box = document.getElementById('prodSearText');
  if (!box || !visible(box)) return { known: false };
  for (let n = box.parentElement, i = 0; n && i < 6; n = n.parentElement, i += 1) {
    const el = [...n.querySelectorAll('button, a, span, div, label, [role=button]')]
      .find((e) => visible(e) && !inChrome(e) && !e.contains(box) && e.children.length <= 3
        && NAMEISH.test(String(e.innerText || '').split('\n')[0]) && String(e.innerText || '').trim().length < 90);
    if (el) {
      const name = String(el.innerText || '').split('\n')[0].replace(/[▾▼…]+/g, '').trim();
      return { known: true, name, match: same(name) };
    }
  }
  return { known: false };
}

// New Order page with a custom distributor dropdown: open it and click the
// option for supplierName. Runs in the page.
export async function roPickFromToggle(supplierName) {
  const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });
  const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
  const want = norm(supplierName);
  const words = want.split(' ');
  const score = (text) => {
    const t = norm(text);
    if (!t) return 0;
    if (t === want) return 3;
    if (t.length >= 6 && (t.startsWith(want) || want.startsWith(t))) return 2;
    const have = new Set(t.split(' '));
    const hit = words.filter((w) => have.has(w)).length;
    return hit >= Math.min(2, words.length) && hit / words.length >= 0.6 ? 1 : 0;
  };
  const NAMEISH = /PHARMA|MEDICAL|AGENC|DISTRIBUT|SUPPL|TRADER|ENTERPRIS|DRUG|HEALTH/i;
  const visible = (el) => el.getClientRects().length > 0;
  const inChrome = (el) => Boolean(el.closest('header, nav, .navbar, [class*="navbar" i], [class*="header" i], [class*="topbar" i]'));
  const fire = (el) => ['mousedown', 'mouseup', 'click'].forEach((type) => el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window })));
  const box = document.getElementById('prodSearText');
  if (!box || !visible(box)) return { ok: false, reason: 'not-new-order' };
  let toggle = null;
  for (let n = box.parentElement, i = 0; n && i < 6 && !toggle; n = n.parentElement, i += 1) {
    toggle = [...n.querySelectorAll('button, a, span, div, label, [role=button]')]
      .find((e) => visible(e) && !inChrome(e) && !e.contains(box) && e.children.length <= 3
        && NAMEISH.test(String(e.innerText || '').split('\n')[0]) && String(e.innerText || '').trim().length < 90) || null;
  }
  if (!toggle) return { ok: false, reason: 'no-toggle' };
  // Narrow a wrapper down to the element that shows the name (prefer an
  // actual button / dropdown toggle) -- the site listens there, not on the
  // column around it.
  const firstLine = (el) => String(el.innerText || '').split('\n').map((s) => s.trim()).find(Boolean) || '';
  const label = firstLine(toggle);
  const inner = [...toggle.querySelectorAll('*')].filter((e) => visible(e) && firstLine(e) === label);
  toggle = inner.find((e) => e.matches('button, [role=button], [data-toggle], [data-bs-toggle], .dropdown-toggle, select'))
    || inner[inner.length - 1] || toggle;
  const shownBefore = new Set([...document.querySelectorAll('*')].filter(visible));
  fire(toggle);
  await wait(500);
  let best = null;
  const seen = [];
  for (const el of document.querySelectorAll('li, a, button, div, span, option, [role=option], [role=menuitem]')) {
    if (!visible(el) || inChrome(el) || el === toggle || toggle.contains(el) || el.contains(toggle) || el.children.length > 3) continue;
    const first = String(el.innerText || '').split('\n').map((s) => s.trim()).find(Boolean) || '';
    if (!NAMEISH.test(first)) continue;
    if (!seen.includes(first)) seen.push(first);
    const s = score(first) + (shownBefore.has(el) ? 0 : 0.5); // prefer what the dropdown just showed
    if (s >= 1 && (!best || s > best.s || (s === best.s && best.el.contains(el)))) best = { el, s };
  }
  if (!best) { fire(toggle); return { ok: false, reason: 'option-not-found', seen: seen.slice(0, 8) }; }
  fire(best.el);
  await wait(800);
  return { ok: true, picked: String(best.el.innerText || '').split('\n')[0].trim() };
}

// Runs INSIDE the supplier's site (self-contained). Opens the cart if needed,
// presses its Place / Submit / Confirm order button, accepts the site's own
// "are you sure" prompt, and reads back an order number / success text. The
// user has already confirmed in the app before this is ever called.
export async function pagePlaceOrder(distributorName) {
  const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });
  const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
  const visible = (el) => el.getClientRects().length > 0 && !el.disabled;
  const label = (el) => `${el.innerText || el.value || ''} ${el.title || ''} ${el.getAttribute('aria-label') || ''}`.replace(/\s+/g, ' ').trim();
  const clickable = () => [...document.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button]')].filter(visible);
  const isPlace = (el) => /place\s*order|submit\s*order|confirm\s*order|order\s*now|send\s*order|save\s*order|check\s*out|checkout/i.test(label(el))
    && !/cancel|clear|delete|remove|view\s*order|my\s*order/i.test(label(el));
  // One button -> it. Several (a cart grouped by distributor) -> only the one
  // whose own section names this distributor; otherwise refuse ('ambiguous').
  const placeBtn = () => {
    const all = clickable().filter(isPlace);
    if (all.length <= 1) return all[0] || null;
    const want = norm(distributorName);
    if (!want) return 'ambiguous';
    const mine = all.filter((btn) => {
      for (let n = btn.parentElement, i = 0; n && i < 10; n = n.parentElement, i += 1) {
        if (all.filter((b) => n.contains(b)).length > 1) return false; // reached a section holding other buttons
        if (norm(n.innerText).includes(want)) return true;
      }
      return false;
    });
    return mine.length === 1 ? mine[0] : 'ambiguous';
  };
  let btn = placeBtn();
  if (!btn) {
    const cart = [...document.querySelectorAll('a, button, [role=button], div, span')]
      .filter((el) => visible(el) && el.children.length <= 3)
      .find((el) => /view\s*cart|my\s*cart|go\s*to\s*cart|^cart$/i.test(label(el)));
    if (cart) { cart.click(); await wait(1800); btn = placeBtn(); }
  }
  if (btn === 'ambiguous') return { ok: false, reason: 'ambiguous' };
  if (!btn) return { ok: false, reason: 'no-place-button' };
  // The site may ask with a native confirm(): the user already confirmed.
  const nativeConfirm = window.confirm;
  window.confirm = () => true;
  try {
    // Only a button that APPEARED after the click (the site's own "are you
    // sure?" popup) may be pressed next -- never another distributor's Place
    // Order button that was already on the page.
    const before = new Set(clickable());
    btn.click();
    await wait(2200);
    const yes = clickable().find((el) => !before.has(el) && !isPlace(el) && /^(yes|ok|confirm|proceed)\b/i.test(label(el)));
    if (yes) { yes.click(); await wait(2200); }
  } finally {
    window.confirm = nativeConfirm;
  }
  const text = String(document.body.innerText || '').replace(/\s+/g, ' ');
  const orderNo = (text.match(/order\s*(?:no|number|id|#)\.?\s*[:#-]?\s*([A-Z0-9][A-Z0-9/-]{2,})/i) || [])[1] || '';
  const success = /order\s+(has\s+been\s+)?(placed|submitted|saved|confirmed|successful)|successfully|thank\s*you/i.test(text);
  const hint = (text.match(/[^.!]*(order|success)[^.!]*[.!]/i) || [])[0] || '';
  return { ok: true, success, orderNo, hint: hint.trim().slice(0, 160) };
}

export function useEnquirySites({ store, lines }) {
  const webRef = useRef(null);
  const stopRef = useRef(false);
  const busyRef = useRef(false);
  const portalsRef = useRef(null);
  const lastRef = useRef({ code: '', host: '' });
  const linesRef = useRef(lines);
  linesRef.current = lines;

  const [portals, setPortals] = useState([]);
  const [current, setCurrent] = useState({ code: '', store });
  const [results, setResults] = useState({});
  const [carts, setCarts] = useState({});
  const [orders, setOrders] = useState({});
  const [running, setRunning] = useState(false);
  const [started, setStarted] = useState(false);
  const [status, setStatus] = useState('');

  // resultsRef mirrors results synchronously, so the auto order can read what
  // the website check just found inside the same async run.
  const resultsRef = useRef({});
  const setCell = useCallback((product, portal, value) => {
    const cur = resultsRef.current;
    resultsRef.current = {
      ...cur,
      [product]: {
        ...(cur[product] || {}),
        [portal.code]: { ...(cur[product]?.[portal.code] || {}), supplierName: portal.name, ...value },
      },
    };
    setResults(resultsRef.current);
  }, []);

  async function loadPortals() {
    if (portalsRef.current) return portalsRef.current;
    const saved = await legacySupplierPortals(store).catch(() => []);
    const list = saved.map((p) => ({ code: p.supplier_code, name: p.supplier_name, url: p.url, store: p.store_name || store, own: p.own_store }));
    portalsRef.current = list;
    setPortals(list);
    return list;
  }

  async function waitFor(pred, ms) {
    for (let t = 0; t < ms / 250; t += 1) {
      if (stopRef.current) return false;
      try { if (await pred()) return true; } catch { /* page busy */ }
      // eslint-disable-next-line no-await-in-loop
      await sleep(250);
    }
    return false;
  }

  const SEARCH_READY = '(() => { const b = document.getElementById("prodSearText"); return Boolean(b && b.getClientRects().length); })()';
  const LOGIN_SHOWN = '(() => [...document.querySelectorAll("input[type=password]")].some((e) => e.getClientRects().length > 0))()';

  // RetailOrders: make supplier p the ACTIVE distributor (several suppliers
  // can share one host), then land on its Product Search.
  async function selectDistributor(web, p) {
    const activeNow = () => web.exec(siteScript(roActiveDistributor, p.name)).catch(() => ({ known: false }));
    // Already on New Order: correct distributor -> done; another one -> use
    // its distributor dropdown.
    let active = await activeNow();
    if (active.known && active.match) return { ok: true };
    if (active.known) {
      await web.exec(siteScript(roPickFromToggle, p.name)).catch(() => null);
      await sleep(1200);
      active = await activeNow();
      if (active.known && active.match) return { ok: true };
    }
    let r = await web.exec(siteScript(roSelectDistributor, p.name)).catch(() => null);
    if (!r?.ok && r?.reason === 'not-distributors') {
      await web.exec('location.hash = "#/nav/distributors"').catch(() => null);
      for (let t = 0; t < 12 && !stopRef.current; t += 1) {
        // eslint-disable-next-line no-await-in-loop
        await sleep(500);
        // eslint-disable-next-line no-await-in-loop
        r = await web.exec(siteScript(roSelectDistributor, p.name)).catch(() => null);
        if (r?.ok) break;
      }
    }
    if (!r?.ok) return { ok: false, reason: r?.reason || 'distributor-not-found', seen: r?.seen || [] };
    // A card click may leave us on the distributor page: open its New Order.
    if (!(await waitFor(() => web.exec(SEARCH_READY), 4000))) {
      await web.exec(siteScript(roEnter, p.name)).catch(() => null);
      if (!(await waitFor(() => web.exec(SEARCH_READY), 8000))) return { ok: false, reason: 'no-product-search' };
    }
    // The New Order page's distributor picker must now show this supplier;
    // if it still shows another one, try its dropdown once, then give up
    // rather than search the wrong distributor's catalogue.
    await sleep(600);
    active = await activeNow();
    if (active.known && !active.match) {
      await web.exec(siteScript(roPickFromToggle, p.name)).catch(() => null);
      await sleep(1200);
      active = await activeNow();
    }
    if (active.known && !active.match) return { ok: false, reason: 'wrong-distributor', seen: [active.name] };
    return { ok: true };
  }

  // Open portal p in the web panel (its saved login signs in by itself) and,
  // on RetailOrders, switch to p's distributor.
  async function gotoSupplier(p) {
    setStatus(`Opening ${p.name}${p.own ? '' : ` (saved under ${p.store})`}…`);
    setCurrent({ code: p.code, store: p.store });
    const web = () => webRef.current;
    await waitFor(() => hostOf(web()?.url()) === hostOf(p.url), 4000);
    if (hostOf(web()?.url()) !== hostOf(p.url)) web()?.openUrl(p.url);
    const opened = await waitFor(() => web()?.ready() && !web().loading() && hostOf(web().url()) === hostOf(p.url), 25000);
    if (!opened) return { stop: stopRef.current ? 'Stopped.' : 'The site did not open.' };
    await sleep(2200); // saved login signs in
    lastRef.current = { code: '', host: hostOf(p.url) };
    if (await web().exec(LOGIN_SHOWN).catch(() => false)) {
      await sleep(2500); // auto sign-in may still be submitting
      if (await web().exec(LOGIN_SHOWN).catch(() => false)) return { stop: BLOCK_TEXT.login };
    }
    if (siteKind(web().url()) === 'retailorders') {
      setStatus(`${p.name}: selecting the distributor on the site…`);
      const sel = await selectDistributor(web(), p);
      if (!sel.ok) {
        const why = { 'distributor-not-found': `“${p.name}” is not in the site’s distributor list`, 'wrong-distributor': 'the site kept another distributor selected', 'no-product-search': 'its New Order page did not open' }[sel.reason] || sel.reason;
        return { stop: `Could not open ${p.name}: ${why}${sel.seen?.length ? ` (site lists: ${sel.seen.join(', ')})` : ''}` };
      }
    }
    lastRef.current = { code: p.code, host: hostOf(p.url) };
    return { ok: true };
  }

  async function ensureSupplier(p) {
    const web = webRef.current;
    if (web?.ready() && lastRef.current.code === p.code && hostOf(web.url()) === hostOf(p.url)) return { ok: true };
    return gotoSupplier(p);
  }

  async function searchOn(p, name) {
    const web = webRef.current;
    if (!web?.ready()) return { blocked: 'The site is not open.' };
    const site = ADAPTERS[siteKind(web.url())];
    let best = null;
    const queries = [...new Set([siteQuery(name), siteTokens(name)[0]].filter(Boolean))];
    for (const query of queries) {
      if (stopRef.current) break;
      // eslint-disable-next-line no-await-in-loop
      const before = await web.exec(siteScript(site.results)).catch(() => null);
      // eslint-disable-next-line no-await-in-loop
      let sent = await web.exec(siteScript(site.search, query, false)).catch(() => null);
      if (sent?.reason === 'pick-distributor') {
        setStatus(`${p.name}: opening its New Order page…`);
        // eslint-disable-next-line no-await-in-loop
        if ((await selectDistributor(web, p)).ok) sent = await web.exec(siteScript(site.search, query, false)).catch(() => null);
      }
      if (!sent?.ok) return { blocked: BLOCK_TEXT[sent?.reason] || 'Could not search this site' };
      let lastSig = '';
      let still = 0;
      for (let t = 0; t < 60; t += 1) {
        // eslint-disable-next-line no-await-in-loop
        await sleep(150);
        if (web.loading()) continue;
        // eslint-disable-next-line no-await-in-loop
        const res = await web.exec(siteScript(site.results)).catch(() => null);
        if (!res) continue;
        const fresh = res.sig !== before?.sig;
        best = fresh ? siteBestMatch(name, res.rows) : null;
        if (best) break;
        still = res.sig === lastSig ? still + 1 : 0;
        lastSig = res.sig;
        if (fresh && still >= 4) break;
      }
      if (best) break;
    }
    return { site, best };
  }

  async function checkLine(p, line) {
    const name = line.product_name;
    const qty = Math.max(num(line.loose_qty), 1);
    setCell(name, p, { state: 'searching' });
    setStatus(`${p.name}: ${name}…`);
    const found = await searchOn(p, name);
    if (found.blocked) { setCell(name, p, { state: 'blocked', label: found.blocked, available: false }); return found.blocked; }
    const { best } = found;
    const decision = siteDecide(qty, best);
    const state = decision.state === 'cart' ? 'available' : decision.state;
    setCell(name, p, {
      state, label: CELL_LABEL[state], note: decision.note,
      available: state !== 'none', match: best?.row.name || '', stock: best?.row.stock || '',
      stockNum: best ? siteStock(best.row.stock) : null, offer: siteOffer(best?.row.info),
    });
    return null;
  }

  const guard = async (fn) => {
    if (busyRef.current) return null;
    busyRef.current = true;
    stopRef.current = false;
    setRunning(true);
    try { return await fn(); } finally { busyRef.current = false; setRunning(false); }
  };

  // Check every enquiry product on every saved supplier site (read-only).
  // only: product names to check (default every line).
  const run = (only) => guard(() => checkAll(Array.isArray(only) ? only : null));

  async function checkAll(only) {
    setStarted(true);
    const list = only ? linesRef.current.filter((l) => only.includes(l.product_name)) : linesRef.current;
    if (!list.length) { setStatus('Add a product first.'); return false; }
    setStatus('Loading supplier portals…');
    const ps = await loadPortals();
    if (!ps.length) { setStatus('No supplier web portal is saved yet — add one from Procurement › supplier › Website.'); return false; }
    for (const p of ps) {
      if (stopRef.current) break;
      // eslint-disable-next-line no-await-in-loop
      const go = await gotoSupplier(p);
      if (go.stop) {
        list.forEach((l) => setCell(l.product_name, p, { state: 'blocked', label: go.stop, available: false }));
        continue;
      }
      for (const line of list) {
        if (stopRef.current) break;
        // eslint-disable-next-line no-await-in-loop
        const blocked = await checkLine(p, line);
        if (blocked) {
          // A login/navigation problem applies to every product on this site.
          list.filter((l) => l !== line).forEach((l) => setCell(l.product_name, p, { state: 'blocked', label: blocked, available: false }));
          break;
        }
      }
    }
    setStatus(stopRef.current ? 'Stopped.' : 'Website check finished — see the report.');
    return !stopRef.current;
  }

  // Auto order (owner 2026-12-20): check the given products on every saved
  // site, then put each in the cart of the site with the most stock. Returns
  // the sites that now have items in their cart -- the order itself is placed
  // only after the user confirms each site (PlaceOrderDialog).
  const autoOrder = (names, list) => guard(async () => {
    if (Array.isArray(list)) linesRef.current = list;
    if (!(await checkAll(names))) return [];
    const ps = portalsRef.current || [];
    const filled = new Set();
    for (const line of linesRef.current.filter((l) => names.includes(l.product_name))) {
      if (stopRef.current) break;
      const code = bestSupplierFor(resultsRef.current[line.product_name]);
      const p = ps.find((x) => x.code === code);
      if (!p) continue;
      // eslint-disable-next-line no-await-in-loop
      if (await addOne(p, line)) filled.add(p.code);
    }
    const out = ps.filter((p) => filled.has(p.code));
    setStatus(out.length ? `In the cart at ${out.map((p) => p.name).join(', ')} — confirm each order.` : 'No supplier site has these products in stock.');
    return out;
  });

  // Put one product in supplier p's cart (search, pick, qty, Add to cart).
  async function addOne(p, line) {
    const name = line.product_name;
    const qty = Math.max(num(line.loose_qty), 1);
    const go = await ensureSupplier(p);
    if (go.stop) { setStatus(go.stop); return; }
    const prev = resultsRef.current[name]?.[p.code] || {};
    setCell(name, p, { state: 'adding' });
    setStatus(`${p.name}: adding ${qty} × ${name} to the cart…`);
    const found = await searchOn(p, name);
    if (found.blocked || !found.best) {
      setCell(name, p, { ...prev, state: found.blocked ? 'blocked' : 'none', label: found.blocked || CELL_LABEL.none });
      return;
    }
    const { site, best } = found;
    const web = webRef.current;
    await web.exec(siteScript(pageHighlight, best.row.n)).catch(() => null);
    const cartBefore = site.cart ? await web.exec(siteScript(site.cart)).catch(() => null) : null;
    if (siteInCart(cartBefore, best.row.name)) {
      setCell(name, p, { ...prev, state: 'cart', label: CELL_LABEL.cart, note: 'Already in the site’s cart' });
    } else {
      if (site.pick) await web.exec(siteScript(site.pick, best.row.n)).catch(() => null);
      const added = await web.exec(siteScript(site.add, best.row.n, qty, false)).catch(() => null);
      const cartAfter = site.cart ? await web.exec(siteScript(site.cart)).catch(() => null) : null;
      const inCart = added?.ok && (site.cart ? siteInCart(cartAfter, best.row.name) : added.cleared !== false);
      if (!inCart) {
        setCell(name, p, { ...prev, state: 'check', label: 'Add pressed — check the site cart', note: added?.reason || '' });
        setStatus(`${p.name}: could not confirm ${name} in the cart — check the site.`);
        return;
      }
      setCell(name, p, { ...prev, state: 'cart', label: CELL_LABEL.cart, note: added.note || '', match: best.row.name, stock: best.row.stock });
    }
    setCarts((cur) => {
      const items = (cur[p.code] || []).filter((i) => i.product_name !== name);
      return { ...cur, [p.code]: [...items, { product_name: name, match: best.row.name, qty }] };
    });
    setStatus(`${p.name}: ${name} is in the cart.`);
    return true;
  }

  const addToCart = (p, line) => guard(() => addOne(p, line));
  const addAllToCart = (p) => guard(async () => {
    for (const line of linesRef.current) {
      if (stopRef.current) break;
      const cell = resultsRef.current[line.product_name]?.[p.code];
      if (!cell || !['available', 'partial', 'check'].includes(cell.state)) continue;
      // eslint-disable-next-line no-await-in-loop
      await addOne(p, line);
    }
  });

  const openCart = (p) => guard(async () => {
    const go = await ensureSupplier(p);
    if (go.stop) return;
    const r = await webRef.current?.exec(siteScript(pageOpenCart)).catch(() => null);
    setStatus(r?.ok ? `${p.name}: cart opened — check it on the right.` : `${p.name}: no cart link found — open the cart on the site.`);
  });

  const placeOrder = (p) => guard(async () => {
    const go = await ensureSupplier(p);
    if (go.stop) { setOrders((cur) => ({ ...cur, [p.code]: { state: 'failed', text: go.stop } })); return; }
    setStatus(`${p.name}: placing the order…`);
    const r = await webRef.current?.exec(siteScript(pagePlaceOrder, p.name)).catch((e) => ({ ok: false, reason: e?.message }));
    const FAIL = {
      'no-place-button': 'No Place Order button found — open the cart and place it on the site.',
      ambiguous: 'The cart has more than one Place Order button and none is clearly this distributor’s — place it on the site yourself.',
    };
    let order;
    if (!r?.ok) order = { state: 'failed', text: FAIL[r?.reason] || `Could not place the order${r?.reason ? ` (${r.reason})` : ''}.` };
    else if (r.success || r.orderNo) order = { state: 'placed', text: `Order placed${r.orderNo ? ` · No. ${r.orderNo}` : ''}`, orderNo: r.orderNo };
    else order = { state: 'unsure', text: `Place Order pressed — confirm on the site${r.hint ? ` (“${r.hint}”)` : ''}.` };
    const full = { ...order, at: new Date().toISOString(), items: carts[p.code] || [] };
    setOrders((cur) => ({ ...cur, [p.code]: full }));
    if (order.state === 'placed') setCarts((cur) => ({ ...cur, [p.code]: [] }));
    setStatus(`${p.name}: ${order.text}`);
    return full;
  });

  // The saved portal for a supplier picked elsewhere (supplier-stock row or
  // assign): by code first, else by name (codes differ between SupplierStock
  // and OrderSuppliers).
  const findPortal = async (supplier) => {
    const list = await loadPortals();
    const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
    const code = String(supplier?.supplier_code || '').trim();
    const name = norm(supplier?.supplier_name);
    return list.find((p) => code && p.code === code)
      || list.find((p) => name && norm(p.name) === name)
      || list.find((p) => name && (norm(p.name).startsWith(name) || name.startsWith(norm(p.name))))
      || null;
  };

  return {
    webRef, current, portals, results, carts, orders, running, started, status,
    suppliers: portals.map((p) => ({ supplier_code: p.code, supplier_name: p.name })),
    run, autoOrder, addToCart, addAllToCart, openCart, placeOrder, findPortal, loadPortals,
    stop: () => { stopRef.current = true; },
  };
}

// ---- report: products × supplier sites ------------------------------------------

const ACTIONABLE = new Set(['available', 'partial', 'check']);

function bestSupplierFor(row) {
  let best = null;
  Object.entries(row || {}).forEach(([code, c]) => {
    if (!['available', 'partial', 'cart'].includes(c.state)) return;
    const stock = c.stockNum === Infinity ? 1e9 : num(c.stockNum);
    if (!best || stock > best.stock) best = { code, stock };
  });
  return best?.code || null;
}

// canOrder: purchase manager / admin -- only they put products in a site's
// cart or place orders; everyone else sees the availability report.
export function SiteReport({ sites, lines, onPlace, canOrder }) {
  const { portals, results, carts, orders, running } = sites;
  if (!portals.length) return null;
  return (
    <section className="ce-card ce-sites">
      <header className="ce-card__head">
        <h3>Supplier websites report</h3>
        <span className="ce-muted ce-sites__status">{sites.status}</span>
        {running
          ? <button type="button" className="ce-btn" onClick={sites.stop}>Stop</button>
          : <button type="button" className="ce-btn" onClick={sites.run} disabled={!lines.length}>Check again</button>}
      </header>
      <div className="ce-lines-wrap">
        <table className="ce-table ce-sites__table">
          <thead>
            <tr>
              <th>Product</th>
              <th className="r">Qty</th>
              {portals.map((p) => {
                const inCart = carts[p.code]?.length || 0;
                const order = orders[p.code];
                const canAdd = lines.some((l) => ACTIONABLE.has(results[l.product_name]?.[p.code]?.state));
                return (
                  <th key={p.code} className={sites.current.code === p.code && running ? 'is-live' : ''}>
                    <div className="ce-sites__sup" title={p.url}>{p.name}</div>
                    {!p.own && <div className="ce-muted">saved under {p.store}</div>}
                    {canOrder && (
                      <div className="ce-sites__acts">
                        <button type="button" className="ce-btn" disabled={running || !canAdd} onClick={() => sites.addAllToCart(p)}>Add available</button>
                        <button type="button" className="ce-btn" disabled={running} onClick={() => sites.openCart(p)}>Cart{inCart ? ` (${inCart})` : ''}</button>
                        <button type="button" className="ce-btn ce-btn--primary" disabled={running || !inCart} onClick={() => onPlace(p)}>Place order…</button>
                      </div>
                    )}
                    {order && <div className={`ce-order ce-order--${order.state}`}>{order.text}</div>}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {lines.map((l) => {
              const row = results[l.product_name] || {};
              const best = bestSupplierFor(row);
              return (
                <tr key={l.product_name}>
                  <td className="ce-line-name">{l.product_name}</td>
                  <td className="r ce-num">{num(l.loose_qty) || '—'}</td>
                  {portals.map((p) => {
                    const c = row[p.code];
                    if (!c) return <td key={p.code} className="ce-faint">—</td>;
                    return (
                      <td key={p.code} className={best === p.code ? 'is-best' : ''}>
                        <span className={`ce-site ce-site--${c.state}`}>
                          {best === p.code && <span aria-label="Best">★ </span>}
                          {c.label || CELL_LABEL[c.state]}{c.stock && c.state !== 'searching' ? ` · ${c.stock}` : ''}
                        </span>
                        {c.offer && <span className="ce-tag">Offer {c.offer}</span>}
                        {c.match && <div className="ce-muted ce-sites__match" title={c.match}>{c.match}</div>}
                        {canOrder && ACTIONABLE.has(c.state) && (
                          <button type="button" className="ce-link" disabled={running} onClick={() => sites.addToCart(p, l)}>+ Add to cart</button>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// Explicit confirmation before a real order is submitted on a supplier's site.
export function PlaceOrderDialog({ portal, items, busy, onOpenCart, onConfirm, onCancel }) {
  const [checked, setChecked] = useState(false);
  return (
    <div className="ce-modal" role="dialog" aria-modal="true" aria-label="Place order on supplier website">
      <div className="ce-modal__box">
        <h3>Place order on {portal.name}?</h3>
        <p>This submits a <strong>real order</strong> on the supplier’s website for what is in its cart. Check the cart on the right before you confirm.</p>
        <table className="ce-table">
          <thead><tr><th>Product (ours)</th><th>On the site</th><th className="r">Qty</th></tr></thead>
          <tbody>
            {items.map((i) => <tr key={i.product_name}><td>{i.product_name}</td><td>{i.match}</td><td className="r">{i.qty}</td></tr>)}
          </tbody>
        </table>
        <label className="ce-confirm">
          <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} /> I checked the site’s cart — place this order.
        </label>
        <div className="ce-modal__actions">
          <button type="button" className="ce-btn" onClick={onOpenCart} disabled={busy}>Open site cart</button>
          <button type="button" className="ce-btn" onClick={onCancel}>Cancel</button>
          <button type="button" className="ce-btn ce-btn--primary" disabled={!checked || busy} onClick={onConfirm}>Place order on site</button>
        </div>
      </div>
    </div>
  );
}
