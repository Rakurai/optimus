/* Slice × module view · roadmap-assets v1 (optional module).
   Reads .features > ol > li[id] and each route slice's .touches list; writes nothing back.
   Requires roadmap.css and slices.css. The page is complete without this script. */
(() => {
  const sec = document.querySelector('.roadmap .features');
  const route = document.querySelector('.roadmap .route > ol');
  if (!sec || !route) return;

  const feats = [...sec.querySelectorAll(':scope > ol > li[id]')].map(li => ({ id: li.id, name: li.textContent.trim(), out: li.hasAttribute('data-excluded') }));
  const inF = feats.filter(f => !f.out), outF = feats.filter(f => f.out);
  const cols = [];
  let tentative = false, group = 0;
  const read = (li, grp) => {
    const touches = {};
    li.querySelectorAll(':scope > .touches > li').forEach(x => {
      const a = x.querySelector('a[href^="#f-"]'); if (!a) return;
      const c = x.cloneNode(true); c.querySelector('a[href^="#f-"]').remove();
      const id = a.getAttribute('href').slice(1);
      touches[id] = c.textContent.replace(/^\s*[—–:-]\s*/, '').trim();
    });
    const txt = s => li.querySelector(':scope > ' + s)?.textContent.trim() || '';
    cols.push({
      type: 'slice', id: li.id, title: txt('h3'), state: li.dataset.state || 'proposed', next: li.hasAttribute('data-next'),
      spike: li.dataset.kind === 'spike', tentative: tentative || li.hasAttribute('data-tentative'), group: grp, enables: txt('.enables') || txt('p'), why: txt('.why'), findings: txt('.findings'), touches,
      awaits: [...li.querySelectorAll(':scope > aside .awaits a[href^="#"]')].map(a => ({ href: a.getAttribute('href'), text: a.textContent.trim() }))
    });
  };
  const landed = route.parentElement.querySelectorAll(':scope > details.landed > ol > li');
  [...landed, ...route.children].forEach(li => {
    if (li.classList.contains('slice')) read(li, 0);
    else if (li.classList.contains('horizon')) { cols.push({ type: 'horizon' }); tentative = true; }
    else if (li.classList.contains('parallel')) { group++; li.querySelectorAll(':scope > ol > li.slice').forEach(s => read(s, group)); }
  });

  const projectScale = sec.closest('.roadmap').dataset.scale === 'project';
  const unit = projectScale ? 'feature' : 'slice';
  const kicker = c => c.spike ? (c.state === 'delivered' ? 'Spike · done' : c.state === 'active' ? 'Spike · in progress' : c.state === 'authorized' ? 'Spike · issue published' : 'Spike')
    : c.next ? (c.state === 'authorized' ? 'Next · authorized' : 'Proposed next')
    : c.tentative ? 'Tentative' : ({ delivered: projectScale ? 'Merged' : 'Accepted', active: 'In progress', authorized: 'Authorized' }[c.state] || 'Proposed');
  const colClass = c => ['mx-col-' + (c.tentative ? 'tentative' : c.state), c.next && 'mx-col-next', c.spike && 'mx-col-spike', c.tentative && 'mx-col-proposed'].filter(Boolean);

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const wrap = el('div', 'mx');
  const bar = el('div', 'mx-bar');
  bar.append(el('p', 'mx-hint', `Each column is one ${unit}, in route order; blocks mark the modules it changes. Drag sideways or use the arrows. Select a ${unit} to read its changes.`));
  const prev = el('button', 'mx-nav', '← Earlier'), next = el('button', 'mx-nav', 'Later →');
  prev.type = next.type = 'button';
  bar.append(prev, next);
  const scroll = el('div', 'mx-scroll'); scroll.tabIndex = 0; scroll.setAttribute('aria-label', projectScale ? 'Features across modules' : 'Slices across modules');
  const grid = el('div', 'mx-grid');
  scroll.append(grid); wrap.append(bar, scroll);
  sec.append(wrap); sec.classList.add('has-matrix');

  let open = null;
  // render() rebuilds the grid, so return focus to the same column's header button afterwards;
  // otherwise keyboard users land on <body> and Escape stops working.
  const toggle = id => {
    open = open === id ? null : id;
    render();
    grid.querySelector(`.mx-hc[data-col="${id}"] .mx-hb`)?.focus({ preventScroll: true });
    if (open) requestAnimationFrame(() => reveal(open));
  };

  function render() {
    grid.textContent = '';
    const widths = ['minmax(140px,180px)'].concat(cols.map(c => c.type === 'horizon' ? '30px' : c.id === open ? '320px' : c.spike ? '44px' : '128px'));
    grid.style.gridTemplateColumns = widths.join(' ');
    const rows = { group: 1, head: 2 };
    let r = 3; inF.forEach(f => rows[f.id] = r++);
    if (outF.length) { rows.outSec = r++; outF.forEach(f => rows[f.id] = r++); }
    rows.foot = r;
    const put = (e, col, row, span) => { e.style.gridColumn = span ? `${col} / span ${span}` : col; e.style.gridRow = row; grid.append(e); return e; };

    put(el('div', 'mx-rh top'), 1, rows.group);
    put(el('div', 'mx-rh top'), 1, rows.head);
    inF.forEach(f => put(el('div', 'mx-rh', f.name), 1, rows[f.id]));
    if (outF.length) { put(el('div', 'mx-rh sec', projectScale ? 'Outside this project' : 'Outside this feature'), 1, rows.outSec); outF.forEach(f => put(el('div', 'mx-rh out', f.name), 1, rows[f.id])); }
    put(el('div', 'mx-rh foot', open ? 'Result' : ''), 1, rows.foot);

    const groups = {};
    cols.forEach((c, i) => {
      const gc = i + 2;
      if (c.type === 'horizon') {
        const h = put(el('div', 'mx-hz head'), gc, `${rows.head} / ${rows.foot + 1}`);
        h.append(el('span', '', 'Planning horizon'));
        h.title = 'Beyond this line the route is tentative';
        return;
      }
      if (c.group) (groups[c.group] ||= []).push(gc);
      const sel = c.id === open, cc = colClass(c).concat(sel ? ['mx-sel'] : []);
      const hc = put(el('div', ['mx-hc', ...cc].join(' ')), gc, rows.head);
      const hb = el('button', 'mx-hb'); hb.type = 'button'; hb.setAttribute('aria-expanded', sel);
      hb.append(el('span', 'mx-k', kicker(c)), el('span', 'mx-ti', c.spike && !sel ? 'Spike' : c.title));
      if (c.spike && !sel) hb.setAttribute('aria-label', 'Spike: ' + c.title);
      hb.addEventListener('click', () => toggle(c.id));
      hc.dataset.col = c.id; hc.append(hb);
      c.awaits.forEach(a => { const p = el('div', 'mx-aw'); const l = el('a', '', sel ? a.text : 'Waits on decision'); l.href = a.href; p.append(l); hc.append(p); });
      if (sel) {
        if (c.why) hc.append(el('p', 'mx-why', c.why));
        const j = el('a', 'mx-jump', 'Full entry in the route ↓'); j.href = '#' + c.id; hc.append(j);
      }
      const rowsOf = fs => fs.forEach((f, k) => {
        const cell = put(el('div', ['mx-c', ...cc, f.out ? 'out' : ''].join(' ')), gc, rows[f.id]);
        const t = c.touches[f.id];
        if (t == null || f.out) return;
        const b = el('div', 'mx-b');
        if (fs[k - 1] && c.touches[fs[k - 1].id] != null) b.classList.add('jt');
        if (fs[k + 1] && c.touches[fs[k + 1].id] != null) b.classList.add('jb');
        if (sel) b.textContent = t;
        b.title = `${f.name}: ${t}`;
        b.addEventListener('click', () => toggle(c.id));
        cell.append(b);
      });
      rowsOf(inF);
      if (outF.length) { put(el('div', ['mx-c', 'sec', ...cc].join(' ')), gc, rows.outSec); rowsOf(outF); }
      const fc = put(el('div', ['mx-fc', ...cc].join(' ')), gc, rows.foot);
      if (sel && (c.enables || c.findings)) {
        fc.append(el('span', 'mx-fl', c.findings ? 'Findings' : c.state === 'delivered' ? 'Now possible' : 'Then possible'), document.createTextNode(c.findings || c.enables));
      }
    });
    Object.values(groups).forEach(g => { if (g.length > 1) put(el('div', 'mx-g', 'Independent · either order'), g[0], rows.group, g.length); });
    edges();
  }

  const labelW = () => grid.firstElementChild.getBoundingClientRect().width + 6;
  const colLeft = h => h.getBoundingClientRect().left - grid.getBoundingClientRect().left;
  function reveal(id, instant) {
    const h = grid.querySelector(`.mx-hc[data-col="${id}"]`); if (!h) return;
    const left = colLeft(h) - labelW(), right = colLeft(h) + h.offsetWidth - scroll.clientWidth + 48;
    const to = scroll.scrollLeft > left ? left : scroll.scrollLeft < right ? Math.min(left, right) : scroll.scrollLeft;
    scroll.scrollTo({ left: to, behavior: instant ? 'auto' : 'smooth' });
  }
  function edges() {
    const max = scroll.scrollWidth - scroll.clientWidth;
    prev.disabled = scroll.scrollLeft <= 2; next.disabled = scroll.scrollLeft >= max - 2;
    scroll.classList.toggle('at-end', scroll.scrollLeft >= max - 2);
  }
  scroll.addEventListener('scroll', edges, { passive: true });
  addEventListener('resize', edges);
  const step = d => scroll.scrollBy({ left: d * Math.max(160, scroll.clientWidth * 0.6), behavior: 'smooth' });
  prev.addEventListener('click', () => step(-1));
  next.addEventListener('click', () => step(1));
  wrap.addEventListener('keydown', e => { if (e.key === 'Escape' && open) toggle(open); });

  let drag = null, suppress = false;
  scroll.addEventListener('pointerdown', e => { if (e.pointerType === 'mouse' && e.button === 0) drag = { x: e.clientX, l: scroll.scrollLeft, id: e.pointerId, moved: false }; });
  scroll.addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = e.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) > 4) { drag.moved = true; scroll.setPointerCapture(drag.id); scroll.classList.add('dragging'); }
    if (drag.moved) scroll.scrollLeft = drag.l - dx;
  });
  const end = () => { if (drag?.moved) { suppress = true; setTimeout(() => (suppress = false)); } drag = null; scroll.classList.remove('dragging'); };
  scroll.addEventListener('pointerup', end); scroll.addEventListener('pointercancel', end);
  scroll.addEventListener('click', e => { if (suppress) { e.preventDefault(); e.stopPropagation(); } }, true);

  render();
  const focus = cols.findIndex(c => c.next) >= 0 ? cols.findIndex(c => c.next) : cols.findLastIndex(c => c.state === 'delivered' || c.state === 'active');
  const lead = cols.slice(0, Math.max(focus, 0)).reverse().find(c => c.type === 'slice' && !c.spike);
  if (lead) requestAnimationFrame(() => { const h = grid.querySelector(`.mx-hc[data-col="${lead.id}"]`); if (h) scroll.scrollLeft = colLeft(h) - labelW(); edges(); });
})();
