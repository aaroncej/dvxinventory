import {$, api, canEdit, confirmDelete, dialog, el, fail, field, formDialog, pagedRows, pill, statusOf, toast, values} from './common.js';

let data, open = null, sort = {id: 'hostname', dir: 1};

async function load() {
  data = await api('GET', '/api/inventory');
  draw();
  if (open) detail(open.id, open.dialog);
}

function sorted(list) {
  const get = sort.id === '#' ? s => s.components.length : s => s.values[sort.id] || '';
  return [...list].sort((a, b) => {
    const x = get(a), y = get(b);
    if (x === '' || y === '') return x === y ? 0 : x === '' ? 1 : -1;  // blanks last either way
    return sort.dir * String(x).localeCompare(String(y), undefined, {numeric: true, sensitivity: 'base'});
  });
}

function draw() {
  const q = $('q').value.trim().toLowerCase();
  const has = v => Object.values(v).some(x => x.toLowerCase().includes(q));
  const list = sorted(data.servers.filter(s => !q || has(s.values) || s.components.some(c => has(c.values))));
  const cols = data.columns.server;
  const th = (id, label, cls) => el('th', {class: cls, 'aria-sort': sort.id === id ? (sort.dir > 0 ? 'ascending' : 'descending') : null},
    el('button', {class: 'sort', onclick: () => { sort = {id, dir: sort.id === id ? -sort.dir : 1}; draw(); }},
      label, sort.id === id ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''));
  $('count').textContent = q ? `${list.length} of ${data.servers.length} servers` : `${list.length} servers`;
  pagedRows($('list'), $('more'),
    el('tr', {}, cols.map(c => th(c.id, c.label)), th('#', 'Components', 'num')), list,
    s => el('tr', {}, cols.map(c => el('td', {class: c.type === 'date' ? 'date' : c.id === 'hostname' ? 'host' : ''},
      c.id === 'hostname' ? el('button', {class: 'link', onclick: () => detail(s.id)}, s.values.hostname) : s.values[c.id] || '')),
      el('td', {class: 'num'}, s.components.length)),
    data.servers.length ? 'No server matches that search.'
      : canEdit ? 'No servers yet. Choose Add server to record the first one.' : 'No servers have been recorded yet.');
}

function detail(id, existing) {
  const s = data.servers.find(x => x.id === id);
  if (!s) { existing?.close(); return; }
  const cols = data.columns.component;
  const pane = el('div', {class: 'pane'},
    el('div', {class: 'head'}, el('h2', {}, s.values.hostname), el('div', {class: 'actions'},
      canEdit && el('button', {onclick: () => editServer(s)}, 'Edit server'),
      canEdit && el('button', {class: 'danger', onclick: () => confirmDelete(`Delete ${s.values.hostname}?`,
        `This also deletes its ${s.components.length} components. To keep the record, set its status to Decommissioned instead.`,
        async () => { await api('DELETE', `/api/servers/${s.id}`); toast('Server deleted'); await load(); })}, 'Delete server'),
      el('button', {onclick: () => d.close()}, 'Close'))),
    el('dl', {class: 'facts'}, data.columns.server.filter(c => c.id !== 'hostname').map(c =>
      el('div', {}, el('dt', {}, c.label), el('dd', {}, s.values[c.id] || '–')))),
    el('div', {class: 'head'}, el('h2', {}, 'Components'),
      canEdit && el('button', {class: 'primary', onclick: () => editComponent(s)}, 'Add component')),
    el('div', {class: 'scroll'}, el('table', {}, el('thead', {}, el('tr', {},
      cols.map(c => el('th', {}, c.label)), el('th', {}, 'Support'), canEdit && el('th', {}))),
      el('tbody', {}, s.components.length ? s.components.map(c => el('tr', {},
        cols.map(k => el('td', {class: k.type === 'date' ? 'date' : ''}, c.values[k.id] || '')),
        el('td', {}, pill(statusOf(c.values.end_of_support, data.today))),
        canEdit && el('td', {class: 'row-actions'},
          el('button', {onclick: () => editComponent(s, c)}, 'Edit'),
          el('button', {class: 'danger', onclick: () => confirmDelete(`Delete ${c.values.name}?`, `It will be removed from ${s.values.hostname}.`,
            async () => { await api('DELETE', `/api/servers/${s.id}/components/${c.id}`); toast('Component deleted'); await load(); })}, 'Delete'))))
        : el('tr', {}, el('td', {class: 'empty', colspan: 99}, 'No components recorded for this server.'))))));
  const d = existing || dialog(pane, true);
  if (existing) existing.replaceChildren(pane);
  else { open = {id, dialog: d}; d.addEventListener('close', () => { open = null; }); }
}

function editServer(s) {
  formDialog(s ? `Edit ${s.values.hostname}` : 'Add server',
    el('div', {class: 'fields'}, data.columns.server.map(c => field(c, s?.values[c.id]))), 'Save server', async form => {
      const v = {values: values(form), rev: s?.rev};
      const saved = await api(s ? 'PUT' : 'POST', s ? `/api/servers/${s.id}` : '/api/servers', v);
      toast('Server saved');
      await load();
      if (!s) detail(saved.id);
    });
}

function editComponent(s, c) {
  formDialog(c ? `Edit ${c.values.name}` : `Add component to ${s.values.hostname}`,
    el('div', {class: 'fields'}, data.columns.component.map(k => field(k, c?.values[k.id]))), 'Save component', async form => {
      const base = `/api/servers/${s.id}/components`;
      await api(c ? 'PUT' : 'POST', c ? `${base}/${c.id}` : base, {values: values(form), rev: c?.rev});
      toast('Component saved');
      await load();
    });
}

$('q').addEventListener('input', () => data && draw());
$('add')?.addEventListener('click', () => data && editServer());
load().catch(fail);
