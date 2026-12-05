// Borrador de la anonimización en edición: vive en sessionStorage (sobrevive a recargar y a una sesión caducada; solo esta pestaña).
// Nunca contiene muestras de datos ni llaves: solo la config.
import { call } from '../api.js';
import { snapshot } from './steps.js';

const KEY = 'cg3.anon.draft';

export const blank = () => ({
  version: 1, nombre: '', descripcion: '', owner: '',
  tags: { centro_costo: '', owner: '', unidad: '', tipo: 'anonimizacion', proyecto_global: '', proyecto: '' },
  source: { layer: 'landing', prefix: '', partitions: [], marker: '_CG3_SUCCESS' },
  target: { prefix: '', catalog: { table: '' } },
  privacy: { key_version: 1, on_unlisted_column: 'drop', require_classification: true },
  columns: [], quality: { leak_scan: 'fail' }, alerts: { on_failure: true, on_rule_violation: true },
  compute: { worker_type: 'G.1X', max_workers: 4, timeout_min: 60 },
});

export function load() {
  try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch { return null; }
}
export function save(draft) {
  try { sessionStorage.setItem(KEY, JSON.stringify(draft)); } catch { /* sin almacenamiento */ }
}
export function start(config, existing = false) {
  // `baseline`: normalizadores de las columnas hash tal como están desplegados (para avisar si un cambio altera los tokens)
  const d = { config, existing, sugeridas: [], baseline: existing ? snapshot(config) : null };
  save(d);
  return d;
}

// Tras desplegar, lo editado pasa a ser lo desplegado.
export function markDeployed(draft) {
  draft.existing = true;
  draft.baseline = snapshot(draft.config);
  save(draft);
}

// Quita los vacíos que el formulario deja (cadenas '', listas sin elementos opcionales) para que el YAML y el schema vean lo que una persona escribiría.
export function prune(cfg) {
  const out = JSON.parse(JSON.stringify(cfg));
  for (const k of ['descripcion', 'owner']) if (!out[k]) delete out[k];
  if (out.tags) for (const k of Object.keys(out.tags)) if (out.tags[k] === '') delete out.tags[k];
  if (out.target && !out.target.prefix) delete out.target.prefix;
  if (out.source && !(out.source.partitions || []).length) delete out.source.partitions;
  for (const c of out.columns || []) {
    delete c.sugerida;                       // marca solo de la interfaz: no pertenece a la config
    for (const k of Object.keys(c)) if (c[k] === '' || c[k] == null) delete c[k];
  }
  return out;
}

export async function yamlOf(draft) {
  const r = await call('/api/anon/dump', { config: prune(draft.config) });
  if (r.error) throw new Error(r.error);
  return r.yaml;
}
