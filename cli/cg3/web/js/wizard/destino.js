// Paso 7: destino (prefijo, compresión, catálogo de Athena).
import { alertBox, field, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Destino';
const PREFIX_RE = /^[A-Za-z0-9_.=\-/]+$/;
const IDENT_RE = /^[a-z][a-z0-9_]*$/;

export function render(ctx) {
  const d = ctx.draft;
  const t = d.target;
  t.catalog = t.catalog || { table: d.tabla };
  const c = ctx.options.context || {};
  const path = h('code', { id: 'dest-path' });
  const drawPath = () => { path.textContent = `s3://${c.landing_bucket || '<landing>'}/${t.prefix || '<prefijo>'}/${(d.partitions || []).map((p) => `${p.name}=…`).join('/')}`; };

  const other = h('input', { type: 'checkbox', id: 'f-other-prefix', checked: t.prefix !== `${d.tabla}/` && t.prefix !== d.tabla });
  const prefix = h('input', { id: 'f-prefix', value: t.prefix || '', autocomplete: 'off', readonly: !other.checked });
  other.addEventListener('change', () => { prefix.readOnly = !other.checked; if (!other.checked) { prefix.value = `${d.tabla}/`; t.prefix = prefix.value; ctx.changed(); drawPath(); } });
  prefix.addEventListener('input', () => { t.prefix = prefix.value.trim(); ctx.changed(); drawPath(); });

  const comp = h('select', { id: 'f-compression' }, ctx.options.compressions.map((x) => h('option', { value: x.value }, x.label)));
  comp.value = t.compression || 'snappy';
  comp.addEventListener('change', () => { t.compression = comp.value; ctx.changed(); });
  const ingest = h('input', { type: 'checkbox', id: 'f-ingest', checked: !!t.add_ingest_date });
  ingest.addEventListener('change', () => { t.add_ingest_date = ingest.checked; ctx.changed(); });
  const table = h('input', { id: 'f-cat-table', value: t.catalog.table || '', autocomplete: 'off' });
  table.addEventListener('input', () => { t.catalog.table = table.value.trim(); ctx.changed(); });
  const db = h('input', { id: 'f-cat-db', value: t.catalog.database || '', placeholder: c.landing_db || '', autocomplete: 'off' });
  db.addEventListener('input', () => { if (db.value.trim()) t.catalog.database = db.value.trim(); else delete t.catalog.database; ctx.changed(); });

  drawPath();
  return h('div', {}, h('h2', {}, icon('folderOut'), 'Destino de los datos'),
    alertBox('ok', 'Los datos se escribirán en formato Parquet', ['Modo: se reemplaza la partición completa cada vez que se reingesta (sin duplicados).', path]),
    h('div', { class: 'grid' },
      field('Compresión', comp, 'snappy es la opción habitual.', 'archive'),
      field('Tabla en Athena', table, 'Nombre de la tabla del catálogo (por defecto, la tabla).', 'table'),
      field('Base de datos (opcional)', db, `Por defecto la base de landing del proyecto${c.landing_db ? `: ${c.landing_db}` : ''}.`, 'database')),
    h('label', { class: 'check', for: 'f-ingest' }, ingest, icon('calendar'), 'Agregar una columna con la fecha de ingesta'),
    h('h3', {}, icon('folder'), 'Carpeta de destino'),
    h('label', { class: 'check', for: 'f-other-prefix' }, other, icon('edit'), 'Usar un prefijo distinto al nombre de la tabla (no recomendado)'),
    field('Prefijo en el bucket landing', prefix, 'Por defecto igual a la tabla. No puede empezar con cg3/ ni solaparse con otra ingesta.', 'folder'));
}

export function validate(ctx) {
  const t = ctx.draft.target;
  const errors = [];
  const p = (t.prefix || '').replace(/^\/+|\/+$/g, '');
  if (!p || !PREFIX_RE.test(p) || p.split('/').some((s) => s === '.' || s === '..' || s === '')) errors.push('El prefijo de destino no es válido: sin «..», «//» ni caracteres especiales.');
  else if (p.split('/')[0] === 'cg3') errors.push('El prefijo «cg3/» está reservado para la plataforma.');
  if (!IDENT_RE.test((t.catalog || {}).table || '')) errors.push('El nombre de la tabla en Athena debe tener minúsculas, números y _, empezando con letra.');
  if ((t.catalog || {}).database && !IDENT_RE.test(t.catalog.database)) errors.push('El nombre de la base de datos no es válido.');
  return errors;
}
