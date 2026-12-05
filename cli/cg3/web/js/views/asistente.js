// Vista «Asistente»: motor de pasos con Siguiente y Atrás. Cada paso vive en js/wizard/<paso>.js (render + validate).
import { call } from '../api.js';
import { $, alertBox, h } from '../dom.js';
import * as store from '../state.js';
import { STEPS } from '../wizard/plan.js';
import { icon, setLabel } from '../icons.js';

let options = null;
let optionsEnv = null;

const isImplemented = (i) => !!STEPS[i].module;
function neighbour(from, dir) {
  for (let i = from + dir; i >= 0 && i < STEPS.length; i += dir) if (isImplemented(i)) return i;
  return from;
}

export async function mount(root) {
  const wz = store.wizardRestore();
  if (!wz) { location.hash = '#/ingestas'; return; }
  if (!options || optionsEnv !== store.get().conn.env) {      // las opciones incluyen los nombres reales del ambiente
    options = await call('/api/wizard/options', { env: store.get().conn.env });
    optionsEnv = store.get().conn.env;
  }
  let catalog = store.get().catalog;
  if (!catalog) {
    catalog = await call('/api/ingestas');
    if (catalog.error) catalog = { ingestas: [], sugerencias: {}, detalle: false };
    store.set({ catalog });
  }
  const ctx = {
    draft: wz.draft, mode: wz.mode, options, catalog, conn: store.get().conn,
    existing: new Set(catalog.ingestas.map((i) => i.tabla)),
    meta: wz.meta || (wz.meta = {}),                       // estado del asistente que no va al YAML (p. ej. columnas confirmadas)
    changed: () => { store.wizardSave(); title(); $(root, '#step-errors')?.remove(); },
    setMode: (m) => { wz.mode = m; ctx.mode = m; store.wizardSave(); title(); },
  };
  if (!isImplemented(wz.step)) wz.step = 0;

  const body = $(root, '#step-body');
  const stepper = $(root, '#stepper');
  const back = $(root, '#back');
  const next = $(root, '#next');

  function title() {
    setLabel($(root, '#wz-title'), 'database', ctx.mode === 'editar' ? `Editar «${ctx.draft.tabla}»` : (ctx.draft.tabla ? `Nueva ingesta «${ctx.draft.tabla}»` : 'Nueva ingesta'));
    $(root, '#wz-sub').textContent = `Ambiente ${ctx.conn.env}. Los cambios no se aplican hasta el paso de Revisión.`;
  }

  function drawStepper() {
    stepper.replaceChildren(...STEPS.map((s, i) => {
      const cls = ['step', i === wz.step ? 'current' : '', i < wz.step && isImplemented(i) ? 'done' : '', isImplemented(i) ? '' : 'soon'].join(' ').trim();
      const mark = i < wz.step && isImplemented(i) ? '✔' : String(i + 1);
      const li = h('li', { class: cls, 'aria-current': i === wz.step ? 'step' : false }, h('span', { class: 'num', 'aria-hidden': 'true' }, mark), icon(s.icon),
        h('span', { class: 'lbl' }, s.title), isImplemented(i) ? null : h('span', { class: 'sr-only' }, ' (próximamente)'));
      if (i < wz.step && isImplemented(i)) { li.tabIndex = 0; li.addEventListener('click', () => go(i)); li.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(i); }); }
      return li;
    }));
    const soon = STEPS.filter((s) => !s.module).map((s) => s.title);
    $(root, '#soon-note').textContent = soon.length ? `Pasos en gris (${soon.join(', ')}): llegan en la próxima entrega. Por ahora se conserva lo que ya tiene la config y se completa en el Editor YAML.` : '';
  }

  function go(i) {
    wz.step = i;
    store.wizardSave();
    body.replaceChildren(STEPS[i].module.render(ctx));
    drawStepper();
    back.disabled = neighbour(i, -1) === i;
    next.hidden = neighbour(i, 1) === i;
    body.scrollIntoView({ block: 'nearest' });
  }

  back.addEventListener('click', () => go(neighbour(wz.step, -1)));
  next.addEventListener('click', async () => {
    const errors = await STEPS[wz.step].module.validate(ctx);
    $(root, '#step-errors')?.remove();
    if (errors.length) {
      const box = alertBox('err', 'Revise antes de continuar', errors);
      box.id = 'step-errors';
      body.prepend(box);
      box.scrollIntoView({ block: 'nearest' });
      return;
    }
    go(neighbour(wz.step, 1));
  });

  title();
  go(wz.step);
}
