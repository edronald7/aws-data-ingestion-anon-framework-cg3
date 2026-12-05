// Vista «Claves»: versiones y política de lectura, qué anonimización usa cuál, y crear/rotar con el nombre del proyecto escrito.
import { call } from '../api.js';
import { $, alertBox, h } from '../dom.js';
import * as store from '../state.js';
import { fmtDate, table } from '../anon/ui.js';
import { icon, setLabel } from '../icons.js';

let root; let env; let versions = [];

async function refresh() {
  const area = $(root, '#state');
  area.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Consultando…'));
  const r = await call('/api/anon/keys/status', { env });
  if (r.error) { area.replaceChildren(alertBox('err', 'No se pudo leer las llaves', [r.error])); return; }
  versions = r.versiones.map((v) => v.version);
  const pol = (v) => (v === true ? 'sí' : v === false ? h('span', { class: 'tag tag--warn' }, 'NO') : 'no se pudo consultar');
  area.replaceChildren(
    r.versiones.length ? table(['Versión', 'Creada', 'Lectura restringida al rol del job'], r.versiones.map((v) => [`v${v.version}`, fmtDate(v.creada), pol(v.lectura_restringida)]), 'Versiones')
      : alertBox('warn', 'Todavía no hay llaves', ['Cree la versión 1 más abajo (o con «cg3 anon keys init»).']),
    r.usos.length ? h('div', {}, h('h3', {}, icon('link'), 'Qué versión usa cada anonimización'),
      table(['Anonimización', 'Versión', 'Estado'], r.usos.map((u) => [u.nombre, `v${u.key_version}`,
        !u.existe ? h('span', { class: 'tag tag--warn' }, 'la versión no existe') : u.hay_mas_nueva ? 'hay una versión más nueva (rotar = cambiar key_version y reprocesar)' : 'al día']), 'Usos')) : null,
    h('p', { class: 'hint' }, `Secretos: ${r.prefijo}<n>`));
  const rotate = versions.length > 0;
  setLabel($(root, '#create-title'), rotate ? 'refresh' : 'key', rotate ? 'Rotar: crear la versión siguiente' : 'Crear la versión 1');
  setLabel($(root, '#create'), rotate ? 'refresh' : 'key', rotate ? 'Crear nueva versión' : 'Crear versión 1');
  $(root, '#create-hint').textContent = rotate
    ? 'La versión nueva no cambia ningún token por sí sola: cada anonimización sigue usando su key_version hasta que usted la cambie y reprocese.'
    : 'Se generan 32 bytes aleatorios en AWS, se cifran con la CMK del módulo y se bloquea su política. El valor no se muestra.';
  await simulate();
}

async function simulate() {
  const r = await call(versions.length ? '/api/anon/keys/rotate' : '/api/anon/keys/init', { env });
  $(root, '#sim').replaceChildren(r.error ? alertBox('err', 'No se puede crear ahora', [r.error]) : h('p', { class: 'hint' }, r.text));
}

async function create() {
  const typed = $(root, '#typed').value.trim();
  const btn = $(root, '#create');
  btn.disabled = true;
  try {
    const r = await call(versions.length ? '/api/anon/keys/rotate' : '/api/anon/keys/init', { env, confirm: true, typed_project: typed });
    $(root, '#sim').replaceChildren(r.error ? alertBox('err', 'No se creó la llave', [r.error]) : alertBox('ok', 'Llave creada', [r.text]));
    if (!r.error) { $(root, '#typed').value = ''; await refresh(); }
  } finally { btn.disabled = false; }
}

export async function mount(r) {
  root = r; env = store.get().conn.env;
  $(root, '#env-label').textContent = env;
  $(root, '#proj').textContent = store.get().conn.project;
  $(root, '#env2').textContent = env;
  $(root, '#acct').textContent = store.get().conn.account;
  $(root, '#refresh').addEventListener('click', refresh);
  $(root, '#create').addEventListener('click', create);
  await refresh();
}
