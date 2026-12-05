// Arranque: router por hash, barra de estado de la conexión y vigilancia de la sesión.
import { call } from './api.js';
import { h } from './dom.js';
import { hydrate, setLabel } from './icons.js';
import * as store from './state.js';

// Cada vista = views/<nombre>.html (plantilla) + js/views/<nombre>.js (comportamiento). `gated`: exige la puerta.
const ROUTES_BY_MODE = {
  ingesta: {
    conectar: { module: './views/conectar.js', gated: false },
    ingestas: { module: './views/ingestas.js', gated: true },
    asistente: { module: './views/asistente.js', gated: true },
    editor: { module: './views/editor.js', gated: true },
  },
  anon: {
    conectar: { module: './views/conectar.js', gated: false },
    anonimizaciones: { module: './views/anonimizaciones.js', gated: true },
    'anon-editor': { module: './views/anon_editor.js', gated: true },
    ejecuciones: { module: './views/ejecuciones.js', gated: true },
    claves: { module: './views/claves.js', gated: true },
  },
};
// Navegación del modo anon (el de la ingesta es la que trae index.html).
const ANON_NAV = [['conectar', 'Conexión', false, 'plug'], ['anonimizaciones', 'Anonimizaciones', true, 'shield'], ['anon-editor', 'Editor', true, 'edit'],
  ['ejecuciones', 'Ejecuciones', true, 'play'], ['claves', 'Claves', true, 'key']];
const DEFAULT_ROUTE = 'conectar';

async function detectMode() {
  try { return (await call('/api/mode')).mode === 'anon' ? 'anon' : 'ingesta'; } catch { return 'ingesta'; }
}
const mode = await detectMode();
const ROUTES = ROUTES_BY_MODE[mode];
store.set({ mode });
if (mode === 'anon') {
  document.title = 'cg3 · Anonimización';
  document.querySelector('.brand span').textContent = 'Anonimización';
  document.getElementById('nav').replaceChildren(...ANON_NAV.map(([view, label, gated]) =>
    h('a', { href: '#/' + view, 'data-view': view, 'data-gated': gated })));
  document.querySelectorAll('#nav a').forEach((a, i) => { setLabel(a, ANON_NAV[i][3], ANON_NAV[i][1]); });
} else {
  hydrate(document.getElementById('nav'));          // el menú de la ingesta es el de index.html
}
const HEARTBEAT_MS = 120_000;

const main = document.getElementById('view');
const banner = document.getElementById('banner');
const pill = document.getElementById('conn-pill');
let current = null;     // módulo de la vista montada (para su cleanup)

export function showBanner(text, linkText = '', href = '') {
  banner.replaceChildren(h('span', {}, '⚠ ' + text), linkText ? h('a', { href }, linkText) : null);
  banner.hidden = false;
}
export const hideBanner = () => { banner.hidden = true; };

function routeName() {
  const name = location.hash.replace(/^#\//, '');
  return ROUTES[name] ? name : DEFAULT_ROUTE;
}

let renderSeq = 0;      // cada render lleva su número: si el usuario navega antes de que termine, el anterior se descarta

async function render() {
  const my = ++renderSeq;
  const name = routeName();
  const route = ROUTES[name];
  if (route.gated && !store.get().ready) { location.hash = '#/' + DEFAULT_ROUTE; return; }
  if (current && current.unmount) current.unmount();
  current = null;
  try {
    const html = await (await fetch(`views/${name}.html`)).text();
    if (my !== renderSeq) return;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;                       // plantilla estática propia (no contiene datos del usuario)
    const root = document.createElement('div'); // la vista trabaja sobre su propio contenedor: una navegación rápida no le quita el DOM
    root.append(tpl.content);
    hydrate(root);
    const mod = await import(route.module);
    if (my !== renderSeq) return;
    main.replaceChildren(root);
    current = mod;
    await mod.mount(root);
  } catch (e) {
    if (my !== renderSeq) return;
    main.replaceChildren(h('div', { class: 'alert' }, h('h3', {}, 'No se pudo cargar la vista'), h('p', {}, String(e.message || e))));
  }
  if (my !== renderSeq) return;
  updateNav();
  main.focus({ preventScroll: true });
}

function updateNav() {
  const ready = store.get().ready;
  const active = routeName();
  document.querySelectorAll('#nav a').forEach((a) => {
    a.classList.toggle('active', a.dataset.view === active);
    const blocked = a.hasAttribute('data-gated') && !ready;
    if (blocked) a.setAttribute('aria-disabled', 'true'); else a.removeAttribute('aria-disabled');
  });
}

function updatePill() {
  const { ready, sessionOk, conn } = store.get();
  pill.className = 'pill';
  if (ready && sessionOk) {
    pill.classList.add('pill--ok');
    pill.textContent = `Conectado · ${conn.profile || 'entorno'} · ${conn.env}`;
  } else if (conn && !sessionOk) {
    pill.classList.add('pill--err');
    pill.textContent = 'Sesión caducada';
  } else {
    pill.textContent = 'Sin conexión';
  }
  updateNav();
}

// La puerta se cierra: se avisa y se devuelve al usuario a «Conexión» (el borrador del editor se conserva).
function closeGate(message) {
  store.set({ ready: false, sessionOk: false });
  showBanner(message, 'Volver a conectar', '#/conectar');
  if (routeName() !== DEFAULT_ROUTE) location.hash = '#/' + DEFAULT_ROUTE;
}

window.addEventListener('cg3:gate', (ev) => {
  const code = ev.detail.code;
  closeGate(code === 'no_instalado' ? (mode === 'anon' ? 'La anonimización no está instalada en este ambiente.' : 'El proyecto no está instalado en este ambiente.')
    : code === 'no_conectado' ? 'No hay conexión con AWS.'
      : code === 'ambiente_cambiado' ? 'La conexión cambió de ambiente (otra pestaña). Vuelva a conectar para continuar.' : 'La sesión de AWS caducó.');
});

async function heartbeat() {
  if (!store.get().ready || document.hidden) return;
  try {
    const r = await call('/api/status');
    if (!r.connected || !r.session_ok) closeGate('La sesión de AWS caducó. Inicie sesión de nuevo y vuelva a conectar.');
  } catch { /* sin servidor: la próxima llamada lo informará */ }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) heartbeat(); });
setInterval(heartbeat, HEARTBEAT_MS);

document.getElementById('nav').addEventListener('click', (ev) => {
  const a = ev.target.closest('a');
  if (a && a.getAttribute('aria-disabled') === 'true') {
    ev.preventDefault();
    showBanner(`Conéctese y compruebe que ${mode === 'anon' ? 'la anonimización' : 'el proyecto'} está instalad${mode === 'anon' ? 'a' : 'o'} para usar esta sección.`);
  }
});

// Si el servidor ya tiene una conexión vigente (p. ej. se recargó la página), se retoma sin volver a comprobar todo.
async function restoreSession() {
  try {
    const r = await call('/api/status', {}, true);
    if (r.connected && r.session_ok) {
      store.set({ ready: true, sessionOk: true,
        conn: { profile: r.profile, region: r.region, env: r.env, account: r.account, arn: r.arn, project: r.project } });
    }
  } catch { /* el servidor no responde: se mostrará la pantalla de conexión */ }
}

store.subscribe(updatePill);
window.addEventListener('hashchange', () => { hideBanner(); render(); });
await restoreSession();
updatePill();
render();
