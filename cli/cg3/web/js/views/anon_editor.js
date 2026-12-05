// Vista «Editor»: Origen, Columnas, Vista previa, Despliegue y YAML sobre un borrador que sobrevive a una sesión caducada.
import { call } from '../api.js';
import { $, alertBox, field, h } from '../dom.js';
import * as store from '../state.js';
import * as D from '../anon/draft.js';
import * as S from '../anon/steps.js';
import { asList, fmtDate, input, readSample, select, showResult, table } from '../anon/ui.js';
import { icon, withIcon, ACTION_ICONS, TAG_ICONS } from '../icons.js';

const TABS = [['origen', 'Origen y destino', 'folder'], ['columnas', 'Columnas', 'columns'], ['preview', 'Vista previa', 'eye'], ['deploy', 'Despliegue', 'rocket'], ['yaml', 'YAML', 'code']];
const ACTIONS = [['keep', 'keep — conservar'], ['hash', 'hash — token HMAC'], ['redact', 'redact — valor fijo'], ['drop', 'drop — descartar']];
const CLASSES = [['', '(sin clasificar)'], ['publico', 'público'], ['interno', 'interno'], ['pii', 'pii'], ['sensible', 'sensible']];
const NORMS = ['none', 'trim', 'lower', 'upper', 'digits', 'alnum_upper', 'email'];
const TYPES = ['', 'string', 'tinyint', 'smallint', 'int', 'bigint', 'float', 'double', 'boolean', 'date', 'timestamp'];
const TAG_KEYS = ['centro_costo', 'owner', 'unidad', 'tipo', 'proyecto_global', 'proyecto'];

let root; let d; let tab = 'origen'; let env;
let TPL = null;               // catálogo de plantillas de normalización (lo entrega el servidor; solo lectura)
let sample = null;            // muestra subida para la vista previa (solo en memoria de esta pestaña)

const out = () => [$(root, '#status'), $(root, '#out')];
const cfg = () => d.config;
const persist = () => D.save(d);
const busy = () => { const [s] = out(); s.className = 'status'; s.textContent = 'Procesando…'; };
const result = (r) => showResult(...out(), r);
const fail = (e) => result({ error: e.message || String(e) });

async function run(path, extra = {}) {
  busy();
  try { const r = await call('/api/anon/' + path, { yaml: await D.yamlOf(d), env, ...extra }); result(r); return r; }
  catch (e) { fail(e); return null; }
}

