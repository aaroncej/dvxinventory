import {$, api, confirmDelete, el, fail, formDialog, toast} from './common.js';

let data;
async function load() {
  data = await api('GET', '/api/users');
  $('list').replaceChildren(el('thead', {}, el('tr', {}, ['Username', 'Role', '', ''].map(h => el('th', {}, h)))),
    el('tbody', {}, data.users.map(u => el('tr', {},
      el('td', {}, u.name, u.name === data.me ? ' (you)' : ''), el('td', {}, data.roles[u.role]),
      el('td', {class: 'muted'}, u.must_change ? 'Has a temporary password' : ''),
      el('td', {class: 'row-actions'},
        el('button', {onclick: () => role(u)}, 'Change role'),
        u.name !== data.me && el('button', {onclick: () => reset(u)}, 'Reset password'),
        u.name !== data.me && el('button', {class: 'danger', onclick: () => confirmDelete(`Delete ${u.name}?`, 'They will be signed out and lose access.',
          async () => { await api('DELETE', `/api/users/${u.name}`); toast('Account deleted'); await load(); })}, 'Delete'))))));
}
const roles = value => {
  const s = el('select', {name: 'role'}, Object.entries(data.roles).map(([k, v]) => el('option', {value: k}, v)));
  s.value = value;
  return el('label', {}, 'Role', s);
};
const pass = () => el('label', {}, 'Temporary password', el('input', {name: 'password', required: true, minlength: 10, autocomplete: 'off'}),
  el('small', {}, 'At least 10 characters. They choose their own when they first sign in.'));
const save = (method, url, text) => async form => {
  await api(method, url, Object.fromEntries(new FormData(form)));
  toast(text);
  await load();
};
const role = u => formDialog(`Role for ${u.name}`, roles(u.role), 'Save role', save('PUT', `/api/users/${u.name}`, 'Role saved'));
const reset = u => formDialog(`Reset password for ${u.name}`, pass(), 'Set password', save('PUT', `/api/users/${u.name}`, 'Password set'));
$('add').addEventListener('click', () => data && formDialog('Add account', [
  el('label', {}, 'Username', el('input', {name: 'name', required: true, autocapitalize: 'none', autocomplete: 'off'})), roles('editor'), pass()],
  'Add account', save('POST', '/api/users', 'Account added')));
load().catch(fail);
