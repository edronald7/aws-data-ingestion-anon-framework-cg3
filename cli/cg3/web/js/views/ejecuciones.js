// Vista «Ejecuciones»: estado por partición (solo S3), qué haría el trigger, lanzamiento manual y últimas corridas (Athena).
import { call } from '../api.js';
import { $, alertBox, h } from '../dom.js';
import * as store from '../state.js';
import { fmtDate, showResult, table } from '../anon/ui.js';
import { icon } from '../icons.js';

// Athena devuelve timestamps sin zona (UTC): sin la «Z» el navegador los tomaría como hora local.
const fmtUtc = (s) => (s ? fmtDate(`${String(s).replace(' ', 'T')}Z`) : '');

let root; let env;
const nombre = () => $(root, '#nombre').value;

function stateView(r, extra) {
  const e = (r.estado || [])[0];
  if (!e) return alertBox('warn', 'No hay estado para esta anonimización');
  const box = [h('p', {}, `${e.particiones} particiones hechas` + (e.ultimo ? ` · última: ${fmtDate(e.ultimo)}` : ''))];
  if (e.en_curso.length) box.push(h('h3', {}, icon('clock'), 'En curso'), table(['Partición', 'Desde', 'Minutos'], e.en_curso.map((x) => [x.partition_key, fmtDate(x.desde), x.minutos ?? '']), 'En curso'));
  if (e.reintentando.length) box.push(h('h3', {}, icon('refresh'), 'Reintentando'), table(['Partición', 'Intentos', 'Último'], e.reintentando.map((x) => [x.partition_key, x.intentos, fmtDate(x.ultimo)]), 'Reintentando'));
  if (e.detenidas.length) box.push(alertBox('err', 'Detenidas (3 intentos): revise el error y reprocese con «Forzar»', e.detenidas.map((x) => x.partition_key)));
  if ((r.configs_rechazadas || []).length) box.push(alertBox('err', 'Configs que el trigger rechaza', r.configs_rechazadas));
  if (r.pendientes) for (const [n, p] of Object.entries(r.pendientes)) box.push(h('p', {}, `${n}: ${p.pendientes} particiones pendientes (${p.estado})`));
  if (r.check_error) box.push(alertBox('warn', 'No se pudo consultar al trigger', [r.check_error]));
  return h('div', {}, box, extra);
}

async function refresh(check = false) {
  const area = $(root, '#state');
  if (!nombre()) { area.replaceChildren(alertBox('warn', 'No hay anonimizaciones desplegadas')); return; }
  area.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Leyendo el estado…'));
  const r = await call('/api/anon/status', { nombre: nombre(), env, check });
  if (r.error) { area.replaceChildren(alertBox('err', 'No se pudo leer el estado', [r.error])); return; }
  area.replaceChildren(stateView(r));
}

async function launch(dry) {
  const st = $(root, '#run-status'); const out = $(root, '#run-out');
  const pk = $(root, '#pk').value.trim();
  const force = $(root, '#force').checked;
  const scope = pk ? `la partición ${pk}` : (force ? 'TODAS las particiones (se reprocesan y se vuelve a publicar su destino en analytics)' : 'las particiones pendientes');
  const acct = store.get().conn.account;
  if (!dry && !confirm(`¿Lanzar «${nombre()}» sobre ${scope}?\nAmbiente: ${env} · cuenta ${acct}`)) return;
  st.className = 'status'; st.textContent = 'Procesando…';
  try {
    const r = await call('/api/anon/run', { nombre: nombre(), env, dry_run: dry, confirm: !dry, force, ...(pk ? { partition_key: pk } : {}) });
    showResult(st, out, r.error ? r : { text: JSON.stringify(r, null, 2) });
  } catch (e) { showResult(st, out, { error: e.message }); }
}

async function runs() {
  const area = $(root, '#runs-out');
  area.replaceChildren(h('p', {}, h('span', { class: 'spinner' }), ' Consultando Athena…'));
  const r = await call('/api/anon/status', { nombre: nombre(), env, runs: 15 });
  if (r.runs_error) return area.replaceChildren(alertBox('warn', 'No se pudo consultar Athena', [r.runs_error, 'Las tablas de métricas se crean con «cg3 anon bootstrap».']));
  const rows = r.ejecuciones || [];
  area.replaceChildren(rows.length ? table(['Fecha', 'Partición', 'Estado', 'Filas in', 'Filas out', 'Fugas', 'Error'],
    rows.map((x) => [fmtUtc(x.created_at), x.particion, x.estado, x.rows_in, x.rows_out, x.leak_findings, x.error]), 'Ejecuciones') : h('p', { class: 'hint' }, 'Sin ejecuciones en los últimos días.'));
}

export async function mount(r) {
  root = r; env = store.get().conn.env;
  $(root, '#env-label').textContent = env;
  const list = await call('/api/anon/list', { env });
  if (list.error) { $(root, '#state').replaceChildren(alertBox('err', 'No se pudo listar', [list.error])); return; }
  const sel = $(root, '#nombre');
  sel.replaceChildren(...list.anonimizaciones.map((i) => h('option', { value: i.nombre }, i.nombre)));
  let wanted = '';
  try { wanted = sessionStorage.getItem('cg3.anon.run') || ''; } catch { /* sin almacenamiento */ }
  if (wanted && list.anonimizaciones.some((i) => i.nombre === wanted)) sel.value = wanted;
  sel.addEventListener('change', () => { $(root, '#runs-out').replaceChildren(); refresh(); });
  $(root, '#refresh').addEventListener('click', () => refresh());
  $(root, '#check').addEventListener('click', () => refresh(true));
  $(root, '#dry').addEventListener('click', () => launch(true));
  $(root, '#go').addEventListener('click', () => launch(false));
  $(root, '#runs').addEventListener('click', () => runs());
  await refresh();
}