// ------------------------------------------------------------------ Origen y destino
function tabOrigen(pane) {
  const c = cfg();
  const isNew = !d.existing;
  const nombre = input('f-nombre', c.nombre, (v) => { c.nombre = v; persist(); }, isNew ? {} : { readonly: true });
  const layer = select('f-layer', [['landing', 'landing — viene de la ingesta'], ['staging', 'staging — viene de la curación']], c.source.layer, (v) => {
    c.source.layer = v;
    c.source.marker = v === 'landing' ? '_CG3_SUCCESS' : (c.source.marker === '_CG3_SUCCESS' ? '_SUCCESS' : c.source.marker);
    persist(); marker.value = c.source.marker;
  });
  const marker = select('f-marker', [['_CG3_SUCCESS', '_CG3_SUCCESS'], ['_SUCCESS', '_SUCCESS'], ['none', 'none (esperar sin cambios)']], c.source.marker,
    (v) => { c.source.marker = v; persist(); });
  const tags = TAG_KEYS.map((k) => field(k, input('t-' + k, c.tags[k], (v) => { c.tags[k] = v; persist(); }), '', TAG_ICONS[k]));
  pane.replaceChildren(
    h('h2', {}, icon('id'), 'Identidad'),
    h('div', { class: 'grid' },
      field('Nombre (carpeta de la config)', nombre, isNew ? 'minúsculas, números y _ (no se puede cambiar después)' : 'No se puede renombrar una anonimización desplegada.', 'table'),
      field('Descripción', input('f-desc', c.descripcion, (v) => { c.descripcion = v; persist(); }), '', 'text'),
      field('Owner (correo del equipo)', input('f-owner', c.owner, (v) => { c.owner = v; persist(); }), '', 'users')),
    h('h2', {}, icon('tag'), 'Tags (obligatorios, reparten el costo)'), h('div', { class: 'grid' }, tags),
    h('h2', {}, icon('folder'), 'Origen'),
    h('div', { class: 'grid' },
      field('Capa de origen', layer, '', 'database'),
      field('Carpeta del dataset', input('f-prefix', c.source.prefix, (v) => { c.source.prefix = v; persist(); }), '', 'folder'),
      field('Particiones (separadas por coma)', input('f-parts', (c.source.partitions || []).join(', '), (v) => { c.source.partitions = asList(v); persist(); }),
        'Viajan en claro en la ruta: no particione por datos personales.', 'layers'),
      field('Marcador de partición lista', marker, 'En staging lo declara la curación y se escribe AL FINAL de cada partición.', 'flag')),
    h('h2', {}, icon('folderOut'), 'Destino (analytics)'),
    h('div', { class: 'grid' },
      field('Carpeta de salida (vacío = el nombre)', input('f-tprefix', c.target.prefix, (v) => { c.target.prefix = v; persist(); }), '', 'folder'),
      field('Tabla del catálogo', input('f-table', c.target.catalog.table, (v) => { c.target.catalog.table = v; persist(); }), '', 'table')),
    h('h2', {}, icon('shield'), 'Privacidad'),
    h('div', { class: 'grid' },
      field('Versión de la llave', input('f-kv', c.privacy.key_version, (v) => { c.privacy.key_version = Number.parseInt(v, 10) || 0; persist(); }, { type: 'number', min: '1' }),
        'Fija: rotar la llave nunca cambia los tokens sin cambiar este número (y reprocesar).', 'key'),
      field('Columnas que no figuran en la lista', select('f-unlisted', [['drop', 'descartar (recomendado)'], ['fail', 'fallar la ejecución']], c.privacy.on_unlisted_column,
        (v) => { c.privacy.on_unlisted_column = v; persist(); }), '', 'filter'),
      field('Escaneo de fugas en columnas keep', select('f-leak', [['fail', 'fallar'], ['warn', 'avisar'], ['off', 'apagado']], (c.quality || {}).leak_scan || 'warn',
        (v) => { c.quality = { ...(c.quality || {}), leak_scan: v }; persist(); }), '', 'search')),
    h('label', { class: 'check' }, (() => {
      const cb = h('input', { type: 'checkbox', id: 'f-reqcls' });
      cb.checked = !!c.privacy.require_classification;
      cb.addEventListener('change', () => { c.privacy.require_classification = cb.checked; persist(); });
      return cb;
    })(), icon('shield'), 'Exigir clasificación en cada columna (un keep solo puede ser público o interno)'));
}

// ------------------------------------------------------------------ Columnas
// Aviso (y «Restaurar») cuando el normalizador de una columna ya desplegada difiere del desplegado: cambia sus tokens.
function changeNotice(col, rerender) {
  const ch = S.changedColumns(d.baseline, [col])[0];
  if (!ch) return null;
  const restore = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('undo'), 'Restaurar el normalizador desplegado');
  restore.addEventListener('click', () => { const b = d.baseline[col.name]; col.normalizer = S.isTemplate(b) ? S.templateRef(b) : JSON.parse(JSON.stringify(b)); persist(); rerender(); });
  return h('div', { class: 'alert alert--warn', role: 'status' },
    h('h3', {}, 'Cambia los tokens de esta columna'),
    h('p', {}, `Desplegado: ${S.describe(ch.before)} → ahora: ${S.describe(ch.after)}. Las particiones ya procesadas conservan los tokens anteriores: `
      + 'no coincidirán con las nuevas hasta reprocesar (Ejecuciones → «Forzar»).'),
    restore);
}

// Probar el normalizador con valores escritos a mano (y compararlo con el desplegado si cambió).
function tryPanel(col) {
  const area = h('textarea', { rows: '3', spellcheck: 'false', 'aria-label': `Valores de ejemplo para ${col.name}`, placeholder: '0012345\n 12-345 \nN/A' });
  const go = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('play'), 'Probar');
  const outBox = h('div', { 'aria-live': 'polite' });
  go.addEventListener('click', async () => {
    const values = S.splitLines(area.value).slice(0, 20);
    if (!values.length) return outBox.replaceChildren(h('p', { class: 'hint' }, 'Escriba al menos un valor (uno por línea).'));
    const changed = S.changedColumns(d.baseline, [col])[0];
    const specs = [col.normalizer == null ? 'none' : col.normalizer, ...(changed ? [changed.before] : [])];
    outBox.replaceChildren(h('p', { class: 'hint' }, 'Probando…'));
    try {
      const r = await call('/api/anon/try-normalizers', { values, normalizers: specs, env });
      if (r.error) return outBox.replaceChildren(alertBox('err', 'No se pudo probar', [r.error]));
      if ((r.errors || []).length) return outBox.replaceChildren(alertBox('err', 'Normalizador inválido', r.errors));
      const cell = (x) => (x == null ? '(nulo: no se hashea)' : x);
      const head = changed ? ['Valor', 'Desplegado', 'Ahora', ''] : ['Valor', 'Resultado'];
      const rows = r.valores.map((v, i) => {
        const res = r.resultados[i];
        return changed ? [v, cell(res[1]), cell(res[0]), res[0] === res[1] ? 'igual' : 'distinto'] : [v, cell(res[0])];
      });
      outBox.replaceChildren(table(head, rows, 'Resultado de la prueba'),
        h('p', { class: 'hint' }, 'Solo se prueba el texto que escribió, en memoria; no se calcula ningún token.'));
    } catch (e) { outBox.replaceChildren(alertBox('err', 'No se pudo probar', [e.message])); }
  });
  return h('details', { class: 'try-norm' }, h('summary', {}, icon('flask'), 'Probar con valores de ejemplo'), area, h('div', { class: 'actions' }, go), outBox);
}

