// Vista «Conexión»: perfil, región y ambiente → sesión activa → proyecto instalado. Sin esto no se puede continuar.
import { call } from '../api.js';
import { $, commandBox, h } from '../dom.js';
import { hideBanner } from '../app.js';
import * as store from '../state.js';
import { icon, setLabel } from '../icons.js';

const ICON = { ok: '✔', err: '✘', skip: '–', run: null };
let profiles = [];
const installedLabel = (env) => (store.get().mode === 'anon' ? `Anonimización instalada en «${env}»` : `Proyecto instalado en «${env}»`);

function checkRow(status, title, detail = '') {
  const ico = h('span', { class: 'ico', 'aria-hidden': 'true' }, ICON[status]);
  if (status === 'run') ico.append(h('span', { class: 'spinner' }));
  const sr = { ok: 'Correcto: ', err: 'Falló: ', skip: 'Omitido: ', run: 'Comprobando: ' }[status];
  return h('li', { class: status }, ico,
    h('div', {}, h('div', { class: 't' }, h('span', { class: 'sr-only' }, sr), title), detail ? h('div', { class: 'd' }, detail) : null));
}

function renderChecks(root, rows) {
  const ul = $(root, '#checks');
  ul.hidden = false;
  ul.replaceChildren(...rows.map((r) => checkRow(r.status, r.title, r.detail)));
}

function problemBox(r) {
  const p = r.problem;
  const kids = [h('h3', {}, p.title)];
  if (p.detail) kids.push(h('p', {}, p.detail));
  if (p.command) kids.push(h('div', { class: 'cmd-title' }, 'Ejecute en una terminal:'), commandBox(p.command));
  if (p.code === 'no_instalado' && r.install) {
    const missing = r.install.missing || [];
    if (missing.length) {
      kids.push(h('p', { class: 'small' }, 'Falta o está incompleto:'),
        h('ul', {}, missing.slice(0, 12).map((m) => h('li', {}, `${m.label}${m.detail ? ' — ' + m.detail : ''}`)),
          missing.length > 12 ? h('li', {}, `… y ${missing.length - 12} más`) : null));
    }
    for (const hint of r.install.hints || []) kids.push(h('div', { class: 'cmd-title' }, hint.title), commandBox(hint.command));
    kids.push(h('p', { class: 'small' }, 'Cuando termine la instalación, pulse «Conectar y comprobar» de nuevo.'));
  }
  const retry = h('button', { class: 'btn btn--secondary btn--sm', type: 'button' }, icon('refresh'), 'Reintentar');
  retry.addEventListener('click', () => $(document, '#connect-form').requestSubmit());
  kids.push(h('div', { class: 'actions' }, retry));
  return h('div', { class: 'alert' + (p.code === 'no_instalado' ? ' alert--warn' : '') }, kids);
}

function summarize(r) {
  const rows = [];
  rows.push({ status: r.project ? 'ok' : 'err', title: 'Proyecto definido',
    detail: r.project ? `${r.project}` : (r.problem && r.stage === 'proyecto' ? r.problem.title : '') });
  if (r.stage === 'proyecto') {
    rows.push({ status: 'skip', title: 'Sesión de AWS activa' }, { status: 'skip', title: installedLabel(r.env) });
    return rows;
  }
  const s = r.session;
  rows.push(s ? { status: 'ok', title: 'Sesión de AWS activa', detail: `${s.arn} · cuenta ${s.account} · ${s.region}` }
    : { status: 'err', title: 'Sesión de AWS activa', detail: r.problem ? r.problem.title : '' });
  const title = installedLabel(r.env);
  if (!s) rows.push({ status: 'skip', title });
  else if (r.install) rows.push({ status: r.install.installed ? 'ok' : 'err', title,
    detail: r.install.installed ? `Stack ${r.install.stack_status}` : (r.install.partial ? 'Instalación parcial' : 'No instalado') });
  else rows.push({ status: 'err', title, detail: r.problem ? r.problem.title : '' });
  return rows;
}

