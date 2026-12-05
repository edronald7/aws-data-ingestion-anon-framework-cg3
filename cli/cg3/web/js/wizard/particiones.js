// Paso 6: particiones de la tabla de destino (de dónde sale el valor que ubica cada dato).
import { call } from '../api.js';
import { alertBox, field, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Particiones';
const NAME_RE = /^[a-z][a-z0-9_]*$/;
const STD = ['YYYY', 'MM', 'DD'];
const TOKEN = /\{(\w+)(?::([^}]+))?\}/g;

export const layoutVars = (layout) => [...(layout || '').matchAll(TOKEN)].map((m) => ({ name: m[1], fmt: m[2] || '' }));

// Particiones que se deducen del layout: las variables con nombre, o «periodo» si el layout usa {YYYY}/{MM}/{DD}.
function fromLayout(layout) {
  const vars = layoutVars(layout);
  const out = vars.filter((v) => !STD.includes(v.name)).map((v) => ({ name: v.name, type: /YYYY|MM|DD/.test(v.fmt) ? 'date' : 'string', from: 'path' }));
  if (STD.every((s) => vars.some((v) => v.name === s))) out.unshift({ name: 'periodo', type: 'date', from: 'path' });
  return out;
}

export function render(ctx) {
  const d = ctx.draft;
  d.partitions = d.partitions || [];
  const list = h('div', { class: 'col-list' });
  const info = h('div', {});
  const colNames = () => (d.schema || []).map((c) => c.name);

  const draw = () => {
    list.replaceChildren(...d.partitions.map(card));
    if (!d.partitions.length) list.append(alertBox('warn', 'La tabla no tiene particiones', ['Use las particiones del layout o agregue una. Se necesita al menos una para ubicar los datos.']));
    ctx.changed();
  };

  function card(p, i) {
    const name = h('input', { value: p.name || '', 'aria-label': 'Nombre de la partición', autocomplete: 'off', placeholder: 'periodo' });
    name.addEventListener('input', () => { p.name = name.value.trim(); ctx.changed(); });
    const type = h('select', { 'aria-label': 'Tipo' }, ctx.options.partition_types.map((t) => h('option', { value: t }, t)));
    type.value = p.type || 'date';
    type.addEventListener('change', () => { p.type = type.value; draw(); });
    const from = h('select', { 'aria-label': 'Origen' }, ctx.options.partition_sources.map((s) => h('option', { value: s.value }, s.label)));
    from.value = p.from || 'path';
    from.addEventListener('change', () => { p.from = from.value; if (p.from !== 'filename') { delete p.pattern; delete p.date_format; } draw(); });

    const extra = [];
    if (p.from === 'filename') {
      const pat = h('input', { value: p.pattern || '', placeholder: '\\d{8}', autocomplete: 'off', 'aria-label': 'Patrón' });
      const sample = h('input', { value: ctx.fileExample || '', placeholder: 'ventas_20250601.csv', autocomplete: 'off', 'aria-label': 'Nombre de archivo de ejemplo' });
      const res = h('div', { class: 'hint', 'aria-live': 'polite' });
      let t = null;
      const test = () => { clearTimeout(t); t = setTimeout(async () => {
        if (!pat.value) { res.textContent = ''; return; }
        const r = await call('/api/pattern/check', { pattern: pat.value, filename: sample.value });
        res.textContent = r.ok ? `✔ Extrae «${r.value}»` : `✘ ${r.error}`;
      }, 250); };
      pat.addEventListener('input', () => { p.pattern = pat.value; ctx.changed(); test(); });
      sample.addEventListener('input', () => { ctx.fileExample = sample.value; test(); });
      extra.push(field('Patrón (expresión regular)', pat, 'Extrae el valor del nombre del archivo; p. ej. \\d{8} para 20250601.', 'filter'),
        field('Archivo de ejemplo', sample, 'Para probar el patrón.', 'file'), res);
      if (p.type === 'date') {
        const df = h('select', { 'aria-label': 'Formato de fecha' }, [{ v: '', l: '(detectar automáticamente)' }, ...['yyyyMMdd', 'yyyy-MM-dd', 'yyyyMM', 'dd/MM/yyyy'].map((x) => ({ v: x, l: x }))].map((o) => h('option', { value: o.v }, o.l)));
        df.value = p.date_format || '';
        df.addEventListener('change', () => { if (df.value) p.date_format = df.value; else delete p.date_format; ctx.changed(); });
        extra.push(field('Formato de la fecha extraída', df, '', 'calendar'));
      }
      test();
    } else if (p.from === 'column') {
      const col = h('select', { 'aria-label': 'Columna' }, [h('option', { value: '' }, '(elija la columna)'), ...colNames().map((n) => h('option', { value: n }, n))]);
      col.value = p.name || '';
      col.addEventListener('change', () => { p.name = col.value; name.value = col.value; ctx.changed(); });
      extra.push(field('Columna de los datos', col, 'La partición toma el valor de esta columna (debe existir en el paso Columnas).', 'columns'));
    }
    const rm = h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Quitar la partición ${p.name}`, title: 'Quitar la partición' }, icon('trash'));
    rm.addEventListener('click', () => { d.partitions.splice(i, 1); draw(); });
    return h('div', { class: 'col-card' },
      h('div', { class: 'col-head' }, h('span', { class: 'col-num' }, String(i + 1)), h('span', { class: 'muted' }, 'Partición'), h('span', { class: 'col-tools' }, rm)),
      h('div', { class: 'col-fields' }, field('Nombre', name, '', 'layers'), field('Tipo', type, '', 'type'), field('¿De dónde sale?', from, '', 'folderOut'), ...extra));
  }

  const add = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('plus'), 'Agregar partición');
  add.addEventListener('click', () => { d.partitions.push({ name: '', type: 'date', from: 'path' }); draw(); });
  const useLayout = h('button', { class: 'btn btn--sm', type: 'button' }, icon('folder'), 'Usar las particiones del layout');
  useLayout.addEventListener('click', () => { d.partitions = fromLayout(d.source.layout); draw(); showInfo(); });

  const showInfo = async () => {
    const paths = d.partitions.filter((p) => p.from === 'path');
    if (!paths.length || !ctx.layoutExample) { info.replaceChildren(); return; }
    const r = await call('/api/layout/check', { layout: d.source.layout, example: ctx.layoutExample, partitions: d.partitions });
    info.replaceChildren(r.ok ? alertBox('ok', 'Con la ruta de ejemplo', [`${d.source.prefix}${ctx.layoutExample} → ${Object.entries(r.values).map(([k, v]) => `${k} = ${v}`).join(', ') || '(sin valores)'}`])
      : alertBox('warn', 'La ruta de ejemplo no calza con el layout', [r.error]));
  };

  draw(); showInfo();
  return h('div', {}, h('h2', {}, icon('layers'), 'Particiones'),
    h('p', { class: 'hint' }, `El layout de origen es «${d.source.layout || '(sin definir)'}». Las particiones ubican cada dato en la tabla de destino (una carpeta por valor).`),
    h('div', { class: 'actions' }, useLayout, add), list, info);
}

export async function validate(ctx) {
  const d = ctx.draft;
  const ps = d.partitions || [];
  if (!ps.length) return ['Defina al menos una partición.'];
  const errors = [];
  const vars = layoutVars(d.source.layout).map((v) => v.name);
  const seen = new Set();
  const cols = (d.schema || []).map((c) => c.name);
  for (const [i, p] of ps.entries()) {
    const label = p.name || `partición ${i + 1}`;
    if (!NAME_RE.test(p.name || '')) errors.push(`«${label}»: nombre en minúsculas, números y _, empezando con letra.`);
    if (seen.has(p.name)) errors.push(`El nombre «${p.name}» está repetido.`);
    seen.add(p.name);
    if (p.from === 'path' && !vars.includes(p.name) && !STD.every((s) => vars.includes(s))) errors.push(`«${label}»: el layout «${d.source.layout}» no tiene la variable {${p.name}}. Use otro nombre o el botón «Usar las particiones del layout».`);
    if (p.from === 'column' && !cols.includes(p.name)) errors.push(`«${label}»: la columna no existe en el paso Columnas.`);
    if (p.from === 'filename') {
      const r = await call('/api/pattern/check', { pattern: p.pattern || '', filename: ctx.fileExample || '' });
      if (!p.pattern) errors.push(`«${label}»: indique el patrón.`);
      else if (r.error && r.error.startsWith('Patrón inválido')) errors.push(`«${label}»: ${r.error}`);
    }
  }
  return errors;
}
