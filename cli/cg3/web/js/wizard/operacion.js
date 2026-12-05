// Paso 9: alertas, ventana de ejecución (cron) y recursos de cómputo.
import { call } from '../api.js';
import { alertBox, clone, field, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Alertas y cómputo';
const CUSTOM = '__custom__';

export function render(ctx) {
  const d = ctx.draft;
  const o = ctx.options;
  d.alerts = d.alerts || clone(o.defaults.alerts);
  d.schedule = d.schedule || clone(o.defaults.schedule);
  d.compute = d.compute || clone(o.defaults.compute);
  const { alerts: a, schedule: s, compute: c } = d;
  const check = (ico, id, obj, key, label, dflt = true) => {
    const cb = h('input', { type: 'checkbox', id, checked: obj[key] ?? dflt });
    cb.addEventListener('change', () => { obj[key] = cb.checked; ctx.changed(); });
    return h('label', { class: 'check', for: id }, cb, icon(ico), label);
  };

  // --- ventana de ejecución
  const preset = o.cron_presets.find((p) => p.cron === s.cron);
  const sel = h('select', { id: 'f-preset' }, [...o.cron_presets.map((p) => h('option', { value: p.cron }, p.label)), h('option', { value: CUSTOM }, 'Personalizado…')]);
  sel.value = preset ? preset.cron : CUSTOM;
  const cron = h('input', { id: 'f-cron', value: s.cron || '', autocomplete: 'off', placeholder: 'cron(0 6 * * ? *)', readonly: !!preset });
  const cronRes = h('div', { class: 'hint', 'aria-live': 'polite' });
  let timer = null;
  const test = () => { clearTimeout(timer); timer = setTimeout(async () => {
    const r = await call('/api/cron/check', { cron: cron.value });
    cronRes.textContent = r.ok ? '✔ Expresión válida' : `✘ ${r.error}`;
  }, 250); };
  sel.addEventListener('change', () => { cron.readOnly = sel.value !== CUSTOM; if (sel.value !== CUSTOM) cron.value = sel.value; s.cron = cron.value; ctx.changed(); test(); });
  cron.addEventListener('input', () => { s.cron = cron.value.trim(); ctx.changed(); test(); });
  const tz = h('select', { id: 'f-tz' }, o.timezones.map((z) => h('option', { value: z }, z)));
  if (s.timezone && !o.timezones.includes(s.timezone)) tz.append(h('option', { value: s.timezone }, s.timezone));
  tz.value = s.timezone || 'UTC';
  tz.addEventListener('change', () => { s.timezone = tz.value; ctx.changed(); });
  const enabledNote = h('div', {});
  const drawEnabled = () => enabledNote.replaceChildren(s.enabled === false
    ? alertBox('warn', 'La ingesta está deshabilitada', ['El Planner no la tomará solo. Podrá ejecutarla a mano con «cg3 run». Actívela cuando esté lista para producción.'])
    : h('p', { class: 'hint' }, 'Desde cada disparo del cron, el Planner (que corre cada 15 minutos) toma las particiones pendientes de esta tabla.'));
  const enabled = h('input', { type: 'checkbox', id: 'f-enabled', checked: s.enabled !== false });
  enabled.addEventListener('change', () => { s.enabled = enabled.checked; drawEnabled(); ctx.changed(); });
  drawEnabled(); test();

  // --- cómputo
  const num = (ico, id, key, label, hint, min) => {
    const i = h('input', { type: 'number', id, min, value: c[key] ?? '' });
    i.addEventListener('input', () => { if (i.value === '') delete c[key]; else c[key] = Number(i.value); ctx.changed(); });
    return field(label, i, hint, ico);
  };
  const selectOf = (id, key, options, dflt) => {
    const el = h('select', { id }, options.map((x) => h('option', { value: x.value }, x.label)));
    el.value = c[key] ?? dflt;
    el.addEventListener('change', () => { if (el.value === '' || (key === 'priority' && el.value === 'normal') || (key === 'execution_class' && el.value === 'STANDARD')) delete c[key]; else c[key] = el.value; ctx.changed(); });
    return el;
  };

  return h('div', {}, h('h2', {}, icon('bell'), 'Alertas, ventana de ejecución y cómputo'),
    h('h3', {}, icon('bell'), 'Alertas'),
    h('p', { class: 'hint' }, 'Las alertas llegan al topic SNS del proyecto (lo define la instalación).'),
    h('div', { class: 'checks-inline' }, check('alert', 'f-onfail', a, 'on_failure', 'Avisar si la ingesta falla'), check('checkCircle', 'f-onrule', a, 'on_rule_violation', 'Avisar si una regla de calidad no se cumple')),
    h('h3', {}, icon('calendar'), 'Ventana de ejecución'),
    h('label', { class: 'check', for: 'f-enabled' }, enabled, icon('play'), 'Ingesta habilitada'), enabledNote,
    h('div', { class: 'grid' }, field('¿Cuándo?', sel, 'Es la hora desde la cual el Planner puede tomar la tabla; no crea un schedule propio.', 'calendar'),
      field('Zona horaria', tz, '', 'globe'), field('Expresión cron', cron, 'Formato EventBridge: cron(min hora día-mes mes día-semana año).', 'clock')), cronRes,
    h('h3', {}, icon('cpu'), 'Cómputo'),
    h('div', { class: 'grid' },
      field('Prioridad', selectOf('f-prio', 'priority', o.priorities, 'normal'), 'Con prioridad alta y la regla de marcadores activa, se ingesta al llegar el _SUCCESS.', 'zap'),
      num('server', 'f-min', 'min_workers', 'Mínimo de workers', 'Al menos 2.', 2), num('server', 'f-max', 'max_workers', 'Máximo de workers', 'Solo aplica a ejecuciones dedicadas.', 2),
      field('Tipo de worker', selectOf('f-wtype', 'worker_type', o.worker_types, ''), 'Déjelo en automático salvo que lo necesite.', 'cpu'),
      field('Clase de ejecución', selectOf('f-class', 'execution_class', o.execution_classes, 'STANDARD'), '', 'coins'),
      num('clock', 'f-timeout', 'timeout_min', 'Tiempo máximo (minutos)', 'Opcional.', 1)),
    check('box', 'f-dedicated', c, 'dedicated_run', 'Usar siempre una ejecución propia (no agrupar con otras tablas)', false));
}

export async function validate(ctx) {
  const { schedule: s, compute: c } = ctx.draft;
  const errors = [];
  const r = await call('/api/cron/check', { cron: s.cron || '' });
  if (!r.ok) errors.push(`Ventana de ejecución: ${r.error}`);
  for (const [k, label] of [['min_workers', 'Mínimo de workers'], ['max_workers', 'Máximo de workers']]) {
    if (c[k] !== undefined && (!Number.isInteger(c[k]) || c[k] < 2)) errors.push(`${label}: entero de 2 o más.`);
  }
  if (c.min_workers !== undefined && c.max_workers !== undefined && c.min_workers > c.max_workers) errors.push('El mínimo de workers no puede superar al máximo.');
  if (c.timeout_min !== undefined && (!Number.isInteger(c.timeout_min) || c.timeout_min < 1)) errors.push('Tiempo máximo: entero de 1 o más.');
  return errors;
}
