// Paso 5: columnas y tipos. Con una muestra se proponen las columnas y cada tipo debe confirmarse antes de continuar.
import { alertBox, field, h } from '../dom.js';
import { getSample, probe } from './sample.js';
import { icon } from '../icons.js';

export const title = 'Columnas';
const NAME_RE = /^[a-z_][a-z0-9_]*$/;
const BASIC = ['string', 'int', 'bigint', 'double', 'boolean', 'date', 'timestamp'];
const DECIMAL_RE = /^decimal\((\d+),(\d+)\)$/;
const KNOWN = new Set(['name', 'type', 'nullable', 'source_name']);
const TYPE_LABEL = { string: 'string (texto)', int: 'int (entero)', bigint: 'bigint (entero largo)', double: 'double (decimal aprox.)', decimal: 'decimal(p,s) (exacto)', boolean: 'boolean', date: 'date', timestamp: 'timestamp' };

const baseType = (t) => (DECIMAL_RE.test(t) ? 'decimal' : t);
const toSchema = (c) => ({ name: c.name, type: c.type, ...(c.nullable === false ? { nullable: false } : {}), ...(c.source_name ? { source_name: c.source_name } : {}), ...c.extra });

export function render(ctx) {
  const d = ctx.draft;
  const meta = ctx.meta;
  const state = h('div', { 'aria-live': 'polite' });
  const probeOut = h('div', {});
  const list = h('div', { class: 'col-list' });
  const summary = h('p', { class: 'hint' });

  let cols = (d.schema || []).map((c, i) => ({
    name: c.name, type: c.type, nullable: c.nullable !== false, source_name: c.source_name,
    extra: Object.fromEntries(Object.entries(c).filter(([k]) => !KNOWN.has(k))),
    confirmed: meta.confirmed ? !!meta.confirmed[i] : ctx.mode === 'editar',
  }));

  const inferredList = () => (getSample() && getSample().result ? getSample().result.columns : []);
  const info = (c) => inferredList().find((x) => (x.source_name || x.name) === (c.source_name || c.name));

  const sync = () => {
    d.schema = cols.map(toSchema);
    meta.confirmed = cols.map((c) => c.confirmed);
    ctx.changed();
    const pending = cols.filter((c) => !c.confirmed).length;
    summary.textContent = cols.length ? `${cols.length - pending} de ${cols.length} columnas confirmadas.` : '';
  };

  // Admitir nulos por defecto: que la muestra no tenga vacíos no garantiza que los archivos futuros tampoco.
  const fromSample = () => inferredList().map((x) => ({ name: x.name, type: x.type, nullable: true, source_name: x.source_name, extra: {}, confirmed: false }));

  const useSample = () => {
    cols = fromSample();
    sync(); draw();
  };

  const compare = () => {
    const inf = inferredList();
    if (!inf.length || !cols.length) return null;
    const inNames = inf.map((x) => x.source_name || x.name);
    const cfgNames = cols.map((c) => c.source_name || c.name);
    const lines = [];
    const extra = inNames.filter((n) => !cfgNames.includes(n));
    const missing = cfgNames.filter((n) => !inNames.includes(n));
    if (extra.length) lines.push(`Columnas de la muestra que no están definidas: ${extra.join(', ')}.`);
    if (missing.length) lines.push(`Columnas definidas que no vienen en la muestra: ${missing.join(', ')}.`);
    return lines.length ? alertBox('warn', 'La muestra y las columnas no coinciden', lines) : null;
  };

  function typeCell(c, rowWarn, onType) {
    const base = baseType(c.type);
    const sel = h('select', { 'aria-label': `Tipo de ${c.name}` }, ['string', 'int', 'bigint', 'double', 'decimal', 'boolean', 'date', 'timestamp'].map((t) => h('option', { value: t }, TYPE_LABEL[t])));
    sel.value = BASIC.includes(base) || base === 'decimal' ? base : 'string';
    const m = DECIMAL_RE.exec(c.type);
    const p = h('input', { type: 'number', min: 1, max: 38, value: m ? m[1] : 18, 'aria-label': 'Precisión', class: 'num-in' });
    const s = h('input', { type: 'number', min: 0, max: 38, value: m ? m[2] : 2, 'aria-label': 'Escala', class: 'num-in' });
    const dec = h('div', { class: 'dec', hidden: base !== 'decimal' }, icon('ruler'), ' precisión ', p, ' escala ', s);
    const setType = () => {
      c.type = sel.value === 'decimal' ? `decimal(${p.value || 0},${s.value || 0})` : sel.value;
      c.confirmed = true;                                          // cambiarlo es una decisión explícita
      dec.hidden = sel.value !== 'decimal';
      sync(); rowWarn(); onType();
    };
    sel.addEventListener('change', () => {
      if (sel.value === 'decimal') { const x = info(c); const h2 = x && x.decimal && DECIMAL_RE.exec(x.decimal); if (h2) { p.value = h2[1]; s.value = h2[2]; } }
      setType();
    });
    p.addEventListener('input', setType); s.addEventListener('input', setType);
    return h('div', {}, sel, dec);
  }

  function row(c, i) {
    const warn = h('div', { class: 'cell-warn' });
    const rowWarn = () => {
      const x = info(c);
      const b = baseType(c.type);
      let msg = '';
      if (x && b !== 'string' && !(b === 'decimal' ? x.decimal || x.compatible.includes('double') : x.compatible.includes(b))) {
        msg = `Hay valores de la muestra que no son ${b} (ej. ${x.examples.join(', ') || '—'}).`;
      } else if (x && c.nullable === false && x.nulls > 0) {
        msg = `La muestra tiene ${x.nulls} valores vacíos: no marque «sin nulos».`;
      } else if (x && b !== x.type && x.type !== 'string' && b === 'string') {
        msg = `Se detectó ${x.type}${x.decimal ? ` (o ${x.decimal})` : ''}.`;
      }
      warn.textContent = msg;
      warn.className = 'cell-warn' + (msg ? ' on' : '');
    };
    const name = h('input', { value: c.name, 'aria-label': `Nombre de la columna ${i + 1}`, autocomplete: 'off' });
    name.addEventListener('input', () => { c.name = name.value.trim(); sync(); });
    const nullable = h('input', { type: 'checkbox', checked: c.nullable !== false, 'aria-label': `Admite nulos: ${c.name}` });
    nullable.addEventListener('change', () => { c.nullable = nullable.checked; sync(); rowWarn(); });
    const conf = h('input', { type: 'checkbox', checked: c.confirmed, 'aria-label': `Confirmar el tipo de ${c.name}` });
    conf.addEventListener('change', () => { c.confirmed = conf.checked; sync(); });
    const tc = typeCell(c, rowWarn, () => { conf.checked = true; tr.classList.remove('unconfirmed'); });
    const x = info(c);
    const move = (dir) => { const j = i + dir; if (j < 0 || j >= cols.length) return; [cols[i], cols[j]] = [cols[j], cols[i]]; sync(); draw(); };
    const bt = (ico, aria, fn, dis) => { const b = h('button', { class: 'icon-btn', type: 'button', 'aria-label': aria, title: aria, disabled: dis }, icon(ico)); b.addEventListener('click', fn); return b; };
    rowWarn();
    const tr = h('div', { class: 'col-card' + (c.confirmed ? '' : ' unconfirmed') },
      h('div', { class: 'col-head' }, h('span', { class: 'col-num' }, String(i + 1)),
        h('span', { class: 'muted' }, c.source_name ? `En el archivo: «${c.source_name}»` : 'Columna manual'),
        h('span', { class: 'col-tools' }, bt('arrowUp', 'Subir', () => move(-1), i === 0), bt('arrowDown', 'Bajar', () => move(1), i === cols.length - 1),
          bt('trash', `Eliminar ${c.name}`, () => { cols.splice(i, 1); sync(); draw(); }, false))),
      h('div', { class: 'col-fields' },
        h('div', {}, h('label', {}, icon('columns'), 'Nombre'), name),
        h('div', {}, h('label', {}, icon('type'), 'Tipo'), tc),
        h('div', {}, h('label', { class: 'check' }, nullable, icon('ban'), 'Admite nulos'),
          x && x.nulls === 0 ? h('div', { class: 'hint' }, 'La muestra no tiene vacíos.') : (x ? h('div', { class: 'hint' }, `${x.nulls} vacíos en la muestra.`) : null)),
        h('div', {}, h('label', {}, icon('list'), 'Ejemplos'), h('div', { class: 'muted ex' }, x && x.examples.length ? x.examples.join(' · ') : '—')),
        h('div', {}, h('label', { class: 'check' }, conf, icon('checkCircle'), 'Tipo confirmado'), warn)));
    conf.addEventListener('change', () => tr.classList.toggle('unconfirmed', !conf.checked));
    return tr;
  }

  function draw() {
    list.replaceChildren(...cols.map(row));
    state.replaceChildren();
    const inf = inferredList();
    if (!cols.length) state.append(alertBox('warn', 'Todavía no hay columnas', [inf.length ? 'Use las columnas de la muestra o agréguelas a mano.' : 'Suba una muestra en el paso anterior o agregue las columnas a mano.']));
    const cmp = compare();
    if (cmp) state.append(cmp);
    sync();
  }

  const btn = (ico, label, cls, fn) => { const b = h('button', { class: `btn ${cls}`, type: 'button' }, icon(ico), label); b.addEventListener('click', fn); return b; };
  const actions = h('div', { class: 'actions' });
  if (inferredList().length) actions.append(btn('download', cols.length ? 'Reemplazar con las columnas de la muestra' : 'Usar las columnas de la muestra', cols.length ? 'btn--secondary btn--sm' : 'btn--sm', () => {
    if (!cols.length || confirm('Se reemplazarán las columnas actuales por las de la muestra. ¿Continuar?')) useSample();
  }));
  actions.append(
    btn('plus', 'Agregar columna', 'btn--secondary btn--sm', () => { cols.push({ name: '', type: 'string', nullable: true, extra: {}, confirmed: true }); sync(); draw(); }),
    btn('checkAll', 'Confirmar todas', 'btn--secondary btn--sm', () => { cols.forEach((c) => { c.confirmed = true; }); sync(); draw(); }));
  if (getSample()) {
    actions.append(btn('flask', 'Probar con la muestra', 'btn--secondary btn--sm', async () => {
      if (!d.schema.length) return;
      probeOut.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Validando la muestra…'));
      try {
        const r = await probe(ctx);
        if (r.error) throw new Error(r.error);
        probeOut.replaceChildren(r.errors.length ? alertBox('err', `La muestra no cumple (${r.rows} filas leídas)`, r.errors)
          : alertBox(r.warnings.length ? 'warn' : 'ok', `La muestra cumple las columnas (${r.rows} filas leídas)`, r.warnings));
      } catch (e) { probeOut.replaceChildren(alertBox('err', 'No se pudo probar', [e.message])); }
    }));
  }

  if (!cols.length && inferredList().length) cols = fromSample();
  const drift = h('select', { id: 'f-drift' }, ctx.options.schema_drift.map((o) => h('option', { value: o.value }, o.label)));
  drift.value = d.schema_drift || 'fail';
  drift.addEventListener('change', () => { if (drift.value === 'fail') delete d.schema_drift; else d.schema_drift = drift.value; ctx.changed(); });
  const node = h('div', {}, h('h2', {}, icon('columns'), 'Columnas y tipos'),
    h('p', { class: 'hint' }, 'Revise el tipo de cada columna y márquela como confirmada. Si cambia el tipo se considera confirmado. Los nombres van en minúsculas, sin espacios.'),
    state, actions, list, summary, probeOut,
    h('h3', {}, icon('diff'), 'Si las columnas de los archivos cambian'), field('Cambio de esquema', drift, 'Qué hacer cuando un archivo trae columnas distintas a las definidas aquí.', 'diff'));
  draw();
  return node;
}

