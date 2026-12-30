// Small SVG charts with no outside library, so the portal works without internet access.
import {STATUS, el} from './common.js';

const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';
export const COLORS = {expired: '#dc3c3d', soon: '#f18a59', next: '#fbb315', later: '#0aac23', nodate: '#b4b9bd'};
const INK = '#191919', INK2 = '#666666', GRID = '#e7e7e7', AXIS = '#c2c2c2', BLUE = '#257de0';

function svg(tag, attrs = {}, ...kids) {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  n.append(...kids);
  return n;
}
const text = (x, y, s, a = {}) => svg('text', {x, y, 'font-size': 12, fill: INK2, ...a}, String(s));
const pen = document.createElement('canvas').getContext('2d');
function fit(s, max) {
  pen.font = `12px ${FONT}`;
  if (pen.measureText(s).width <= max) return s;
  while (s && pen.measureText(s + '…').width > max) s = s.slice(0, -1);
  return s + '…';
}
const width = s => { pen.font = `12px ${FONT}`; return pen.measureText(s).width; };

function ticks(max) {
  const raw = Math.max(max, 1) / 4, p = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, [1, 2, 5, 10].map(m => m * p).find(s => s >= raw));
  const out = [];
  for (let v = 0; ; v += step) { out.push(v); if (v >= max) return out; }
}