function stepRow(col, list, i, redraw, refresh) {
  const st = list[i];
  const save = () => { col.normalizer = S.toConfig(list); persist(); refresh(); };
  const num = (key, label, min = 1, max = 64) => field(label, input(null, st[key], (v) => { st[key] = v; save(); }, { type: 'number', min: String(min), max: String(max) }), '', 'ruler');
  const args = [];
  if (st.name === 'pad_left') args.push(num('width', 'Ancho'), field('Carácter de relleno', input(null, st.char, (v) => { st.char = v; save(); }, { maxlength: '1' }), '', 'type'));
  if (st.name === 'take_last' || st.name === 'take_first') args.push(num('n', 'n (caracteres)'));
  if (st.name === 'replace') args.push(field('Expresión regular (sintaxis de Java)', input(null, st.pattern, (v) => { st.pattern = v; save(); }), '', 'filter'),
    field('Reemplazo (vacío = quitar)', input(null, st.with, (v) => { st.with = v; save(); }), '', 'edit'));
  if (st.name === 'null_if') {
    const ta = h('textarea', { rows: '2', spellcheck: 'false', 'aria-label': 'Valores que se vuelven nulos' }); ta.value = st.values;
    ta.addEventListener('input', () => { st.values = ta.value; save(); });
    args.push(field('Valores (uno por línea; distingue mayúsculas)', Object.assign(ta, { id: `ni${i}${Math.random().toString(36).slice(2, 6)}` }), '', 'ban'),
      field('o expresión regular', input(null, st.pattern, (v) => { st.pattern = v; save(); }), '', 'filter'));
  }
  const kind = select(null, S.ALL_STEPS.map((n) => [n, S.STEP_LABELS[n]]), st.name, (v) => { list[i] = S.defaultStep(v); save(); redraw(); });
  const btn = (ico, label, fn, off = false) => { const b = h('button', { class: 'icon-btn', type: 'button', 'aria-label': label, title: label, disabled: off }, icon(ico)); b.addEventListener('click', fn); return b; };
  const problem = S.stepProblem(st);
  return h('li', { class: 'step-row' },
    h('div', { class: 'step-head' }, h('span', { class: 'col-num' }, String(i + 1)), withIcon('wand', kind),
      h('span', { class: 'col-tools' },
        btn('arrowUp', `Subir el paso ${i + 1}`, () => { list.splice(0, list.length, ...S.move(list, i, -1)); save(); redraw(); }, i === 0),
        btn('arrowDown', `Bajar el paso ${i + 1}`, () => { list.splice(0, list.length, ...S.move(list, i, 1)); save(); redraw(); }, i === list.length - 1),
        btn('trash', `Quitar el paso ${i + 1}`, () => { list.splice(i, 1); save(); redraw(); }, list.length === 1))),
    args.length ? h('div', { class: 'col-fields' }, args) : null,
    problem ? h('div', { class: 'hint hint--err' }, `Paso ${i + 1}: ${problem}`) : null);
}

function stepsEditor(col, onChange) {
  const list = S.fromConfig(col.normalizer);
  const summary = h('p', { class: 'hint' });
  const holder = h('ol', { class: 'step-list' });
  const refresh = () => { summary.textContent = `Secuencia: ${S.describe(col.normalizer)} (se aplica en orden; un valor que queda vacío es nulo y no se hashea).`; onChange(); };
  const redraw = () => { holder.replaceChildren(...list.map((_, i) => stepRow(col, list, i, redraw, refresh))); };
  const add = select(null, [['', 'Agregar paso…'], ...S.ALL_STEPS.map((n) => [n, S.STEP_LABELS[n]])], '', (v) => {
    if (!v) return;
    if (list.length >= S.MAX_STEPS) { summary.textContent = `Hasta ${S.MAX_STEPS} pasos.`; return; }
    list.push(S.defaultStep(v)); col.normalizer = S.toConfig(list); persist(); redraw(); refresh(); add.value = '';
  });
  add.setAttribute('aria-label', 'Agregar paso');
  redraw(); refresh();
  return h('div', { class: 'steps-editor' }, holder, h('div', { class: 'actions' }, withIcon('plus', add)), summary,
    h('p', { class: 'hint' }, 'El orden importa: p. ej. «pad_left» antes de «null_if» convierte «0» en «0000000000» y ya no se anula; ponga «null_if» antes de rellenar.'));
}

