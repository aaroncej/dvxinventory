import {$, STATUS, api, el, fail, pagedRows, pill} from './common.js';
import {groupChart, monthChart, savePng} from './charts.js';

const picked = {};  // filter key -> Set of chosen values
let data, groups = [], timer, pending;

// The address bar holds the filters, so a filtered report can be bookmarked or sent to a colleague.
function restore() {
  const p = new URLSearchParams(location.search);
  $('window').value = p.get('window') || 'all';
  if (!$('window').value) $('window').value = 'all';
  $('from').value = p.get('from') || '';
  $('to').value = p.get('to') || '';
  $('q').value = p.get('q') || '';
  $('retired').checked = p.get('retired') === '1';
  for (const [k, v] of p) if (k.includes('.')) (picked[k] ||= new Set()).add(v);
  return p.get('group');
}
let group = restore();

function query() {
  const p = new URLSearchParams();
  if ($('window').value !== 'all') p.set('window', $('window').value);
  if ($('window').value === 'custom') for (const k of ['from', 'to']) if ($(k).value) p.set(k, $(k).value);
  if ($('q').value.trim()) p.set('q', $('q').value.trim());
  if ($('retired').checked) p.set('retired', '1');
  for (const [k, set] of Object.entries(picked)) for (const v of set) p.append(k, v);
  return p;
}

async function load() {
  pending?.abort();
  const mine = pending = new AbortController();
  const p = query();
  $('range').hidden = $('window').value !== 'custom';
  $('csv').href = '/export/report.csv?' + p;
  $('xlsx').href = '/export/report.xlsx?' + p;
  const shown = new URLSearchParams(p);
  if (group) shown.set('group', group);
  history.replaceState(null, '', shown.size ? '?' + shown : location.pathname);
  try {
    const answer = await api('GET', '/api/report?' + p);
    if (mine !== pending) return;  // a newer filter has replaced this one
    data = answer;
    draw();
  } catch (e) { if (mine === pending) fail(e); }
}

function draw() {
  $('applied').textContent = `As of ${data.today}. ${data.applied.join('. ')}.`;
  drawChoices();
  drawTiles();
  drawGroupPicker();
  drawCharts();
  drawTable();
}

