// Piezas de interfaz comunes a las vistas de anonimización.
import { h } from '../dom.js';

// Resultado de una operación: errores, avisos y texto, con el mismo estilo que el editor de la ingesta.
export function showResult(statusEl, outEl, r) {
  const lines = [];
  (r.errors || []).forEach((e) => lines.push(h('div', { class: 'e' }, '✘ ERROR  ' + e)));
  (r.warnings || []).forEach((w) => lines.push(h('div', { class: 'w' }, '⚠ AVISO  ' + w)));
  if (r.text) lines.push(h('div', {}, r.text));
  if (r.ddl) lines.push(h('div', {}, '\n' + r.ddl));
  if (r.ddl_error) lines.push(h('div', { class: 'w' }, '⚠ Sin tabla de analytics: ' + r.ddl_error));
  if (r.diff) lines.push(h('div', {}, '\n' + r.diff));
  if (r.sin_cambios) lines.push(h('div', {}, 'Sin cambios respecto a lo desplegado.'));
  if (r.nuevo) lines.push(h('div', {}, 'Es una anonimización nueva (no hay versión desplegada).'));
  if (r.error) { statusEl.className = 'status err'; statusEl.textContent = '✘ ' + r.error; }
  else if ((r.errors || []).length) { statusEl.className = 'status err'; statusEl.textContent = '✘ Con errores'; }
  else { statusEl.className = 'status ok'; statusEl.textContent = '✔ Correcto'; }
  outEl.replaceChildren(...lines);
}

export function table(headers, rows, caption = '') {
  return h('div', { class: 'table-wrap' }, h('table', {}, caption ? h('caption', { class: 'sr-only' }, caption) : null,
    h('thead', {}, h('tr', {}, headers.map((x) => h('th', {}, x)))),
    h('tbody', {}, rows.map((r) => h('tr', {}, r.map((c) => h('td', {}, c == null ? '' : (c.nodeType ? c : String(c)))))))));
}

export const fmtDate = (iso) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(); };

let seq = 0;
export function select(id, options, value, onChange) {
  const el = h('select', { id: id || `c${++seq}` }, options.map(([v, label]) => h('option', { value: v }, label || v)));
  el.value = value ?? '';
  el.addEventListener('change', () => onChange(el.value));
  return el;
}

export function input(id, value, onInput, attrs = {}) {
  const el = h('input', { id: id || `c${++seq}`, autocomplete: 'off', ...attrs });
  el.value = value ?? '';
  el.addEventListener('input', () => onInput(el.value));
  return el;
}

export const asList = (text) => text.split(',').map((x) => x.trim()).filter(Boolean);

// Lee un archivo del usuario como base64 (límite del servidor: 3 MB; se envía solo el comienzo si es mayor).
export const SAMPLE_BYTES = 2 * 1024 * 1024;
export async function readSample(file) {
  const slice = file.slice(0, SAMPLE_BYTES);
  const buf = new Uint8Array(await slice.arrayBuffer());
  let bin = '';
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
  return { data: btoa(bin), filename: file.name, truncated: file.size > SAMPLE_BYTES };
}