const COUNTRY = { PE: 'Perú', CL: 'Chile', CO: 'Colombia', EC: 'Ecuador', AR: 'Argentina', MX: 'México' };
const tplLabel = (t) => `${COUNTRY[t.pais] || t.pais || 'genérico'} · ${t.tipo} · ${t.alias}`;

// Catálogo de plantillas del servidor (se lee una vez; si falla, el selector sigue sin plantillas).
async function loadTemplates() {
  if (TPL !== null) return TPL;
  try { const r = await call('/api/anon/templates', { env }); TPL = r.plantillas || []; } catch { TPL = []; }
  return TPL;
}

// Detalle de la plantilla elegida: descripción, versión FIJA, pasos, ejemplos y las dos acciones explícitas (nunca automáticas).
function templateInfo(col, rerender) {
  const n = col.normalizer;
  const t = (TPL || []).find((x) => x.alias === n.template);
  if (!t) return h('div', { class: 'hint hint--err' }, `La plantilla «${n.template}» no está en el catálogo del servidor.`);
  const ver = t.versiones[String(n.version)];
  if (!ver) return h('div', { class: 'hint hint--err' }, `La plantilla «${n.template}» no tiene la versión ${n.version} (vigente: ${t.vigente}).`);
  const acts = [];
  if (t.vigente > n.version) {
    const up = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('arrowUp'), `Pasar a la versión vigente (v${t.vigente})`);
    up.addEventListener('click', () => { col.normalizer = { template: n.template, version: t.vigente }; persist(); rerender(); });
    acts.push(up);
  }
  const own = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('edit'), 'Convertir en pasos propios (editable)');
  own.addEventListener('click', () => { col.normalizer = JSON.parse(JSON.stringify(ver.steps)); persist(); rerender(); });
  acts.push(own);
  return h('div', { class: 'tpl-info' },
    h('p', {}, t.descripcion),
    h('p', { class: 'hint' }, `Versión fija v${n.version}${t.vigente > n.version ? ` (la vigente es v${t.vigente}: no se aplica sola; cambiar de versión cambia los tokens)` : ' (vigente)'} · pasos: ${S.describe(ver.steps)}`),
    ver.ejemplos.length ? table(['Ejemplo', 'Resultado'], ver.ejemplos.map(([i, o]) => [i, o == null ? '(nulo: no se hashea)' : o]), `Ejemplos de ${n.template}`) : null,
    h('div', { class: 'actions' }, acts));
}

function normalizerCell(col, rerender) {
  if (col.action !== 'hash') return null;
  const n = col.normalizer;
  const isSteps = Array.isArray(n);
  const isTpl = S.isTemplate(n);
  const advanced = n && typeof n === 'object' && !isSteps && !isTpl;
  const tpls = [...(TPL || [])].sort((a, b) => tplLabel(a).localeCompare(tplLabel(b)));
  const mode = isTpl ? `tpl:${n.template}` : (isSteps ? 'steps' : (advanced ? '__adv' : (n || 'none')));
  const known = tpls.some((t) => t.alias === (isTpl && n.template));
  const opts = [...NORMS.map((x) => [x, x]), ['steps', 'por pasos…'],
    ...tpls.map((t) => [`tpl:${t.alias}`, `Plantilla · ${tplLabel(t)}`]),
    ...(isTpl && !known ? [[mode, `Plantilla · ${n.template} (no está en el catálogo)`]] : []),
    ...(advanced ? [['__adv', `${n.type} (avanzado: YAML)`]] : [])];
  const sel = select(null, opts, mode, (v) => {
    if (v === '__adv' || v === mode) return;
    if (v === 'steps') col.normalizer = S.toConfig(S.stepsFromSimple(isSteps || isTpl ? null : n));
    else if (v.startsWith('tpl:')) col.normalizer = { template: v.slice(4), version: tpls.find((t) => t.alias === v.slice(4)).vigente };
    else col.normalizer = v;
    persist(); rerender();
  });
  const notice = h('div', { 'aria-live': 'polite' });
  const upd = () => { const n2 = changeNotice(col, rerender); if (n2) notice.replaceChildren(n2); else notice.replaceChildren(); };
  const box = h('div', { class: 'field norm-cell' }, h('label', { for: sel.id }, icon('wand'), 'Normalizador'), sel,
    advanced ? h('div', { class: 'hint' }, `Normalizador ${n.type}: edítelo en la pestaña YAML.`)
      : (!col.normalizer || col.normalizer === 'none') ? h('div', { class: 'hint' }, 'Sin normalizador, valores con distinto formato producen tokens distintos. Si es un documento o teléfono, use una plantilla del catálogo.') : null,
    isSteps ? stepsEditor(col, upd) : null, isTpl ? templateInfo(col, rerender) : null, notice, tryPanel(col));
  upd();
  return box;
}

