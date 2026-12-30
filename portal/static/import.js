import {$, api, el, pagedRows} from './common.js';

const FLAGS = {
  new: ['New', '+'], file: ['Duplicate in file', '2'], portal: ['Already in portal', '='],
  possible: ['Possible duplicate', '?'], problem: ["Can't import", '!']};
const VIEWS = {
  all: ['All rows', () => true],
  dup: ['All duplicates', i => ['file', 'portal', 'possible'].includes(i.flag)],
  file: ['Duplicate in file', i => i.flag === 'file'],
  portal: ['Already in portal', i => i.flag === 'portal'],
  possible: ['Possible duplicate', i => i.flag === 'possible'],
  problem: ['Needs checking', i => i.flag === 'problem' || i.issues.length > 0],
  new: ['New', i => i.flag === 'new']};
const ACTIONS = {skip: 'Leave out', add: 'Add', update: 'Update the portal'};
const label = (i, a) => a === 'skip' && i.flag === 'portal' ? 'Keep as it is in the portal' : ACTIONS[a];
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

let file, name, info, columns, plan, options, view;

const send = (step, opts) => {
  const f = new FormData();
  f.append('file', file, 'import.csv');
  f.append('options', JSON.stringify(opts));
  return api('POST', `/api/import/${step}`, f);
};

/** Runs one step with its button off, and shows any error above the steps. */
async function step(button, run) {
  $('error').hidden = true;
  if (button) button.disabled = true;
  try { await run(); }
  catch (e) {
    $('error').textContent = e.message;
    $('error').hidden = false;
    $('error').scrollIntoView({block: 'center'});
  }
  if (button) button.disabled = false;
}

$('file').addEventListener('change', e => step(null, async () => {
  $('match').hidden = $('preview').hidden = true;
  const picked = e.target.files[0];
  if (!picked) return;
  if (picked.size > 20 * 1024 * 1024) throw new Error('The file is larger than 20 MB. Split it into smaller files.');
  name = picked.name;
  file = new Blob([await picked.arrayBuffer()]);  // a copy, so later edits to the file can't change what was previewed
  await read();
}));

// A preview belongs to the matches it was made with.
$('match').addEventListener('input', () => { $('preview').hidden = true; });

async function read(header_row) {
  const [found, inventory] = await Promise.all([send('read', header_row ? {header_row} : {}), api('GET', '/api/inventory')]);
  info = found;
  columns = inventory.columns;
  drawMatch();
}

// ---- step 2: where each column goes ----
function drawMatch() {
  $('preview').hidden = true;
  const skipped = el('p', {class: 'note', role: 'status'});
  const rows = info.headings.map((h, i) => matchRow(h, i, () => count()));
  const count = () => {
    const left = info.headings.filter((h, i) => rows[i].read().to === 'skip');
    skipped.hidden = !left.length;
    skipped.textContent = `Not imported: ${left.join(', ')}.`;
    const clash = rows.some(r => r.read().to.startsWith('component:'));
    layout.textContent = clash ? 'Read as one row per component. Rows with the same hostname are put together under it.'
      : 'Read as one row per server.';
  };
  const layout = el('p', {class: 'muted'});
  const headerRow = el('input', {type: 'number', min: 1, value: info.header_row});
  headerRow.addEventListener('change', () => step(null, () => read(Number(headerRow.value))));
  const order = el('select', {}, info.date_order === 'unclear' && el('option', {value: ''}, 'Choose'),
    el('option', {value: 'dmy'}, 'Day first (31/01/2027)'), el('option', {value: 'mdy'}, 'Month first (01/31/2027)'));
  order.value = info.date_order === 'unclear' ? '' : info.date_order === 'mdy' ? 'mdy' : 'dmy';
  const check = (text, on) => {
    const i = el('input', {type: 'checkbox'});
    i.checked = on;
    return [i, el('label', {class: 'check'}, i, text)];
  };
  const [fill, fillLabel] = check('A blank hostname means the same server as the row above', false);
  const [choices, choicesLabel] = check('Add new values to lists of choices, such as a new environment', true);
  const go = el('button', {class: 'primary', onclick: () => step(go, async () => {
    if (info.date_order === 'unclear' && !order.value) {
      order.focus();
      throw new Error('Choose how dates are written. The ones in this file could be read either way.');
    }
    options = {header_row: info.header_row, date_order: order.value, fill_down: fill.checked,
      add_choices: choices.checked, columns: rows.map(r => r.read())};
    plan = await send('preview', options);
    view = plan.items.some(VIEWS.dup[1]) ? 'dup' : 'all';
    drawPreview();
  })}, 'Check for duplicates');
  $('match').replaceChildren(
    el('div', {class: 'head'}, el('div', {}, el('h2', {}, 'Match the columns'),
      el('small', {}, `${name}, ${plural(info.rows, 'row')}`), layout)),
    el('div', {class: 'filters'}, el('label', {}, 'Headings are on row', headerRow),
      info.date_order !== 'none' && el('label', {}, 'Dates such as 03/04/2027 are', order), fillLabel, choicesLabel),
    el('div', {class: 'scroll'}, el('table', {class: 'match'}, el('thead', {}, el('tr', {},
      ['Column in the file', 'Examples', 'Goes to', ''].map(h => el('th', {}, h)))), el('tbody', {}, rows.map(r => r.row)))),
    skipped, el('div', {class: 'actions'}, go));
  count();
  $('match').hidden = false;
}