const tip = el('div', {id: 'tip', hidden: true});
document.body.append(tip);
function hover(g, words, pick) {
  g.setAttribute('data-tip', '');
  g.setAttribute('tabindex', '0');
  g.setAttribute('role', 'button');
  g.setAttribute('aria-label', words.replace(/\n/g, ', '));
  const place = (x, y) => {
    tip.textContent = words;
    tip.hidden = false;
    tip.style.left = Math.min(x + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = Math.max(8, y - tip.offsetHeight - 12) + 'px';
  };
  g.addEventListener('pointermove', e => place(e.clientX, e.clientY));
  g.addEventListener('focus', () => { const r = g.getBoundingClientRect(); place(r.left, r.top); });
  for (const e of ['pointerleave', 'blur']) g.addEventListener(e, () => { tip.hidden = true; });
  if (pick) {
    const go = () => { tip.hidden = true; pick(); };
    g.addEventListener('click', go);
    g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
  }
  return g;
}
const frame = (w, h, label) => svg('svg', {width: w, height: h, viewBox: `0 0 ${w} ${h}`, 'font-family': FONT, role: 'group', 'aria-label': label});

/** groups: [{name, counts: {expired: n, …}, total}] */
export function groupChart(box, groups, title, pick) {
  const W = Math.max(320, box.clientWidth || 600), row = 32, top = 34;
  const left = Math.min(W * .36, Math.max(...groups.map(g => width(g.name)), 40) + 14), right = 44;
  const scale = ticks(Math.max(...groups.map(g => g.total))), max = scale.at(-1);
  const X = v => left + v / max * (W - left - right), H = top + groups.length * row + 24;
  const s = frame(W, H, title);
  let lx = 0;
  for (const [k, [name]] of Object.entries(STATUS)) {
    if (!groups.some(g => g.counts[k])) continue;
    const need = width(name) + 30;
    if (lx + need > W) break;
    s.append(svg('rect', {x: lx, y: 5, width: 11, height: 11, rx: 3, fill: COLORS[k]}), text(lx + 16, 15, name));
    lx += need;
  }
  for (const t of scale) s.append(svg('line', {x1: X(t), x2: X(t), y1: top - 4, y2: H - 22, stroke: t ? GRID : AXIS}),
    text(X(t), H - 6, t.toLocaleString(), {'text-anchor': 'middle'}));
  groups.forEach((g, i) => {
    const y = top + i * row + 4, keys = Object.keys(STATUS).filter(k => g.counts[k]);
    s.append(text(left - 8, y + 15, fit(g.name, left - 14), {'text-anchor': 'end', fill: INK}));
    let at = 0;
    keys.forEach((k, n) => {
      const a = X(at), last = n === keys.length - 1;
      at += g.counts[k];
      const w = Math.max(1, X(at) - a - (last ? 0 : 2)), r = last ? Math.min(4, w) : 0;
      const bar = svg('path', {class: 'mark', fill: COLORS[k],
        d: `M${a} ${y}h${w - r}q${r} 0 ${r} ${r}v${20 - 2 * r}q0 ${r} ${-r} ${r}h${r - w}z`});
      s.append(hover(svg('g', {}, bar), `${g.name}\n${STATUS[k][0]}: ${g.counts[k]} of ${g.total}`, pick && (() => pick(g, k))));
    });
    s.append(text(X(g.total) + 6, y + 15, g.total.toLocaleString(), {fill: INK}));
  });
  box.replaceChildren(s);
}

/** months: [{key: '2027-01', label, count}] */
export function monthChart(box, months, title, pick) {
  const W = Math.max(320, box.clientWidth || 600), H = 250, left = 34, top = 14, base = H - 40;
  const scale = ticks(Math.max(...months.map(m => m.count))), max = scale.at(-1);
  const Y = v => base - v / max * (base - top), band = (W - left - 4) / months.length, w = Math.min(24, band - 2);
  const s = frame(W, H, title);
  for (const t of scale) s.append(svg('line', {x1: left, x2: W, y1: Y(t), y2: Y(t), stroke: t ? GRID : AXIS}),
    text(left - 6, Y(t) + 4, t.toLocaleString(), {'text-anchor': 'end'}));
  const peak = Math.max(...months.map(m => m.count));
  const january = months.findIndex(m => m.key.endsWith('-01'));
  months.forEach((m, i) => {
    const x = left + i * band + (band - w) / 2, mid = x + w / 2;
    if (i % 3 === 0) s.append(text(mid, base + 18, m.label.split(' ')[0], {'text-anchor': 'middle'}));
    if (m.key.endsWith('-01') || (i === 0 && january > 1)) s.append(text(mid, base + 34, m.key.slice(0, 4), {'text-anchor': 'middle'}));
    if (!m.count) return;
    const y = Y(m.count), r = 4;
    s.append(hover(svg('g', {}, svg('rect', {x: left + i * band, y: top, width: band, height: base - top, fill: 'transparent'}),
      svg('path', {class: 'mark', fill: BLUE, d: `M${x} ${base}V${y + r}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}V${base}z`})),
      `${m.label}\n${m.count} ${m.count === 1 ? 'item expires' : 'items expire'}`, pick && (() => pick(m))));
    if (m.count === peak) s.append(text(mid, y - 4, m.count, {'text-anchor': 'middle', fill: INK}));
  });
  box.replaceChildren(s);
}

export function savePng(box, title, subtitle, file) {
  const src = box.querySelector('svg');
  if (!src) return;
  const W = +src.getAttribute('width'), H = +src.getAttribute('height'), pad = 20, head = 48;
  const inner = src.cloneNode(true);
  inner.setAttribute('x', pad);
  inner.setAttribute('y', pad + head);
  const out = svg('svg', {xmlns: 'http://www.w3.org/2000/svg', width: W + 2 * pad, height: H + 2 * pad + head, 'font-family': FONT},
    svg('rect', {width: '100%', height: '100%', fill: '#fff'}),
    text(pad, pad + 14, title, {'font-size': 16, 'font-weight': 600, fill: INK}), text(pad, pad + 34, fit(subtitle, W)), inner);
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(out)], {type: 'image/svg+xml'}));
  const img = new Image();
  img.onload = () => {
    const c = el('canvas', {width: (W + 2 * pad) * 2, height: (H + 2 * pad + head) * 2}), x = c.getContext('2d');
    x.scale(2, 2);
    x.drawImage(img, 0, 0);
    URL.revokeObjectURL(url);
    c.toBlob(b => {
      const a = el('a', {href: URL.createObjectURL(b), download: file});
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    });
  };
  img.src = url;
}