function columnCard(col, i, rerender) {
  const parts = new Set(cfg().source.partitions || []);
  const isPart = parts.has(col.name);
  const set = (k, v) => { if (v === '' || v == null) delete col[k]; else col[k] = v; persist(); };
  const act = select(null, ACTIONS, col.action, (v) => {
    col.action = v;
    delete col.sugerida;
    if (v === 'hash') { col.domain = col.domain || col.name || ''; col.normalizer = col.normalizer || 'none'; }
    if (v === 'redact') col.value = col.value ?? '***';
    if (v !== 'hash') { delete col.domain; delete col.isolation; delete col.normalizer; }
    if (v !== 'redact') delete col.value;
    persist(); rerender();
  });
  const del = h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Quitar la columna ${col.name}`, title: 'Quitar la columna', onclick: () => { cfg().columns.splice(i, 1); persist(); rerender(); } }, icon('trash'));
  const fields = [
    field('Nombre en el origen', input(null, col.name, (v) => { col.name = v; persist(); }), '', 'columns'),
    field('Acción', act, '', ACTION_ICONS[col.action]),
  ];
  if (col.action === 'hash') {
    fields.push(field('Dominio', input(null, col.domain, (v) => set('domain', v)), 'Mismo dominio = mismo token = se pueden unir tablas.', 'link'),
      field('Aislamiento', select(null, [['project', 'proyecto (join entre tablas)'], ['table', 'tabla (sin join)']], col.isolation || 'project', (v) => set('isolation', v === 'project' ? '' : v)), '', 'lock'),
      normalizerCell(col, rerender));
  }
  if (col.action === 'redact') fields.push(field('Valor fijo', input(null, col.value, (v) => { col.value = v; persist(); }), '', 'edit'));
  if (col.action !== 'drop') fields.push(field('Nombre en analytics (opcional)', input(null, col.as, (v) => set('as', v)), '', 'folderOut'));
  fields.push(field('Clasificación', select(null, CLASSES, col.classification || '', (v) => { delete col.sugerida; set('classification', v); }), '', 'shield'),
    field('Tipo en el origen', select(null, TYPES.includes(col.type || '') ? TYPES.map((x) => [x, x || '(sin tipo)']) : [[col.type, col.type], ...TYPES.map((x) => [x, x || '(sin tipo)'])],
      col.type || '', (v) => set('type', v)), '', 'type'));
  const sens = ['pii', 'sensible'].includes(col.classification) && col.action === 'keep';
  return h('div', { class: 'col-card' + (col.sugerida ? ' unconfirmed' : '') },
    h('div', { class: 'col-head' }, h('span', { class: 'col-num' }, String(i + 1)), icon(ACTION_ICONS[col.action]), h('strong', {}, col.name || '(sin nombre)'),
      isPart ? h('span', { class: 'tag' }, 'partición') : null,
      col.sugerida ? h('span', { class: 'tag tag--warn' }, 'sugerida: revísela') : null,
      sens ? h('span', { class: 'tag tag--warn' }, 'pii/sensible no puede quedar en keep') : null,
      h('span', { class: 'col-tools' }, del)),
    h('div', { class: 'col-fields' }, fields));
}

async function importColumns(info, replaceSource) {
  const have = new Set(cfg().columns.map((c) => c.name));
  const incoming = info.columns.filter((c) => !have.has(c.name)).map((c) => {
    const col = { name: c.name, action: c.action };
    for (const k of ['domain', 'normalizer', 'classification', 'type']) if (c[k]) col[k] = c[k];
    if (c.action === 'redact') col.value = '***';
    if (c.sugerida) col.sugerida = true;
    return col;
  });
  cfg().columns.push(...incoming);
  if (replaceSource) {
    if (info.layer) cfg().source.layer = info.layer;
    if (info.prefix) cfg().source.prefix = info.prefix;
    if (info.partitions) cfg().source.partitions = info.partitions;
    if (info.layer === 'landing') cfg().source.marker = '_CG3_SUCCESS';
  }
  for (const [name, type] of Object.entries(info.part_types || {})) {
    if (!cfg().columns.some((c) => c.name === name)) cfg().columns.push({ name, action: 'keep', type });
  }
  persist();
  return incoming.length;
}

function tabColumnas(pane) {
  const list = h('div', { class: 'col-list' });
  const draw = () => {
    list.replaceChildren(...cfg().columns.map((c, i) => columnCard(c, i, draw)));
    if (!cfg().columns.length) list.replaceChildren(h('p', { class: 'hint' }, 'Aún no hay columnas. Importe desde una ingesta, el catálogo o una muestra, o agréguelas a mano.'));
  };
  const msg = h('div', { 'aria-live': 'polite' });
  const say = (kind, title, lines = []) => msg.replaceChildren(alertBox(kind, title, lines));

  const ing = h('select', { id: 'imp-ing', 'aria-label': 'Ingesta de origen' }, h('option', { value: '' }, '(elija una ingesta)'));
  const bImp = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('download'), 'Importar de la ingesta');
  const db = h('input', { id: 'imp-db', placeholder: 'base_de_datos', 'aria-label': 'Base del catálogo', autocomplete: 'off' });
  const tb = h('input', { id: 'imp-tb', placeholder: 'tabla', 'aria-label': 'Tabla del catálogo', autocomplete: 'off' });
  const bCat = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('download'), 'Importar del catálogo');
  const file = h('input', { type: 'file', id: 'imp-file', accept: '.csv,.txt,.gz,.tsv', 'aria-label': 'Muestra de datos' });
  const hdr = select('imp-hdr', [['', 'Cabecera: detectar'], ['si', 'La primera fila son nombres de columna'], ['no', 'Sin cabecera (la primera fila son datos)']], '', () => {});
  const bFile = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('download'), 'Leer columnas de la muestra');
  const add = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('plus'), 'Agregar columna');

  const imported = async (path, body, replaceSource) => {
    say('ok', 'Leyendo…');
    try {
      const r = await call('/api/anon/' + path, { env, ...body });
      if (r.error) return say('err', 'No se pudo importar', [r.error, ...(r.code === 'cabecera_dudosa' ? ['Elija una opción en «Cabecera» y vuelva a leer la muestra. Sin cabecera, las columnas se llaman col_1, col_2…'] : [])]);
      const n = await importColumns(r, replaceSource);
      draw();
      say(n ? 'ok' : 'warn', n ? `Se agregaron ${n} columnas` : 'No hay columnas nuevas', [
        ...(r.warnings || []), n ? 'Las acciones marcadas «sugerida» salen del nombre de la columna: revíselas una por una.' : '']);
    } catch (e) { say('err', 'No se pudo importar', [e.message]); }
  };
  bImp.addEventListener('click', () => ing.value && imported('from-ingesta', { tabla: ing.value }, true));
  bCat.addEventListener('click', () => db.value.trim() && tb.value.trim() && imported('from-catalog', { database: db.value.trim(), table: tb.value.trim() }, false));
  bFile.addEventListener('click', async () => {
    if (!file.files[0]) return say('warn', 'Elija un archivo de muestra');
    imported('from-sample', { ...(await readSample(file.files[0])), ...(hdr.value ? { header: hdr.value === 'si' } : {}) }, false);
  });
  add.addEventListener('click', () => { cfg().columns.push({ name: '', action: 'keep' }); persist(); draw(); });

  loadTemplates().then(() => draw());
  call('/api/anon/ingestas', { env }).then((r) => (r.ingestas || []).forEach((i) => ing.append(h('option', { value: i.tabla }, i.tabla)))).catch(() => {});

  pane.replaceChildren(
    h('h2', {}, icon('columns'), 'Columnas (lista blanca)'),
    h('p', { class: 'hint' }, 'Lo que no figura aquí no llega a analytics. La muestra que suba se lee en memoria y no se guarda ni se envía a AWS.'),
    h('div', { class: 'card card--inner' }, h('h3', {}, icon('download'), 'Empezar desde…'),
      h('div', { class: 'row' }, withIcon('database', ing), bImp), h('div', { class: 'row' }, withIcon('database', db), withIcon('table', tb), bCat),
      h('div', { class: 'row' }, withIcon('upload', file), withIcon('heading', hdr), bFile), msg),
    list, h('div', { class: 'actions' }, add));
  draw();
}

// ------------------------------------------------------------------ Vista previa
function tabPreview(pane) {
  const rows = h('input', { type: 'number', id: 'pv-rows', min: '1', max: '50', value: '6', 'aria-label': 'Filas' });
  const file = h('input', { type: 'file', id: 'pv-file', accept: '.csv,.txt,.gz,.tsv', 'aria-label': 'Muestra para la vista previa' });
  const go = h('button', { class: 'btn', type: 'button' }, icon('play'), 'Generar vista previa');
  const area = h('div', { 'aria-live': 'polite' });
  go.addEventListener('click', async () => {
    busy();
    area.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Aplicando las reglas…'));
    try {
      const body = { yaml: await D.yamlOf(d), env, rows: Number.parseInt(rows.value, 10) || 6 };
      sample = file.files[0] ? await readSample(file.files[0]) : null;
      const r = await call('/api/anon/preview', { ...body, ...(sample || {}) });
      result(r);
      if (r.error || (r.errors || []).length) { area.replaceChildren(); return; }
      const cols = Object.keys(r.entrada[0] || {});
      area.replaceChildren(
        alertBox('warn', 'Llave de demostración', ['Los tokens usan una llave aleatoria que solo existe en esta ventana: no coinciden con los reales y cambian en cada vista previa.']),
        h('h3', {}, r.origen === 'muestra' ? 'Entrada (su muestra)' : 'Entrada (datos sintéticos)'),
        table(cols, r.entrada.map((x) => cols.map((c) => x[c])), 'Entrada'),
        h('h3', {}, 'Salida en analytics'),
        table(r.columnas_salida, r.salida.map((x) => r.columnas_salida.map((c) => x[c])), 'Salida'),
        h('p', { class: 'hint' }, `Descartadas: ${r.descartadas.join(', ') || 'ninguna'} · tokens que se unen entre filas con el mismo valor: ${r.tokens_unidos}`));
    } catch (e) { fail(e); area.replaceChildren(); }
  });
  pane.replaceChildren(h('h2', {}, icon('eye'), 'Vista previa'),
    h('p', { class: 'hint' }, 'Por defecto se usan datos sintéticos (quien define las reglas no necesita leer datos personales). Si sube una muestra, se procesa en memoria y no se guarda.'),
    h('div', { class: 'row' }, h('label', { for: 'pv-rows' }, icon('list'), 'Filas'), rows, withIcon('upload', file), go), area);
}

// ------------------------------------------------------------------ Despliegue
function tabDeploy(pane) {
  const btn = (ico, label, cls, fn) => { const b = h('button', { class: `btn ${cls}`, type: 'button' }, icon(ico), label); b.addEventListener('click', fn); return b; };
  const hist = h('div', { 'aria-live': 'polite' });
  const needName = () => { if (!cfg().nombre) { result({ error: 'Escriba el nombre en «Origen y destino».' }); return false; } return true; };
  const history = async () => {
    if (!needName()) return;
    const r = await call('/api/anon/history', { nombre: cfg().nombre, env });
    if (r.error) return hist.replaceChildren(alertBox('err', 'No se pudo leer el historial', [r.error]));
    hist.replaceChildren(r.versiones.length ? table(['Versión', 'Fecha', 'Tamaño', ''], r.versiones.map((v) => [v.version_id, fmtDate(v.last_modified), `${v.size} B`,
      v.is_latest ? 'vigente' : (() => {
        const b = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('undo'), 'Restaurar');
        b.addEventListener('click', async () => {
          const sim = await call('/api/anon/rollback', { nombre: cfg().nombre, version: v.version_id, env });
          if (sim.error) return result(sim);
          if (confirm(`¿Restaurar la versión ${v.version_id} de «${cfg().nombre}»?\nAmbiente: ${env} · cuenta ${store.get().conn.account}`)) result(await call('/api/anon/rollback', { nombre: cfg().nombre, version: v.version_id, env, confirm: true }));
        });
        return b;
      })()]), 'Versiones') : h('p', { class: 'hint' }, 'Sin versiones.'));
  };
  const changed = S.changedColumns(d.baseline, cfg().columns);
  let deployBtn;
  const gate = h('div', { 'aria-live': 'polite' });
  if (changed.length) {
    const ack = h('input', { type: 'checkbox', id: 'dp-ack' });
    ack.addEventListener('change', () => { deployBtn.disabled = !ack.checked; });
    gate.replaceChildren(alertBox('warn', 'Este despliegue cambia tokens ya publicados',
      [...changed.map((c) => `${c.name}: ${S.describe(c.before)} → ${S.describe(c.after)}`),
        'Las particiones ya procesadas conservan los tokens anteriores hasta reprocesarlas (Ejecuciones → «Forzar»); mientras tanto, los joins entre particiones viejas y nuevas no coinciden.']),
      h('label', { class: 'check' }, ack, icon('alert'), 'Entiendo que debo reprocesar las particiones ya procesadas después de desplegar'));
  }
  pane.replaceChildren(h('h2', {}, icon('rocket'), 'Validar y desplegar'), gate,
    h('p', { class: 'hint' }, 'Desplegar sube la config a S3 (con versión) y crea la tabla de analytics. Antes, «Simular» muestra lo que haría sin escribir nada.'),
    h('div', { class: 'actions' },
      btn('checkCircle', 'Validar', 'btn--secondary', () => run('validate')), btn('list', 'Plan y DDL', 'btn--secondary', () => run('plan')),
      btn('diff', 'Comparar con lo desplegado', 'btn--secondary', () => needName() && run('diff', { nombre: cfg().nombre })),
      btn('flask', 'Simular despliegue', 'btn--secondary', () => run('deploy', { confirm: false })),
      deployBtn = btn('rocket', 'Desplegar', '', async () => {
        const c = store.get().conn;
        if (!confirm(`¿Subir «${cfg().nombre}» a S3 y crear la tabla en Athena?\nAmbiente: ${env} · cuenta ${c.account}`)) return;
        const send = (extra = {}) => run('deploy', { confirm: true, nuevo: !d.existing, ...extra });
        let r = await send();
        if (r && r.code === 'ya_existe' && confirm(`${r.errors[0]}\n\n¿Sobrescribir?`)) r = await send({ overwrite: true });
        if (r && r.desplegado) { D.markDeployed(d); if (changed.length) result({ ...r, text: (r.text || '') + reprocessText(changed) }); $(root, '#mode-tag').textContent = 'edición'; gate.replaceChildren(); deployBtn.disabled = false; }
      }),
      btn('history', 'Historial de versiones', 'btn--secondary', history)), hist);
  if (changed.length) deployBtn.disabled = true;
}

const reprocessText = (changed) => `\n\nSiguiente paso: reprocese con «Forzar» (Ejecuciones) para que las particiones ya procesadas usen el nuevo normalizador de: ${changed.map((c) => c.name).join(', ')}.`;

// ------------------------------------------------------------------ YAML
async function tabYaml(pane) {
  const area = h('textarea', { id: 'y-text', spellcheck: 'false', 'aria-label': 'YAML de la anonimización' });
  try { area.value = await D.yamlOf(d); } catch (e) { area.value = ''; fail(e); }
  const apply = h('button', { class: 'btn', type: 'button' }, icon('check'), 'Aplicar el YAML al formulario');
  apply.addEventListener('click', async () => {
    busy();
    try {
      const r = await call('/api/anon/parse', { yaml: area.value, env });
      if (r.error) return result(r);
      d.config = r.config; persist(); result({ errors: r.errors, warnings: r.warnings, text: r.errors.length ? '' : 'YAML aplicado' });
    } catch (e) { fail(e); }
  });
  pane.replaceChildren(h('h2', {}, icon('code'), 'YAML'), h('p', { class: 'hint' }, 'Para opciones avanzadas (normalizadores phone o regex, compute…); los pasos de normalización se editan en Columnas. Se valida al aplicar.'), area, h('div', { class: 'actions' }, apply));
}

// ------------------------------------------------------------------ montaje
async function drawTab() {
  document.querySelectorAll('#tabs .step').forEach((b) => { b.classList.toggle('current', b.dataset.tab === tab); b.setAttribute('aria-selected', String(b.dataset.tab === tab)); });
  const pane = $(root, '#pane');
  ({ origen: tabOrigen, columnas: tabColumnas, preview: tabPreview, deploy: tabDeploy, yaml: tabYaml })[tab](pane);
}

export async function mount(r) {
  root = r;
  env = store.get().conn.env;
  d = D.load();
  if (!d) { d = D.start(D.blank(), false); }
  $(root, '#env-label').textContent = env;
  $(root, '#mode-tag').textContent = d.existing ? 'edición' : 'nueva';
  $(root, '#tabs').replaceChildren(...TABS.map(([id, label, ico], i) => {
    const b = h('button', { class: 'step', type: 'button', role: 'tab', 'data-tab': id }, h('span', { class: 'num' }, String(i + 1)), icon(ico), label);
    b.addEventListener('click', () => { tab = id; drawTab(); });
    return h('li', {}, b);
  }));
  tab = 'origen';
  await drawTab();
}