function matchRow(heading, i, changed) {
  const s = info.suggested[i];
  const group = (label, table) => el('optgroup', {label},
    columns[table].map(c => el('option', {value: `${table}:${c.id}`}, c.label)));
  const to = el('select', {'aria-label': `Where ${heading} goes`}, el('option', {value: 'skip'}, "Don't import"),
    group('Server details', 'server'), group('Component details, one component per row', 'component'),
    el('optgroup', {label: 'This column is about one component'}, el('option', {value: 'wide'}, 'A component on the server')),
    el('optgroup', {label: 'New column'}, el('option', {value: 'new:server'}, 'New server column'),
      el('option', {value: 'new:component'}, 'New component column')));
  to.value = s.to;
  const part = el('input', {value: s.name || heading, maxlength: 200});
  const field = el('select', {}, columns.component.map(c => el('option', {value: c.id}, c.id === 'name' ? 'Its name' : c.label)));
  field.value = s.field || 'version';
  const label = el('input', {value: heading.slice(0, 60), maxlength: 60});
  const type = el('select', {}, el('option', {value: 'text'}, 'Text'), el('option', {value: 'date'}, 'Date'),
    el('option', {value: 'expiry'}, 'Expiry date, tracked in the report'));
  const wide = el('div', {class: 'extra'}, el('label', {}, 'Component', part), el('label', {}, 'The cells hold', field));
  const fresh = el('div', {class: 'extra'}, el('label', {}, 'Column name', label), el('label', {}, 'Type', type));
  const row = el('tr', {}, el('td', {}, heading), el('td', {class: 'muted'}, info.samples[i].join(', ') || 'Empty'),
    el('td', {}, to), el('td', {}, wide, fresh));
  const show = () => {
    wide.hidden = to.value !== 'wide';
    fresh.hidden = !to.value.startsWith('new:');
    row.className = to.value === 'skip' ? 'off' : '';
  };
  to.addEventListener('change', () => { show(); changed(); });
  show();
  return {row, read: () => to.value === 'wide' ? {to: 'wide', name: part.value, field: field.value}
    : to.value.startsWith('new:') ? {to: to.value, label: label.value, type: type.value} : {to: to.value}};
}

