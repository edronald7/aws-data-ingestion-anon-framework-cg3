// Vista «Editor YAML»: carga, valida, muestra el plan, simula y despliega una config. El borrador sobrevive a una sesión caducada.
import { call } from '../api.js';
import { $, h } from '../dom.js';
import * as store from '../state.js';

const DRAFT_KEY = 'cg3.draft';
const saveDraft = (v) => { try { sessionStorage.setItem(DRAFT_KEY, v); } catch { /* sin almacenamiento */ } };
const loadDraft = () => { try { return sessionStorage.getItem(DRAFT_KEY) || ''; } catch { return ''; } };

function show(root, r) {
  const status = $(root, '#status');
  const out = $(root, '#out');
  const lines = [];
  (r.errors || []).forEach((e) => lines.push(h('div', { class: 'e' }, '✘ ERROR  ' + e)));
  (r.warnings || []).forEach((w) => lines.push(h('div', { class: 'w' }, '⚠ AVISO  ' + w)));
  if (r.text) lines.push(h('div', {}, r.text));
  if (r.error) { status.className = 'status err'; status.textContent = '✘ ' + r.error; }
  else if ((r.errors || []).length) { status.className = 'status err'; status.textContent = '✘ Con errores'; }
  else { status.className = 'status ok'; status.textContent = '✔ Correcto'; }
  out.replaceChildren(...lines);
}

export async function mount(root) {
  const { conn } = store.get();
  $(root, '#env-label').textContent = conn.env;
  const yaml = $(root, '#yaml');
  yaml.value = loadDraft();
  yaml.addEventListener('input', () => saveDraft(yaml.value));

  const run = async (path, extra = {}) => {
    $(root, '#status').className = 'status';
    $(root, '#status').textContent = 'Procesando…';
    try { show(root, await call(path, { yaml: yaml.value, env: conn.env, ...extra })); }
    catch (e) { show(root, { error: e.message }); }
  };

  $(root, '#load').addEventListener('click', async () => {
    const tabla = $(root, '#tabla').value.trim();
    if (!tabla) { show(root, { error: 'Escriba el nombre de la tabla a cargar.' }); return; }
    try {
      const r = await call('/api/load', { tabla, env: conn.env });
      if (r.yaml) { yaml.value = r.yaml; saveDraft(r.yaml); }
      show(root, r);
    } catch (e) { show(root, { error: e.message }); }
  });
  $(root, '#validate').addEventListener('click', () => run('/api/validate'));
  $(root, '#plan').addEventListener('click', () => run('/api/plan'));
  $(root, '#dry').addEventListener('click', () => run('/api/deploy', { confirm: false }));
  $(root, '#deploy').addEventListener('click', () => {
    if (confirm(`¿Subir la config a S3 y crear la tabla en Athena (ambiente ${conn.env})?`)) run('/api/deploy', { confirm: true });
  });
}
