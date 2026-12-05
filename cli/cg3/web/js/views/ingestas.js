// Vista «Ingestas»: configuraciones de S3 del ambiente conectado, con Nueva y Editar.
import { call } from '../api.js';
import { $, alertBox, clone, h } from '../dom.js';
import * as store from '../state.js';
import { clearSample } from '../wizard/sample.js';
import { icon, setLabel } from '../icons.js';

let items = [];

function fmtDate(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
}

async function startNew() {
  clearSample();
  const opts = await call('/api/wizard/options');
  const d = opts.defaults;
  store.wizardStart('nueva', {
    version: d.version, tabla: '', descripcion: '', owner: '', tags: {},
    source: { prefix: '', layout: '', formats: [], ...clone(d.source) },
    partitions: clone(d.partitions), target: { prefix: '', ...clone(d.target), catalog: { table: '' } },
    quality: clone(d.quality), alerts: clone(d.alerts), schedule: clone(d.schedule), compute: clone(d.compute),
  });
  location.hash = '#/asistente';
}

async function startEdit(tabla, btn) {
  btn.disabled = true;
  setLabel(btn, 'refresh', 'Cargando…');
  try {
    const r = await call('/api/load', { tabla });
    if (r.error) throw new Error(r.error);
    clearSample();
    store.wizardStart('editar', r.config);
    location.hash = '#/asistente';
  } catch (e) {
    $(document, '#list-state').replaceChildren(alertBox('err', `No se pudo cargar «${tabla}»`, [e.message]));
    btn.disabled = false;
    setLabel(btn, 'edit', 'Editar');
  }
}

function render(root) {
  const q = $(root, '#q').value.trim().toLowerCase();
  const rows = items.filter((i) => !q || [i.tabla, i.owner, i.centro_costo, i.proyecto].some((v) => (v || '').toLowerCase().includes(q)));
  const tbody = $(root, 'tbody');
  tbody.replaceChildren(...rows.map((i) => {
    const edit = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('edit'), 'Editar');
    edit.addEventListener('click', () => startEdit(i.tabla, edit));
    return h('tr', {},
      h('td', {}, h('strong', {}, i.tabla), i.ilegible ? h('span', { class: 'tag tag--warn' }, 'config ilegible') : null,
        i.habilitada === false ? h('span', { class: 'tag' }, 'schedule deshabilitado') : null),
      h('td', {}, i.owner || ''), h('td', {}, i.centro_costo || ''), h('td', {}, (i.formatos || []).join(', ')),
      h('td', {}, fmtDate(i.modificado)), h('td', { class: 'right' }, edit));
  }));
  $(root, '#tbl').hidden = rows.length === 0;
  const state = $(root, '#list-state');
  if (!items.length) state.replaceChildren(alertBox('warn', 'Todavía no hay ingestas en este ambiente', ['Pulse «Nueva ingesta» para crear la primera.']));
  else if (!rows.length) state.replaceChildren(h('p', { class: 'hint' }, 'Ninguna ingesta coincide con la búsqueda.'));
  else state.replaceChildren(h('p', { class: 'hint' }, `${rows.length} de ${items.length} ingestas`));
}

async function load(root) {
  const state = $(root, '#list-state');
  state.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Leyendo las configuraciones de S3…'));
  $(root, '#tbl').hidden = true;
  const r = await call('/api/ingestas');
  if (r.error) { state.replaceChildren(alertBox('err', 'No se pudo listar las ingestas', [r.error])); return; }
  items = r.ingestas;
  store.set({ catalog: r });
  render(root);
  if (!r.detalle) state.append(h('p', { class: 'hint' }, 'Hay muchas ingestas: solo se muestran los nombres y la fecha. Use el buscador.'));
}

export async function mount(root) {
  $(root, '#env-label').textContent = store.get().conn.env;
  $(root, '#new').addEventListener('click', () => startNew().catch((e) => $(root, '#list-state').replaceChildren(alertBox('err', 'No se pudo iniciar', [e.message]))));
  $(root, '#refresh').addEventListener('click', () => load(root));
  $(root, '#q').addEventListener('input', () => render(root));
  await load(root);
}
