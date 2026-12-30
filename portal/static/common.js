export const canEdit = !!document.body.dataset.edit;
export const $ = id => document.getElementById(id);

// Builds elements from text only, so inventory values can never run as markup.
export function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k === 'class') n.className = v;
    else if (k === 'value') n.value = v;
    else n.setAttribute(k, v === true ? '' : v);
  }
  n.append(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false));
  return n;
}

export async function api(method, url, body) {
  let r;
  try {
    r = await fetch(url, {
      method, headers: {'X-CSRF': document.querySelector('meta[name=csrf]').content,
        ...(body && !(body instanceof FormData) ? {'Content-Type': 'application/json'} : {})},
      body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined});
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new Error('The portal did not answer. Check your network connection and try again.');
  }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { location.reload(); }
  if (!r.ok) throw new Error(data.error || `The portal answered with an error (${r.status}).`);
  return data;
}

let timer;
export function toast(text) {
  $('toast').replaceChildren(el('div', {}, text));
  clearTimeout(timer);
  timer = setTimeout(() => $('toast').replaceChildren(), 4000);
}

export function dialog(content, wide) {
  const d = el('dialog', {class: wide ? 'wide' : ''}, content);
  document.body.append(d);
  d.addEventListener('close', () => d.remove());
  d.showModal();
  return d;
}

/** A dialog with a form. `save` gets the form and may throw; the message shows in the dialog. */
export function formDialog(title, body, saveText, save, danger) {
  const error = el('p', {class: 'error', role: 'alert', hidden: true});
  const go = el('button', {class: danger ? 'danger solid' : 'primary'}, saveText);
  const form = el('form', {}, el('h2', {}, title), body, error,
    el('div', {class: 'actions'}, go, el('button', {type: 'button', onclick: () => d.close()}, 'Cancel')));
  const d = dialog(form);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    go.disabled = true;
    error.hidden = true;
    try { await save(form); d.close(); }
    catch (x) { error.textContent = x.message; error.hidden = false; }
    go.disabled = false;
  });
  return d;
}

export const confirmDelete = (title, text, run) =>
  formDialog(title, el('p', {}, text), 'Delete', run, true);

export function field(c, value = '') {
  const common = {name: c.id, required: c.required};
  let input;
  if (c.type === 'choice') {
    input = el('select', common, el('option', {value: ''}, ''), c.options.map(o => el('option', {value: o}, o)));
  } else if (c.id === 'notes') {
    input = el('textarea', {...common, rows: 2, maxlength: 2000});
  } else {
    input = el('input', {...common, type: c.type === 'date' ? 'date' : c.type === 'number' ? 'number' : 'text',
      step: c.type === 'number' ? 'any' : null, maxlength: c.type === 'text' ? 2000 : null});
  }
  input.value = value;
  return el('label', {}, c.label, c.required ? el('span', {class: 'req'}, ' *') : null, input);
}

export const values = form => Object.fromEntries(new FormData(form));

/** Fills a table a page at a time, so a long inventory stays quick. */
export function pagedRows(table, more, head, items, row, emptyText) {
  const PAGE = 100;
  const body = el('tbody');
  table.replaceChildren(el('thead', {}, head), body);
  let shown = 0;
  const next = () => {
    body.append(...items.slice(shown, shown + PAGE).map(row));
    shown += PAGE;
    more.replaceChildren(shown < items.length
      ? el('button', {onclick: next}, `Show ${Math.min(PAGE, items.length - shown)} more of ${items.length}`) : '');
  };
  if (items.length) next();
  else {
    more.replaceChildren();
    body.append(el('tr', {}, el('td', {class: 'empty', colspan: 99}, emptyText)));
  }
}

export const STATUS = {
  expired: ['Expired', '!'], soon: ['Within 90 days', '1'], next: ['91 to 180 days', '2'],
  later: ['Over 180 days', '✓'], nodate: ['No date recorded', '?']};
export const pill = s => el('span', {class: 'pill'}, el('i', {class: s, 'aria-hidden': 'true'}, STATUS[s][1]), STATUS[s][0]);

export function statusOf(iso, today) {
  if (!iso) return 'nodate';
  const days = Math.round((Date.parse(iso) - Date.parse(today)) / 864e5);
  return days < 0 ? 'expired' : days <= 90 ? 'soon' : days <= 180 ? 'next' : 'later';
}
export const fail = e => toast(e.message);
