// Paso final: YAML generado, validación, plan, simulación y despliegue. Lo que el asistente aún no cubre se completa en el Editor YAML.
import { call } from '../api.js';
import { alertBox, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Revisión';
const DRAFT_KEY = 'cg3.draft';

export function render(ctx) {
  const status = h('div', { class: 'status', role: 'status' });
  const out = h('pre', { class: 'out' }, 'Generando el YAML…');
  const note = h('div', {});
  const done = h('div', {});
  let yamlText = '';

  const show = (r) => {
    const lines = [];
    (r.errors || []).forEach((e) => lines.push(h('div', { class: 'e' }, '✘ ERROR  ' + e)));
    (r.warnings || []).forEach((w) => lines.push(h('div', { class: 'w' }, '⚠ AVISO  ' + w)));
    if (r.text) lines.push(h('div', {}, r.text));
    if (r.error) { status.className = 'status err'; status.textContent = '✘ ' + r.error; }
    else if ((r.errors || []).length) { status.className = 'status err'; status.textContent = '✘ Con errores: corrija o complete en el Editor YAML'; }
    else { status.className = 'status ok'; status.textContent = '✔ Correcto'; }
    out.replaceChildren(...lines);
  };
  const run = async (path, extra = {}) => {
    status.className = 'status'; status.textContent = 'Procesando…';
    try { show(await call(path, { yaml: yamlText, env: ctx.conn.env, ...extra })); }
    catch (e) { show({ error: e.message }); }
  };

  const refresh = async () => {
    done.replaceChildren();
    const d = await call('/api/yaml/dump', { config: ctx.draft });
    if (d.error) { show({ error: d.error }); return; }
    yamlText = d.yaml;
    const missing = [];
    if (!(ctx.draft.schema || []).length) missing.push('las columnas (schema)');
    note.replaceChildren(missing.length
      ? alertBox('warn', 'Falta completar secciones que el asistente aún no cubre', [`Pendiente: ${missing.join(', ')}.`,
        'Pulse «Abrir en el Editor YAML» para completarlas; el borrador se conserva.'])
      : alertBox('ok', 'Secciones completas', ['Revise el YAML y valide antes de desplegar.']));
    await run('/api/validate');
    yamlPre.textContent = yamlText;
  };

  const yamlPre = h('pre', { class: 'out out--yaml' });
  const btn = (ico, label, cls, fn) => { const b = h('button', { class: `btn ${cls}`.trim(), type: 'button' }, icon(ico), label); b.addEventListener('click', fn); return b; };
  const openEditor = () => { try { sessionStorage.setItem(DRAFT_KEY, yamlText); } catch { /* sin almacenamiento */ } location.hash = '#/editor'; };
  const deploy = async () => {
    if (!confirm(`¿Subir la config a S3 y crear la tabla en Athena (ambiente ${ctx.conn.env})?`)) return;
    await run('/api/deploy', { confirm: true });
    if (status.classList.contains('ok')) {
      ctx.mode = 'editar';
      ctx.setMode('editar');
      done.replaceChildren(alertBox('ok', 'Ingesta desplegada', [`«${ctx.draft.tabla}» quedó en S3 y en Athena.`]), h('a', { class: 'btn btn--secondary', href: '#/ingestas' }, icon('list'), 'Volver a la lista'));
    }
  };

  refresh();
  return h('div', {},
    h('h2', {}, icon('rocket'), 'Revisión y despliegue'), note,
    h('div', { class: 'split' },
      h('div', {}, h('h3', {}, icon('code'), 'YAML generado'), yamlPre),
      h('div', {}, h('h3', {}, icon('list'), 'Resultado'), status, out)),
    h('div', { class: 'actions' },
      btn('checkCircle', 'Validar', 'btn--secondary', () => run('/api/validate')), btn('list', 'Plan', 'btn--secondary', () => run('/api/plan')),
      btn('flask', 'Simular deploy', 'btn--secondary', () => run('/api/deploy', { confirm: false })), btn('rocket', 'Desplegar', '', deploy),
      btn('code', 'Abrir en el Editor YAML', 'btn--secondary', openEditor)),
    done);
}
