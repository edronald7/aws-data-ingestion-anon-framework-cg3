// Paso 4: formato de los archivos de texto y muestra de datos (opcional) para detectarlo.
import { alertBox, clone, field, h } from '../dom.js';
import { analyze, clearSample, getSample, readSample, setSample } from './sample.js';
import { icon, withIcon } from '../icons.js';

export const title = 'Formato y muestra';
const TEXT = new Set(['csv', 'txt']);

const needsText = (d) => (d.source.formats || []).some((f) => TEXT.has(f)) || !(d.source.formats || []).length;
const nullsToText = (arr) => (arr || []).map((v) => (v === '' ? '""' : v)).join(', ');
const textToNulls = (t) => t.split(',').map((v) => v.trim()).map((v) => (v === '""' ? '' : v)).filter((v, i, a) => v !== '' || a.indexOf('') === i);

function select(id, options, value, extra = []) {
  const sel = h('select', { id }, [...options, ...extra].map((o) => h('option', { value: o.value }, o.label)));
  if (![...options, ...extra].some((o) => o.value === value) && value) sel.append(h('option', { value }, `${value} (actual)`));
  sel.value = value ?? '';
  return sel;
}

export function render(ctx) {
  const d = ctx.draft;
  if (!needsText(d)) {
    return h('div', {}, h('h2', {}, icon('file'), 'Formato y muestra'),
      alertBox('ok', 'No hace falta definir el formato', ['Los formatos parquet y json traen su propia estructura. Defina las columnas a mano en el paso siguiente.']));
  }
  if (!d.format) d.format = clone(ctx.options.defaults.format);
  const f = d.format;
  const status = h('div', { id: 'sample-status', 'aria-live': 'polite' });
  const preview = h('div', { class: 'table-wrap' });

  const sep = select('f-sep', ctx.options.separators, f.separator ?? ',');
  const enc = select('f-enc', ctx.options.encodings.map((e) => ({ value: e, label: e })), f.encoding || 'UTF-8');
  const header = h('input', { type: 'checkbox', id: 'f-header', checked: f.header !== false });
  const comp = select('f-comp', [{ value: 'auto', label: 'auto (según la extensión)' }, { value: 'none', label: 'ninguna' }, { value: 'gzip', label: 'gzip' }], f.compression || 'auto');
  const nulls = h('input', { id: 'f-nulls', value: nullsToText(f.null_values), autocomplete: 'off' });
  const dateOpts = ctx.options.date_formats.map((x) => ({ value: x, label: x }));
  const tsOpts = ctx.options.timestamp_formats.map((x) => ({ value: x, label: x }));
  const dateSel = select('f-date', dateOpts, f.date_format || '', [{ value: '', label: '(por defecto: yyyy-MM-dd)' }]);
  const tsSel = select('f-ts', tsOpts, f.timestamp_format || '', [{ value: '', label: '(por defecto: yyyy-MM-dd HH:mm:ss)' }]);

  const drawPreview = () => {
    const s = getSample();
    const res = s && s.result;
    if (!res) { preview.replaceChildren(); return; }
    const head = res.header_names.length ? res.header_names : res.columns.map((c) => c.name);
    preview.replaceChildren(h('table', {}, h('thead', {}, h('tr', {}, head.map((n) => h('th', {}, n)))),
      h('tbody', {}, res.preview.map((r) => h('tr', {}, head.map((_, i) => h('td', {}, r[i] ?? '')))))));
  };
  const drawStatus = (notes = []) => {
    const s = getSample();
    if (!s) { status.replaceChildren(h('p', { class: 'hint' }, 'Sin muestra. Puede completar el formato a mano.')); return; }
    const res = s.result;
    const lines = [`Archivo: ${s.filename} (${(s.size / 1024).toFixed(0)} KB${s.truncated ? ', se leyeron los primeros 3 MB' : ''})`,
      `${res.rows_sampled} filas leídas · ${res.columns.length} columnas detectadas`, ...notes];
    status.replaceChildren(alertBox(res.warnings.length ? 'warn' : 'ok', 'Muestra analizada', [...lines, ...res.warnings]));
  };

  const setSelect = (sel, value) => {
    if (value && ![...sel.options].some((o) => o.value === value)) sel.append(h('option', { value }, `${value} (detectado)`));
    sel.value = value ?? '';
  };
  const apply = (fmt) => {
    Object.assign(f, fmt);
    if (!fmt.date_format) delete f.date_format;
    if (!fmt.timestamp_format) delete f.timestamp_format;
    setSelect(sep, f.separator); setSelect(enc, f.encoding); setSelect(dateSel, f.date_format); setSelect(tsSel, f.timestamp_format);
    header.checked = f.header !== false;
    ctx.changed();
  };

  const run = async (overrides = {}, notes = []) => {
    const s = getSample();
    status.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Analizando la muestra…'));
    try {
      const res = await analyze(s, overrides);
      apply({ ...res.format, compression: f.compression || 'auto', null_values: f.null_values || res.format.null_values });
      drawStatus(notes); drawPreview();
    } catch (e) { status.replaceChildren(alertBox('err', 'No se pudo analizar la muestra', [e.message])); }
  };

  const input = h('input', { type: 'file', id: 'f-sample', accept: '.csv,.txt,.tsv,.gz,text/csv,text/plain' });
  input.addEventListener('change', async () => {
    if (!input.files.length) return;
    try {
      setSample(await readSample(input.files[0]));
      await run({}, ['Se aplicó el formato detectado; ajústelo abajo si hace falta.']);
    } catch (e) { status.replaceChildren(alertBox('err', 'No se pudo leer el archivo', [e.message])); }
  });
  const clear = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('trash'), 'Quitar la muestra');
  clear.addEventListener('click', () => { clearSample(); input.value = ''; drawStatus(); drawPreview(); });

  // Cambiar un valor con muestra cargada la vuelve a analizar con ese valor forzado.
  const reread = (extra) => { if (getSample()) run({ separator: sep.value, encoding: enc.value, header: header.checked, ...extra }); };
  sep.addEventListener('change', () => { f.separator = sep.value; ctx.changed(); reread({}); });
  enc.addEventListener('change', () => { f.encoding = enc.value; ctx.changed(); reread({}); });
  header.addEventListener('change', () => { f.header = header.checked; ctx.changed(); reread({}); });
  dateSel.addEventListener('change', () => { if (dateSel.value) f.date_format = dateSel.value; else delete f.date_format; ctx.changed(); reread({ date_format: dateSel.value }); });
  tsSel.addEventListener('change', () => { if (tsSel.value) f.timestamp_format = tsSel.value; else delete f.timestamp_format; ctx.changed(); reread({ timestamp_format: tsSel.value }); });
  comp.addEventListener('change', () => { f.compression = comp.value; ctx.changed(); });
  nulls.addEventListener('input', () => { f.null_values = textToNulls(nulls.value); ctx.changed(); });

  drawStatus(); drawPreview();
  return h('div', {},
    h('h2', {}, icon('file'), 'Formato de los archivos y muestra'),
    h('div', { class: 'card card--inner' },
      h('h3', {}, icon('upload'), 'Muestra de datos (opcional, recomendada)'),
      h('p', { class: 'hint' }, 'Suba un archivo de ejemplo (csv o txt, con o sin .gz) y se detectan el formato y las columnas. El archivo se procesa solo en su máquina: no se sube a AWS ni se guarda.'),
      h('div', { class: 'row' }, withIcon('upload', input), clear), status, preview),
    h('h3', {}, icon('gear'), 'Formato detectado o manual'),
    h('div', { class: 'grid' },
      field('Separador', sep, 'Carácter que separa las columnas.', 'separator'),
      field('Codificación', enc, 'UTF-8 salvo archivos antiguos (ISO-8859-1).', 'abc'),
      field('Compresión', comp, 'auto: se deduce de la extensión (.gz).', 'archive'),
      field('Valores nulos', nulls, 'Separados por coma; "" es el texto vacío. Ej.: "", NULL, \\N', 'ban')),
    h('label', { class: 'check', for: 'f-header' }, header, icon('heading'), 'La primera fila es la cabecera (nombres de columnas)'),
    h('div', { class: 'grid' },
      field('Formato de fecha', dateSel, 'Solo si hay columnas date.', 'calendar'),
      field('Formato de timestamp', tsSel, 'Solo si hay columnas timestamp.', 'clock')));
}

export function validate(ctx) {
  if (!needsText(ctx.draft)) return [];
  const f = ctx.draft.format || {};
  const errors = [];
  if (!f.separator) errors.push('Indique el separador de columnas.');
  if (!f.encoding) errors.push('Indique la codificación.');
  return errors;
}