function fillSelects(root, data) {
  profiles = data.profiles;
  const sel = $(root, '#profile');
  sel.replaceChildren(...profiles.map((p) => h('option', { value: p.name }, p.name + (p.sso ? ' (SSO)' : ''))),
    h('option', { value: '' }, '(credenciales del entorno / cadena por defecto)'));
  $(root, '#regions').replaceChildren(...data.regions.map((r) => h('option', { value: r })));
  $(root, '#env').replaceChildren(...data.envs.map((e) => h('option', { value: e }, e)));
  $(root, '#project').value = data.project || '';
  if (!data.project) $(root, '#project-hint').textContent = 'Falta `project`: cree cg3.toml (copie cg3.toml.example) o inicie cg3 ui con --project.';
  if (!profiles.length) $(root, '#profile-hint').textContent = 'No hay perfiles en ~/.aws. Cree uno con «aws configure» o «aws configure sso».';
}

function applyPrefs(root, data) {
  const prefs = store.loadPrefs();
  const names = new Set(profiles.map((p) => p.name));
  const profile = prefs.profile !== undefined && (prefs.profile === '' || names.has(prefs.profile)) ? prefs.profile : data.default_profile;
  $(root, '#profile').value = profile;
  const byName = Object.fromEntries(profiles.map((p) => [p.name, p]));
  $(root, '#region').value = prefs.region || (byName[profile] && byName[profile].region) || data.default_region || '';
  $(root, '#env').value = data.envs.includes(prefs.env) ? prefs.env : data.envs[0];
}

export async function mount(root) {
  const data = await call('/api/profiles');
  if (data.error) throw new Error(data.error);
  fillSelects(root, data);
  $(root, '#continue-btn').setAttribute('href', store.homeRoute());
  applyPrefs(root, data);

  const profileEl = $(root, '#profile');
  const regionEl = $(root, '#region');
  profileEl.addEventListener('change', () => {              // al cambiar de perfil se propone su región
    const p = profiles.find((x) => x.name === profileEl.value);
    if (p && p.region) regionEl.value = p.region;
    $(root, '#continue-btn').hidden = true;
  });

  const { ready, conn } = store.get();
  if (ready && conn) {                                      // volver a esta pestaña con la conexión vigente
    renderChecks(root, [
      { status: 'ok', title: 'Proyecto definido', detail: conn.project },
      { status: 'ok', title: 'Sesión de AWS activa', detail: `${conn.arn} · cuenta ${conn.account} · ${conn.region}` },
      { status: 'ok', title: installedLabel(conn.env) },
    ]);
    $(root, '#continue-btn').hidden = false;
  }

  $(root, '#connect-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = $(root, '#connect-btn');
    const body = { profile: profileEl.value, region: regionEl.value.trim(), env: $(root, '#env').value };
    btn.disabled = true;
    setLabel(btn, 'refresh', 'Comprobando…');
    $(root, '#problem').replaceChildren();
    $(root, '#continue-btn').hidden = true;
    renderChecks(root, [{ status: 'run', title: 'Comprobando la conexión y la instalación…' }]);
    store.set({ ready: false, sessionOk: false, conn: null });
    try {
      const r = await call('/api/connect', body);
      if (r.error) throw new Error(r.error);
      renderChecks(root, summarize(r));
      if (r.ok) {
        store.savePrefs(body);
        store.set({ ready: true, sessionOk: true, conn: { ...body, account: r.session.account, arn: r.session.arn, project: r.project } });
        hideBanner();
        $(root, '#problem').replaceChildren(h('div', { class: 'alert alert--ok' },
          h('h3', {}, 'Todo listo'), h('p', {}, 'La sesión está activa y el proyecto está instalado. Ya puede continuar.')));
        $(root, '#continue-btn').hidden = false;
        $(root, '#continue-btn').focus();
      } else {
        $(root, '#problem').replaceChildren(problemBox(r));
      }
    } catch (e) {
      renderChecks(root, []);
      $(root, '#problem').replaceChildren(h('div', { class: 'alert' }, h('h3', {}, 'No se pudo completar la comprobación'), h('p', {}, e.message)));
    } finally {
      btn.disabled = false;
      setLabel(btn, 'plug', 'Conectar y comprobar');
    }
  });
}