// ---- step 3: preview ----
function drawPreview() {
  plan.items.forEach(i => { i.chosen = i.action; });
  const n = Object.fromEntries(Object.entries(VIEWS).map(([k, [, test]]) => [k, plan.items.filter(test).length]));
  const table = el('table'), more = el('div', {class: 'more'}), total = el('p', {role: 'status'}), bulk = el('div', {class: 'actions'});
  const tiles = el('div', {class: 'tiles'});
  const save = el('button', {class: 'primary', onclick: () => step(save, async () => {
    const decisions = Object.fromEntries(plan.items.filter(i => i.chosen !== i.action).map(i => [i.key, i.chosen]));
    done(await send('save', {...options, stamp: plan.stamp, name, decisions}));
  })});
  const sum = () => {
    const out = new Set(plan.items.filter(i => i.kind === 'server' && i.flag !== 'file' && i.flag !== 'portal' && i.chosen === 'skip')
      .map(i => i.host.toLowerCase()));
    const c = (kind, act) => plan.items.filter(i => i.kind === kind && i.chosen === act
      && !(kind === 'component' && out.has(i.host.toLowerCase()))).length;
    const [sa, ca, su, cu] = [c('server', 'add'), c('component', 'add'), c('server', 'update'), c('component', 'update')];
    const all = sa + ca + su + cu;
    total.textContent = all ? `This will add ${plural(sa, 'server')} and ${plural(ca, 'component')}, and update ${plural(su, 'server')} and ${plural(cu, 'component')}.`
      : 'Nothing is selected to import.';
    save.textContent = 'Import';
    save.disabled = !all;
  };
  const show = v => {
    view = v;
    const list = plan.items.filter(VIEWS[v][1]);
    tiles.replaceChildren(...Object.entries(VIEWS).map(([k, [label]]) => el('button', {class: 'tile', 'aria-pressed': String(k === v),
      onclick: () => show(k)}, label, el('b', {}, n[k].toLocaleString()))));
    const can = a => list.filter(i => i.actions.includes(a));
    bulk.replaceChildren(...['skip', 'update', 'add'].filter(a => v !== 'all' && v !== 'new' && can(a).some(i => i.actions.length > 1))
      .map(a => el('button', {onclick: () => { can(a).forEach(i => { i.chosen = a; }); show(v); }},
        `${ACTIONS[a]}: all ${can(a).length.toLocaleString()} shown that allow it`)),
      list.length ? el('button', {onclick: () => extract(list)}, 'Download this list') : '');
    pagedRows(table, more, el('tr', {}, ['Row', 'Hostname', 'Component', 'Details in the file', 'Result', 'What to do'].map(h => el('th', {}, h))),
      list, i => itemRow(i, sum), 'Nothing in this list.');
    sum();
  };
  const extra = [...plan.new_columns.map(c => `New ${c.table} column: ${c.label}.`),
    ...plan.new_choices.map(c => `New choices for ${c.label}: ${c.choices.join(', ')}.`)];
  $('preview').replaceChildren(
    el('div', {class: 'head'}, el('div', {}, el('h2', {}, 'Preview'),
      el('small', {}, 'Nothing has been saved yet. Duplicates are left out unless you choose otherwise. If the file lists two versions of a component on one hostname, both are highlighted and kept.'))),
    tiles, extra.length ? el('p', {class: 'note'}, extra.join(' ')) : '', bulk,
    el('div', {class: 'scroll'}, table), more, el('div', {class: 'card finish'}, total, save));
  show(view);
  $('preview').hidden = false;
  $('preview').scrollIntoView();
}

const details = i => plan.columns[i.kind === 'component' ? 'component' : 'server']
  .filter(c => c.id !== 'hostname' && c.id !== 'name' && i.values[c.id]).map(c => `${c.label}: ${i.values[c.id]}`).join(', ');

function itemRow(i, changed) {
  const act = el('select', {'aria-label': `What to do with row ${i.row}, ${i.name || i.host}`},
    i.actions.map(a => el('option', {value: a}, a === 'add' && i.flag !== 'new' ? 'Add anyway' : label(i, a))));
  act.value = i.chosen;
  act.addEventListener('change', () => { i.chosen = act.value; changed(); });
  return el('tr', {class: `flag-${i.flag}${i.kind === 'server' ? ' is-server' : ''}`}, el('td', {class: 'num'}, String(i.row)),
    el('td', {class: 'host'}, i.host || '–'), el('td', {}, i.kind === 'server' ? el('span', {class: 'muted'}, 'Server') : i.name), el('td', {}, details(i)),
    el('td', {class: 'why'}, el('span', {class: 'pill'}, el('i', {class: `f-${i.flag}`, 'aria-hidden': 'true'}, FLAGS[i.flag][1]), FLAGS[i.flag][0]),
      i.notes.map(t => el('small', {}, t)), i.issues.map(t => el('small', {class: 'warn'}, `Check: ${t}`))),
    el('td', {}, i.actions.length > 1 ? act : label(i, 'skip')));
}

function extract(list) {
  const cell = v => {
    const t = String(v);
    return `"${(/^[=+\-@\t\r]/.test(t) ? "'" + t : t).replaceAll('"', '""')}"`;
  };
  const lines = [['Row', 'Hostname', 'Component', 'Details', 'Result', 'Reason', 'What to do'],
    ...list.map(i => [i.row, i.host, i.name, details(i), FLAGS[i.flag][0], [...i.notes, ...i.issues].join(' '), label(i, i.chosen)])];
  const url = URL.createObjectURL(new Blob(['\ufeff' + lines.map(l => l.map(cell).join(',')).join('\r\n')], {type: 'text/csv'}));
  const a = el('a', {href: url, download: 'import-check.csv'});
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function done(r) {
  $('match').hidden = true;
  $('file').value = '';
  $('preview').replaceChildren(el('div', {class: 'card'}, el('h2', {}, 'Import finished'),
    el('p', {}, `Added ${plural(r.servers_added, 'server')} and ${plural(r.components_added, 'component')}. Updated ${plural(r.servers_updated, 'server')} and ${plural(r.components_updated, 'component')}.`),
    el('p', {class: 'muted'}, 'A copy of the inventory from just before this import is in the backups folder.'),
    el('div', {class: 'actions'}, el('a', {class: 'button primary', href: '/servers'}, 'See the servers'))));
}
