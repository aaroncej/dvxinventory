import {$, api, confirmDelete, el, fail, formDialog, toast} from './common.js';

const TYPES = {text: 'Text', number: 'Number', date: 'Date', choice: 'List of choices'};
const TABLES = {server: ['Server columns', 'Details recorded once for each server.'],
  component: ['Component columns', 'Details recorded for each application or component on a server.']};
let data;

async function load() {
  data = await api('GET', '/api/inventory');
  for (const t of Object.keys(TABLES)) draw(t);
}

function draw(t) {
  const cols = data.columns[t];
  const move = (c, step) => api('POST', `/api/columns/${t}/${c.id}/move`, {step}).then(load).catch(fail);
  $(t).replaceChildren(
    el('div', {class: 'head'}, el('div', {}, el('h2', {}, TABLES[t][0]), el('small', {}, TABLES[t][1])),
      el('button', {class: 'primary', onclick: () => edit(t)}, 'Add column')),
    el('div', {class: 'scroll'}, el('table', {}, el('thead', {}, el('tr', {},
      ['Name', 'Type', 'Settings', ''].map(h => el('th', {}, h)))), el('tbody', {}, cols.map((c, i) => el('tr', {},
      el('td', {}, c.label),
      el('td', {}, TYPES[c.type], c.type === 'choice' && el('small', {}, c.options.join(', '))),
      el('td', {}, [c.builtin && 'Built in', c.required && 'Required', c.filter && 'Report filter', c.expiry && 'Tracked as an expiry date']
        .filter(Boolean).join(', ')),
      el('td', {class: 'row-actions'},
        el('button', {disabled: i === 0, 'aria-label': `Move ${c.label} up`, onclick: () => move(c, -1)}, '↑'),
        el('button', {disabled: i === cols.length - 1, 'aria-label': `Move ${c.label} down`, onclick: () => move(c, 1)}, '↓'),
        el('button', {onclick: () => edit(t, c)}, 'Edit'),
        !c.builtin && el('button', {class: 'danger', onclick: () => remove(t, c)}, 'Delete'))))))));
}

function remove(t, c) {
  const rows = t === 'server' ? data.servers : data.servers.flatMap(s => s.components);
  const n = rows.filter(r => r.values[c.id]).length;
  confirmDelete(`Delete the ${c.label} column?`,
    n ? `This removes its value from ${n} entries. A backup copy is kept in the data folder.` : 'No entry has a value in it.',
    async () => { await api('DELETE', `/api/columns/${t}/${c.id}`); toast('Column deleted'); await load(); });
}

function edit(t, c) {
  const type = el('select', {name: 'type', disabled: !!c}, Object.entries(TYPES).map(([k, v]) => el('option', {value: k}, v)));
  type.value = c?.type || 'text';
  const check = (name, text, on, off) => {
    const i = el('input', {type: 'checkbox', name, disabled: off});
    i.checked = !!on;
    return el('label', {class: 'check'}, i, text);
  };
  const options = el('label', {}, 'Choices, one per line', el('textarea', {name: 'options', rows: 5, value: (c?.options || []).join('\n')}));
  const required = check('required', 'Must be filled in', c?.required, c?.builtin);
  const filter = check('filter', 'Offer as a filter and graph grouping in the report', c?.filter);
  const expiry = check('expiry', 'Track as an expiry date in the report', c?.expiry, c?.builtin);
  const show = () => {
    options.hidden = type.value !== 'choice';
    filter.hidden = !['text', 'choice'].includes(type.value);
    expiry.hidden = type.value !== 'date';
  };
  type.addEventListener('change', show);
  show();
  formDialog(c ? `Edit ${c.label}` : 'Add column', [
    el('label', {}, 'Name', el('input', {name: 'label', required: true, maxlength: 60, value: c?.label || ''})),
    el('label', {}, 'Type', type, c && el('small', {}, 'The type is fixed once a column exists.')),
    options, required, filter, expiry], 'Save column', async form => {
    const f = form.elements;
    await api(c ? 'PUT' : 'POST', `/api/columns/${t}${c ? '/' + c.id : ''}`, {
      label: f.label.value, type: type.value, options: f.options.value.split('\n'),
      required: f.required.checked, filter: f.filter.checked, expiry: f.expiry.checked});
    toast('Column saved');
    await load();
  });
}
load().catch(fail);
