// Vista «Anonimizaciones»: lista de configs de S3 con su estado, y Nueva / Editar / Ejecuciones.
import { call } from '../api.js';
import { $, alertBox, h } from '../dom.js';
import * as store from '../state.js';
import * as draft from '../anon/draft.js';
import { fmtDate } from '../anon/ui.js';
import { icon, setLabel } from '../icons.js';

let items = [];

function startNew() {
  draft.start(draft.blank(), false);
  location.hash = '#/anon-editor';
}

async function startEdit(nombre, btn) {
  btn.disabled = true;
  setLabel(btn, 'refresh', 'Cargando…');
  try {
    const r = await call('/api/anon/load', { nombre, env: store.get().conn.env });
    if (r.error) throw new Error(r.error);
    draft.start(r.config, true);
    location.hash = '#/anon-editor';
  } catch (e) {
    $(document, '#list-state').replaceChildren(alertBox('err', `No se pudo cargar «${nombre}»`, [e.message]));
    btn.disabled = false;
    setLabel(btn, 'edit', 'Editar');
  }
}

const ACTION_LABEL = { hash: 'hash', redact: 'redact', drop: 'drop', keep: 'keep' };
function actionsText(a) {
  return Object.entries(a || {}).filter(([k]) => ACTION_LABEL[k]).map(([k, n]) => `${n} ${k}`).join(' · ');
}

function stateCell(i) {
  const bits = [h('span', {}, `${i.particiones ?? 0} hechas`)];
  if (i.en_curso) bits.push(h('span', { class: 'tag' }, `${i.en_curso} en curso`));
  if (i.reintentando) bits.push(h('span', { class: 'tag tag--warn' }, `${i.reintentando} reintentando`));
  if (i.detenidas) bits.push(h('span', { class: 'tag tag--warn' }, `${i.detenidas} detenidas`));
  return h('span', {}, bits);
}

function render(root) {
  const q = $(root, '#q').value.trim().toLowerCase();
  const rows = items.filter((i) => !q || [i.nombre, i.prefix, i.tags && i.tags.centro_costo].some((v) => (v || '').toLowerCase().includes(q)));
  $(root, 'tbody').replaceChildren(...rows.map((i) => {
    const edit = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('edit'), 'Editar');
    edit.addEventListener('click', () => startEdit(i.nombre, edit));
    const runs = h('a', { class: 'btn btn--secondary btn--sm', href: '#/ejecuciones' }, icon('gauge'), 'Estado');
    runs.addEventListener('click', () => { try { sessionStorage.setItem('cg3.anon.run', i.nombre); } catch { /* sin almacenamiento */ } });
    return h('tr', {},
      h('td', {}, h('strong', {}, i.nombre), i.ilegible ? h('span', { class: 'tag tag--warn' }, 'config ilegible') : null,
        i.enabled === false ? h('span', { class: 'tag' }, 'deshabilitada') : null),
      h('td', {}, i.layer ? `${i.layer} / ${i.prefix}` : ''),
      h('td', {}, i.columnas == null ? '' : `${i.columnas}`, h('div', { class: 'hint' }, actionsText(i.acciones))),
      h('td', {}, i.key_version == null ? '' : `v${i.key_version}`),
      h('td', {}, stateCell(i)),
      h('td', {}, fmtDate(i.modificado)), h('td', { class: 'right' }, edit, ' ', runs));
  }));
  $(root, '#tbl').hidden = rows.length === 0;
  const state = $(root, '#list-state');
  if (!items.length) state.replaceChildren(alertBox('warn', 'Todavía no hay anonimizaciones en este ambiente', ['Pulse «Nueva anonimización» para crear la primera.']));
  else if (!rows.length) state.replaceChildren(h('p', { class: 'hint' }, 'Ninguna anonimización coincide con la búsqueda.'));
  else state.replaceChildren(h('p', { class: 'hint' }, `${rows.length} de ${items.length} anonimizaciones`));
}

async function load(root) {
  const state = $(root, '#list-state');
  state.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Leyendo las configuraciones de S3…'));
  $(root, '#tbl').hidden = true;
  const r = await call('/api/anon/list', { env: store.get().conn.env });
  if (r.error) { if (r.code !== 'sesion_caducada') state.replaceChildren(alertBox('err', 'No se pudo listar', [r.error])); return; }
  items = r.anonimizaciones;
  render(root);
  if (!r.detalle) state.append(h('p', { class: 'hint' }, 'Hay muchas anonimizaciones: solo se muestran los nombres y el estado. Use el buscador.'));
}

export async function mount(root) {
  $(root, '#env-label').textContent = store.get().conn.env;
  $(root, '#new').addEventListener('click', startNew);
  $(root, '#refresh').addEventListener('click', () => load(root));
  $(root, '#q').addEventListener('input', () => render(root));
  await load(root);
}
