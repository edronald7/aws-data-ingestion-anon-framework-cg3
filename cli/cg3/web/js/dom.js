// Utilidades de DOM. Todo texto dinámico se inserta con textContent (nunca innerHTML) para evitar inyección.
import { icon, setLabel } from './icons.js';

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return el;
}

// Caja de comando con botón «Copiar».
export function commandBox(command) {
  const btn = h('button', { type: 'button', 'aria-label': 'Copiar comando' }, icon('copy'), 'Copiar');
  btn.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(command); setLabel(btn, 'check', 'Copiado'); }
    catch { setLabel(btn, 'alert', 'Seleccione y copie'); }
    setTimeout(() => { setLabel(btn, 'copy', 'Copiar'); }, 1800);
  });
  return h('div', { class: 'cmd' }, h('code', {}, command), btn);
}

export const $ = (root, sel) => root.querySelector(sel);

// Campo de formulario: etiqueta (con su icono, ver icons.js) + control + ayuda. El control debe tener id.
export function field(label, control, hint = '', ico = '') {
  return h('div', { class: 'field' }, h('label', { for: control.id }, icon(ico), label), control, hint ? h('div', { class: 'hint' }, hint) : null);
}

export function alertBox(kind, title, lines = []) {
  const cls = { err: 'alert', warn: 'alert alert--warn', ok: 'alert alert--ok' }[kind];
  return h('div', { class: cls, role: kind === 'err' ? 'alert' : 'status' }, h('h3', {}, title),
    lines.length ? h('ul', {}, lines.map((l) => h('li', {}, l))) : null);
}

export const clone = (o) => JSON.parse(JSON.stringify(o));
