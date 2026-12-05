// Paso 3: origen de los archivos (layout de carpetas, formatos, marcador de lote completo).
import { call } from '../api.js';
import { alertBox, clone, field, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Origen';
const CUSTOM = '__custom__';
const FORMAT_ICONS = { csv: 'table', txt: 'text', parquet: 'columns', json: 'code' };

export function render(ctx) {
  const d = ctx.draft;
  const s = d.source;
  const presets = ctx.options.layouts;
  if (!s.layout) s.layout = presets[0].layout;          // lo que se muestra seleccionado es lo que queda en el borrador
  if (!(d.partitions || []).length) d.partitions = clone(ctx.options.defaults.partitions);
  const preset = presets.find((p) => p.layout === s.layout);
  const sel = h('select', { id: 'f-layout' }, presets.map((p) => h('option', { value: p.layout }, p.label)), h('option', { value: CUSTOM }, 'Personalizado…'));
  sel.value = preset ? preset.layout : (s.layout ? CUSTOM : presets[0].layout);
  const custom = h('input', { id: 'f-layout-custom', value: preset ? '' : (s.layout || ''), placeholder: '{periodo:YYYYMMDD}/', autocomplete: 'off' });
  const example = h('input', { id: 'f-example', value: ctx.layoutExample || (preset ? preset.example : ''), placeholder: '20250601/archivo.csv.gz', autocomplete: 'off' });
  ctx.layoutExample = example.value;                  // el valor mostrado es el que se valida, aunque el usuario no lo toque
  const result = h('div', { id: 'layout-result', 'aria-live': 'polite' });
  const customWrap = h('div', {}, field('Layout personalizado', custom, 'Variables: {periodo:YYYYMMDD}, {YYYY}/{MM}/{DD}, year={YYYY}/…', 'code'));

  const apply = () => {
    const layout = sel.value === CUSTOM ? custom.value.trim() : sel.value;
    customWrap.hidden = sel.value !== CUSTOM;
    s.layout = layout;
    const p = presets.find((x) => x.layout === layout);
    if (p && sel === document.activeElement) example.value = p.example;
    if (p && !(d.partitions || []).length) d.partitions = clone(ctx.options.defaults.partitions);
    ctx.layoutExample = example.value;
    ctx.changed();
    check();
  };
  let timer = null;
  const check = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const r = await call('/api/layout/check', { layout: s.layout, example: example.value.trim(), partitions: d.partitions });
      ctx.layoutOk = !!r.ok;
      if (r.ok) {
        const vals = Object.entries(r.values || {}).map(([k, v]) => `${k} = ${v}`).join(', ');
        result.replaceChildren(alertBox('ok', 'La ruta de ejemplo calza con el layout', [`Particiones obtenidas: ${vals || '(ninguna)'}`,
          `Ruta completa en el bucket de entrada: ${s.prefix}${example.value.trim()}`]));
      } else {
        result.replaceChildren(alertBox('warn', 'La ruta de ejemplo no calza con el layout', [r.error]));
      }
    }, 250);
  };
  sel.addEventListener('change', apply);
  custom.addEventListener('input', apply);
  example.addEventListener('input', () => { ctx.layoutExample = example.value; check(); });

  const fmts = h('div', { class: 'checks-inline', role: 'group', 'aria-label': 'Formatos de origen' }, ctx.options.formats.map((f) => {
    const cb = h('input', { type: 'checkbox', id: `fmt-${f.value}`, checked: (s.formats || []).includes(f.value) });
    cb.addEventListener('change', () => {
      const set = new Set(s.formats || []);
      cb.checked ? set.add(f.value) : set.delete(f.value);
      s.formats = ctx.options.formats.map((x) => x.value).filter((v) => set.has(v));
      ctx.changed();
    });
    return h('label', { class: 'check', for: cb.id }, cb, icon(FORMAT_ICONS[f.value] || 'file'), f.label);
  }));

  const marker = h('select', { id: 'f-marker' }, ctx.options.markers.map((m) => h('option', { value: m.value }, m.label)));
  marker.value = s.ready_marker || '';
  marker.addEventListener('change', () => { if (marker.value) s.ready_marker = marker.value; else delete s.ready_marker; ctx.changed(); });
  const quiet = h('input', { id: 'f-quiet', type: 'number', min: 0, value: s.quiet_minutes ?? 15 });
  quiet.addEventListener('input', () => { s.quiet_minutes = quiet.value === '' ? '' : Number(quiet.value); ctx.changed(); });
  const glob = h('input', { id: 'f-glob', value: s.include_glob || '', placeholder: '*.csv.gz', autocomplete: 'off' });
  glob.addEventListener('input', () => { if (glob.value.trim()) s.include_glob = glob.value.trim(); else delete s.include_glob; ctx.changed(); });

  customWrap.hidden = sel.value !== CUSTOM;
  check();
  return h('div', {},
    h('h2', {}, icon('folder'), 'Origen de los archivos'),
    h('p', { class: 'hint' }, `Los archivos llegan al bucket de entrada dentro de la carpeta «${s.prefix || '<tabla>/'}».`),
    h('div', { class: 'grid' },
      field('Organización de carpetas (layout)', sel, 'Cómo se agrupan los archivos de una partición (una carpeta por periodo).', 'folder'),
      field('Ruta de ejemplo', example, 'Ruta relativa a la carpeta de la tabla; sirve para comprobar el layout.', 'file')),
    customWrap, result,
    h('h3', {}, icon('file'), 'Formatos'), fmts,
    h('div', { class: 'grid' },
      field('¿Cómo sabemos que el lote está completo?', marker, 'Con marcador, la partición se ingesta cuando existe ese archivo vacío en la carpeta.', 'flag'),
      field('Minutos sin cambios', quiet, 'Sin marcador, espera este tiempo sin archivos nuevos antes de ingestar.', 'clock'),
      field('Filtro de archivos (opcional)', glob, 'Solo se leen los archivos que calzan, p. ej. *.csv.gz.', 'filter')));
}

export async function validate(ctx) {
  const s = ctx.draft.source;
  const errors = [];
  if (!(s.layout || '').trim()) errors.push('Elija o escriba el layout de carpetas.');
  else {
    const example = (ctx.layoutExample || '').trim();
    const r = await call('/api/layout/check', { layout: s.layout, example, partitions: ctx.draft.partitions });
    if (!r.ok) errors.push(`La ruta de ejemplo no calza con el layout: ${r.error}`);
  }
  if (!(s.formats || []).length) errors.push('Marque al menos un formato de origen.');
  if (s.quiet_minutes === '' || !Number.isInteger(s.quiet_minutes) || s.quiet_minutes < 0) errors.push('Los minutos sin cambios deben ser un entero mayor o igual a 0.');
  return errors;
}
