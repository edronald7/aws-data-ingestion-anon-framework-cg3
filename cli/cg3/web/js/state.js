// Estado compartido mínimo. `ready` = sesión activa + proyecto instalado (la «puerta» de docs/12).
const state = { mode: 'ingesta', ready: false, sessionOk: false, conn: null, wizard: null, catalog: null };
const subscribers = new Set();

export const get = () => state;
export const homeRoute = () => (state.mode === 'anon' ? '#/anonimizaciones' : '#/ingestas');
export function set(patch) { Object.assign(state, patch); subscribers.forEach((f) => f(state)); }
export function subscribe(fn) { subscribers.add(fn); return () => subscribers.delete(fn); }

// Preferencias por usuario (perfil, región y ambiente usados la última vez). Puede fallar en navegación privada.
export function loadPrefs() {
  try { return JSON.parse(localStorage.getItem('cg3.prefs') || '{}'); } catch { return {}; }
}
export function savePrefs(prefs) {
  try { localStorage.setItem('cg3.prefs', JSON.stringify(prefs)); } catch { /* sin almacenamiento: se ignora */ }
}

// Borrador del asistente: sobrevive a recargar la página y a una sesión caducada (sessionStorage, solo esta pestaña).
const WZ_KEY = 'cg3.wizard';
export function wizardStart(mode, draft) {
  const wizard = { mode, draft, step: 0 };
  set({ wizard });
  wizardSave();
}
export function wizardSave() {
  try { sessionStorage.setItem(WZ_KEY, JSON.stringify(state.wizard)); } catch { /* sin almacenamiento */ }
}
export function wizardRestore() {
  if (state.wizard) return state.wizard;
  try { state.wizard = JSON.parse(sessionStorage.getItem(WZ_KEY) || 'null'); } catch { state.wizard = null; }
  return state.wizard;
}
