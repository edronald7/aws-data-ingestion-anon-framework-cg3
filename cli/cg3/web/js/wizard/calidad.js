// Paso 8: calidad de datos. Las reglas se dibujan a partir de los metadatos del servidor (una sola fuente de verdad).
import { alertBox, clone, field, h } from '../dom.js';
import { icon, withIcon } from '../icons.js';

export const title = 'Calidad';
const baseType = (t) => (/^decimal\(/.test(t || '') ? 'decimal' : t);
const ruleMeta = (ctx, type) => ctx.options.quality_rules.find((r) => r.type === type);

export function render(ctx) {
  const d = ctx.draft;
  d.quality = d.quality || clone(ctx.options.defaults.quality);
  const q = d.quality;
  q.rules = q.rules || [];
  const list = h('div', { class: 'col-list' });
  const schema = d.schema || [];

  const profile = h('select', { id: 'f-profile' }, ctx.options.quality_profiles.map((o) => h('option', { value: o.value }, o.label)));
  profile.value = q.profile || 'full';
  profile.addEventListener('change', () => { q.profile = profile.value; ctx.changed(); });
  const onViol = h('select', { id: 'f-onviol' }, ctx.options.on_violation.map((o) => h('option', { value: o.value }, o.label)));
  onViol.value = q.on_violation || 'warn';
  onViol.addEventListener('change', () => { q.on_violation = onViol.value; ctx.changed(); });

  const numberInput = (rule, f) => {
    const input = h('input', { type: 'number', step: f.kind === 'int' ? 1 : 'any', min: f.min, value: rule[f.name] ?? '', 'aria-label': f.label });
    input.addEventListener('input', () => { if (input.value === '') delete rule[f.name]; else rule[f.name] = Number(input.value); ctx.changed(); });
    return input;
  };
  const columnSelect = (rule, f) => {
    const ok = schema.filter((c) => !f.columns || f.columns.includes(baseType(c.type)));
    const sel = h('select', { 'aria-label': f.label }, [h('option', { value: '' }, '(elija la columna)'), ...ok.map((c) => h('option', { value: c.name }, `${c.name} (${c.type})`))]);
    if (rule[f.name] && !ok.some((c) => c.name === rule[f.name])) sel.append(h('option', { value: rule[f.name] }, `${rule[f.name]} (no válida)`));
    sel.value = rule[f.name] || '';
    sel.addEventListener('change', () => { if (sel.value) rule[f.name] = sel.value; else delete rule[f.name]; ctx.changed(); });
    return { sel, empty: !ok.length };
  };

  function card(rule, i) {
    const meta = ruleMeta(ctx, rule.type) || { label: rule.type, help: 'Regla personalizada (se conserva tal cual).', fields: [] };
    const typeSel = h('select', { 'aria-label': 'Tipo de regla' }, ctx.options.quality_rules.map((r) => h('option', { value: r.type }, r.label)));
    typeSel.value = ruleMeta(ctx, rule.type) ? rule.type : '';
    typeSel.addEventListener('change', () => {
      const m = ruleMeta(ctx, typeSel.value);
      const keep = rule.column;
      Object.keys(rule).forEach((k) => delete rule[k]);
      Object.assign(rule, { type: m.type }, clone(m.example));
      if (keep && m.fields.some((f) => f.name === 'column')) rule.column = keep;
      draw();
    });
    const fields = meta.fields.map((f) => {
      if (f.kind === 'column') { const { sel, empty } = columnSelect(rule, f); return field(f.label + (f.required ? ' *' : ''), sel, empty ? 'No hay columnas de un tipo adecuado en el paso Columnas.' : '', 'columns'); }
      return field(f.label + (f.required ? ' *' : ''), numberInput(rule, f), '', 'hash');
    });
    const rm = h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Quitar la regla ${i + 1}`, title: 'Quitar la regla' }, icon('trash'));
    rm.addEventListener('click', () => { q.rules.splice(i, 1); draw(); });
    return h('div', { class: 'col-card' },
      h('div', { class: 'col-head' }, h('span', { class: 'col-num' }, String(i + 1)), h('span', { class: 'muted' }, meta.help), h('span', { class: 'col-tools' }, rm)),
      h('div', { class: 'col-fields' }, field('Regla', typeSel, '', 'checkCircle'), ...fields));
  }

  function draw() {
    list.replaceChildren(...q.rules.map(card));
    if (!q.rules.length) list.append(h('p', { class: 'hint' }, 'Sin reglas: solo se calculan las métricas. Agregue al menos una regla para recibir alertas cuando los datos no cumplan.'));
    ctx.changed();
  }

  const addSel = h('select', { id: 'f-add-rule', 'aria-label': 'Tipo de regla a agregar' }, ctx.options.quality_rules.map((r) => h('option', { value: r.type }, r.label)));
  const add = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('plus'), 'Agregar regla');
  add.addEventListener('click', () => { const m = ruleMeta(ctx, addSel.value); q.rules.push({ type: m.type, ...clone(m.example) }); draw(); });

  draw();
  return h('div', {}, h('h2', {}, icon('checkCircle'), 'Calidad de los datos'),
    h('div', { class: 'grid' },
      field('Métricas por columna', profile, 'Se guardan en las tablas de métricas de Athena.', 'gauge'),
      field('Si una regla no se cumple', onViol, 'Con «Detener» la partición no se publica y se reintenta según la política de reintentos.', 'alert')),
    h('h3', {}, icon('list'), 'Reglas'), list,
    h('div', { class: 'actions' }, withIcon('checkCircle', addSel), add));
}

export function validate(ctx) {
  const errors = [];
  const names = (ctx.draft.schema || []).map((c) => c.name);
  (ctx.draft.quality?.rules || []).forEach((r, i) => {
    const m = ruleMeta(ctx, r.type);
    if (!m) return;                                                 // regla desconocida: se conserva y la valida el servidor
    const at = `Regla ${i + 1} (${m.label})`;
    for (const f of m.fields) {
      const v = r[f.name];
      if (f.required && (v === undefined || v === '')) errors.push(`${at}: falta «${f.label}».`);
      if (f.kind === 'column' && v && !names.includes(v)) errors.push(`${at}: la columna «${v}» no está en el paso Columnas.`);
      if (f.kind === 'int' && v !== undefined && !Number.isInteger(v)) errors.push(`${at}: «${f.label}» debe ser un entero.`);
      if (f.min !== undefined && v !== undefined && v < f.min) errors.push(`${at}: «${f.label}» debe ser al menos ${f.min}.`);
    }
    if (m.any_of && !m.any_of.some((k) => r[k] !== undefined)) errors.push(`${at}: indique al menos uno de: ${m.any_of.map((k) => m.fields.find((f) => f.name === k).label).join(', ')}.`);
    if (r.min !== undefined && r.max !== undefined && r.min > r.max) errors.push(`${at}: el mínimo no puede ser mayor que el máximo.`);
  });
  return errors;
}
