/* PoC roadmap enhancement · roadmap-assets v1 — optional.
   The page is complete without this file. It adds "Unblocks" back-references,
   relation tracing on hover/focus, structure checks reported as console warnings
   (broken links, duplicate ids, invalid states, id prefixes, extra data-next/horizon,
   spikes cited as completion), and opens <details> before printing.
   It never changes the HTML file. Open the page after editing and read the console. */
(() => {
  const rm = document.querySelector('.roadmap');
  if (!rm) return;
  const items = [...rm.querySelectorAll('.slice[id], .decision[id]')];
  const byId = new Map(items.map(el => [el.id, el]));
  const rel = new Map(), unblocks = new Map();
  const add = (m, k, v) => (m.get(k) || m.set(k, []).get(k)).push(v);
  const title = el => el.querySelector(':scope > h3')?.textContent.trim() || el.id;

  rm.querySelectorAll('a[href^="#"]').forEach(a => {
    const id = a.getAttribute('href').slice(1);
    if (!document.getElementById(id)) { console.warn(`roadmap: link to missing #${id}`, a); a.classList.add('broken'); }
  });
  items.forEach(el => {
    el.querySelectorAll(':scope > aside a[href^="#"]').forEach(a => {
      const t = a.getAttribute('href').slice(1);
      if (!byId.has(t)) return;
      add(rel, el.id, t); add(rel, t, el.id);
      if (a.closest('.requires')) add(unblocks, t, el);
    });
  });
  unblocks.forEach((deps, id) => {
    const host = byId.get(id);
    let aside = host.querySelector(':scope > aside');
    if (!aside) { aside = document.createElement('aside'); host.append(aside); }
    const p = document.createElement('p');
    p.className = 'unblocks';
    deps.forEach((d, i) => {
      if (i) p.append(', ');
      const a = document.createElement('a'); a.href = '#' + d.id; a.textContent = title(d); p.append(a);
    });
    aside.append(p);
  });
  const trace = (id, on) => {
    const r = new Set(rel.get(id) || []);
    items.forEach(el => el.classList.toggle('related', on && r.has(el.id)));
  };
  items.forEach(el => {
    el.addEventListener('mouseenter', () => trace(el.id, true));
    el.addEventListener('mouseleave', () => trace(el.id, false));
    el.addEventListener('focusin', () => trace(el.id, true));
    el.addEventListener('focusout', () => trace(el.id, false));
  });
  // Structure checks: console warnings only, so a half-edited page still renders.
  const warn = (msg, el) => console.warn('roadmap: ' + msg, el || '');
  const seen = new Set();
  document.querySelectorAll('[id]').forEach(el => {
    if (seen.has(el.id)) warn(`duplicate id "${el.id}"`, el);
    seen.add(el.id);
  });
  const STATES = ['proposed', 'authorized', 'active', 'delivered'];
  const prefixOf = el => el.matches('.slice[data-kind="spike"]') ? 'k-' : el.matches('.slice') ? 's-'
    : el.matches('.decision') ? 'd-' : el.closest('.conditions') ? 'c-' : el.closest('.features') ? 'f-' : null;
  rm.querySelectorAll('.slice, .decision, .conditions > li, .features > ol > li').forEach(el => {
    const p = prefixOf(el);
    if (p && !el.id) warn(`${p}… item has no id`, el);
    else if (p && !el.id.startsWith(p)) warn(`id "${el.id}" should start with "${p}"`, el);
  });
  rm.querySelectorAll('.slice').forEach(el => {
    const s = el.dataset.state;
    if (!s) warn(`slice "${el.id}" has no data-state`, el);
    else if (!STATES.includes(s)) warn(`slice "${el.id}" has invalid data-state "${s}" (use ${STATES.join(', ')})`, el);
    if (el.dataset.kind && el.dataset.kind !== 'spike') warn(`slice "${el.id}" has unknown data-kind "${el.dataset.kind}"`, el);
  });
  // A concluded spike means findings exist, not product behavior; it cannot satisfy a completion condition.
  rm.querySelectorAll('.conditions .via a[href^="#"]').forEach(a => {
    const t = byId.get(a.getAttribute('href').slice(1));
    if (t && t.dataset.kind === 'spike') warn('a completion condition points at a spike; link the slice that delivers the behavior', a);
  });
  if (rm.querySelectorAll('.horizon').length > 1) warn('more than one .horizon');
  if (rm.querySelectorAll('.slice[data-next]').length > 1) warn('more than one slice has data-next');
  const featureIds = new Set([...rm.querySelectorAll('.features > ol > li[id]')].map(li => li.id));
  rm.querySelectorAll('.touches a[href^="#f-"]').forEach(a => {
    const id = a.getAttribute('href').slice(1);
    if (!featureIds.has(id)) warn(`touches points at unknown module #${id}`, a);
  });
  addEventListener('beforeprint', () => rm.querySelectorAll('details').forEach(d => (d.open = true)));
})();