export function validate(ctx) {
  const cols = ctx.draft.schema || [];
  const errors = [];
  if (!cols.length) return ['Defina al menos una columna.'];
  const seen = new Set();
  cols.forEach((c, i) => {
    const label = c.name || `columna ${i + 1}`;
    if (!c.name) errors.push(`La columna ${i + 1} no tiene nombre.`);
    else if (!NAME_RE.test(c.name)) errors.push(`«${c.name}»: use minúsculas, números y _, sin empezar con número.`);
    if (c.name && seen.has(c.name)) errors.push(`El nombre «${c.name}» está repetido.`);
    seen.add(c.name);
    const m = DECIMAL_RE.exec(c.type);
    if (!BASIC.includes(c.type) && !m) errors.push(`«${label}»: tipo no válido (${c.type}).`);
    if (m && !(Number(m[1]) >= 1 && Number(m[1]) <= 38 && Number(m[2]) <= Number(m[1]))) errors.push(`«${label}»: en decimal(p,s) debe cumplirse 1 ≤ s ≤ p ≤ 38 (s puede ser 0).`);
  });
  const pending = (ctx.meta.confirmed || []).filter((x) => !x).length;
  if (pending) errors.push(`Confirme el tipo de las ${pending} columnas pendientes (revise cada fila o use «Confirmar todas» al terminar).`);
  return errors;
}