let openMenu = null;
function drawChoices() {
  $('choices').replaceChildren(...data.choices.map(c => {
    const set = picked[c.key] || new Set();
    const all = [...new Set([...c.values, ...set])];
    const menu = el('div', {class: 'menu', hidden: openMenu !== c.key}, all.length ? all.map(v => {
      const i = el('input', {type: 'checkbox', onchange: () => {
        const s = picked[c.key] ||= new Set();
        i.checked ? s.add(v) : s.delete(v);
        load();
      }});
      i.checked = set.has(v);
      return el('label', {class: 'check'}, i, v);
    }) : el('span', {class: 'muted'}, 'Nothing recorded yet'));
    return el('div', {class: 'multi', 'data-key': c.key}, c.label, el('button', {type: 'button', 'aria-expanded': String(openMenu === c.key), onclick: e => {
      const show = menu.hidden;
      closeMenus();
      if (show) { menu.hidden = false; openMenu = c.key; e.currentTarget.setAttribute('aria-expanded', 'true'); }
    }}, set.size === 0 ? 'Any' : set.size === 1 ? [...set][0] : `${set.size} chosen`), menu);
  }));
}
function closeMenus() {
  openMenu = null;
  for (const m of document.querySelectorAll('.menu')) { m.hidden = true; m.previousElementSibling.setAttribute('aria-expanded', 'false'); }
}
document.addEventListener('click', e => { if (e.target.isConnected && !e.target.closest('.multi')) closeMenus(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenus(); });

const WINDOW = {expired: 'expired', soon: '90', next: '91-180', later: 'later', nodate: 'nodate'};
function drawTiles() {
  $('tiles').replaceChildren(
    el('div', {class: 'tile'}, 'Servers in this report', el('b', {}, data.server_shown.toLocaleString()),
      el('small', {}, `of ${data.server_total.toLocaleString()} in the inventory`)),
    ...Object.keys(STATUS).map(k => {
      const on = $('window').value === WINDOW[k];
      return el('button', {class: 'tile', 'aria-pressed': String(on), onclick: () => { $('window').value = on ? 'all' : WINDOW[k]; load(); }},
        pill(k), el('b', {}, data.counts[k].toLocaleString()), el('small', {}, data.counts[k] === 1 ? 'item' : 'items'));
    }));
}

function groupings() {
  return [{key: 'name', label: data.columns.component.find(c => c.id === 'name').label, get: i => i.name},
    ...['server', 'component'].flatMap(t => data.columns[t].filter(c => c.filter)
      .map(c => ({key: `${t}.${c.id}`, label: c.label, get: i => i[t][c.id] || 'Not recorded'}))),
    {key: 'hostname', label: 'Server', get: i => i.hostname}];
}
function drawGroupPicker() {
  const g = groupings();
  if (!g.some(x => x.key === group)) group = 'name';
  $('group').replaceChildren(...g.map(x => el('option', {value: x.key}, x.label)));
  $('group').value = group;
}

function drawCharts() {
  const g = groupings().find(x => x.key === group);
  const map = new Map();
  for (const i of data.items) {
    const name = g.get(i);
    if (!map.has(name)) map.set(name, {name, counts: {}, total: 0});
    const e = map.get(name);
    e.counts[i.status] = (e.counts[i.status] || 0) + 1;
    e.total++;
  }
  groups = [...map.values()].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  let shown = groups;
  if (groups.length > 10) {
    const rest = {name: `${groups.length - 9} others`, counts: {}, total: 0, rest: true};
    for (const x of groups.slice(9)) {
      rest.total += x.total;
      for (const k in x.counts) rest.counts[k] = (rest.counts[k] || 0) + x.counts[k];
    }
    shown = [...groups.slice(0, 9), rest];
  }
  $('group-title').textContent = `Items by ${g.label.toLowerCase()}`;
  const none = () => el('p', {class: 'empty'}, 'Nothing matches these filters.');
  if (shown.length) groupChart($('group-chart'), shown, $('group-title').textContent, (x, k) => {
    if (x.rest) return;
    if (group.includes('.') && x.name !== 'Not recorded') picked[group] = new Set([x.name]);
    else if (!group.includes('.')) $('q').value = x.name;
    $('window').value = WINDOW[k];
    load();
  });
  else $('group-chart').replaceChildren(none());
  $('group-table').replaceChildren(el('thead', {}, el('tr', {}, el('th', {}, g.label),
    Object.values(STATUS).map(s => el('th', {class: 'num'}, s[0])), el('th', {class: 'num'}, 'Total'))),
    el('tbody', {}, groups.map(x => el('tr', {}, el('td', {}, x.name),
      Object.keys(STATUS).map(k => el('td', {class: 'num'}, x.counts[k] || 0)), el('td', {class: 'num'}, x.total)))));

  const [y, m] = data.today.split('-').map(Number), months = [];
  for (let n = 0; n < 24; n++) {
    const d = new Date(Date.UTC(y, m - 1 + n, 1));
    months.push({key: d.toISOString().slice(0, 7), label: d.toLocaleDateString('en', {month: 'short', year: 'numeric', timeZone: 'UTC'}), count: 0});
  }
  const index = Object.fromEntries(months.map(x => [x.key, x]));
  let past = 0, after = 0;
  for (const i of data.items) {
    if (!i.date) continue;
    if (i.days < 0) past++;
    else if (index[i.date.slice(0, 7)]) index[i.date.slice(0, 7)].count++;
    else after++;
  }
  if (months.some(x => x.count)) monthChart($('month-chart'), months, 'Expiries by month', x => {
    const [a, b] = x.key.split('-').map(Number);
    const first = `${x.key}-01`;
    $('window').value = 'custom';
    $('from').value = first < data.today ? data.today : first;
    $('to').value = new Date(Date.UTC(a, b, 0)).toISOString().slice(0, 10);
    load();
  });
  else $('month-chart').replaceChildren(el('p', {class: 'empty'}, 'Nothing here expires in the next 24 months.'));
  $('month-note').textContent = past || after ? `Not shown: ${past} already expired, ${after} expiring later.` : '';
  $('month-table').replaceChildren(el('thead', {}, el('tr', {}, el('th', {}, 'Month'), el('th', {class: 'num'}, 'Items'))),
    el('tbody', {}, months.map(x => el('tr', {}, el('td', {}, x.label), el('td', {class: 'num'}, x.count)))));
}

function drawTable() {
  const extra = ['server', 'component'].flatMap(t => data.columns[t].filter(c => c.filter && c.id !== 'status').map(c => [t, c]));
  const name = id => data.columns.component.find(c => c.id === id).label;
  $('count').textContent = `${data.items.length} items`;
  pagedRows($('list'), $('more'), el('tr', {}, ['Support', 'Expiry date'].map(h => el('th', {}, h)), el('th', {class: 'num'}, 'Days left'),
    [name('name'), name('version'), 'Hostname', 'Date type'].map(h => el('th', {}, h)), extra.map(([, c]) => el('th', {}, c.label))),
    data.items, i => el('tr', {}, el('td', {}, pill(i.status)), el('td', {class: 'date'}, i.date), el('td', {class: 'num'}, i.days ?? ''),
      el('td', {}, i.name), el('td', {}, i.version), el('td', {class: 'host'}, i.hostname), el('td', {}, i.date_kind),
      extra.map(([t, c]) => el('td', {}, i[t][c.id] || ''))), 'Nothing matches these filters.');
}

for (const id of ['window', 'from', 'to', 'retired']) $(id).addEventListener('change', load);
$('q').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(load, 250); });
$('filters').addEventListener('submit', e => { e.preventDefault(); load(); });
$('clear').addEventListener('click', () => {
  $('window').value = 'all';
  for (const id of ['from', 'to', 'q']) $(id).value = '';
  $('retired').checked = false;
  for (const k in picked) delete picked[k];
  load();
});
$('group').addEventListener('change', () => {
  group = $('group').value;
  const p = new URLSearchParams(location.search);
  p.set('group', group);
  history.replaceState(null, '', '?' + p);
  drawCharts();
});
$('group-png').addEventListener('click', () => savePng($('group-chart'), $('group-title').textContent, $('applied').textContent, 'inventory-graph.png'));
$('month-png').addEventListener('click', () => savePng($('month-chart'), 'Expiries by month, next 24 months', $('applied').textContent, 'expiries-by-month.png'));
// Printing includes every row, not only the ones on screen.
const allRows = () => { let b; while ((b = $('more').querySelector('button'))) b.click(); };
addEventListener('beforeprint', () => data && allRows());
$('print').addEventListener('click', () => print());
let resize;
addEventListener('resize', () => { clearTimeout(resize); resize = setTimeout(() => data && drawCharts(), 150); });
load();
