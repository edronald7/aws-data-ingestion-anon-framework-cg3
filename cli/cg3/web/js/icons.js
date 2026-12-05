// Iconos de la interfaz: SVG propios, de línea, dibujados aquí. Sin librerías ni emojis (la CSP solo admite recursos propios, la UI
// funciona sin internet y un emoji cambia según el equipo). Son decorativos: el texto o el `aria-label` acompaña siempre, por eso van
// ocultos para los lectores de pantalla. Toman el color del texto, así que sirven en modo claro y oscuro.
const SVG = 'http://www.w3.org/2000/svg';
const circle = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;

export const ICONS = {
  // datos y estructura
  table: 'M4 5h16v14H4zM4 10h16M10 10v9',
  columns: 'M4 5h16v14H4zM9.3 5v14M14.7 5v14',
  database: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  layers: 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',
  folder: 'M3 6h6l2 2h10v11H3z',
  folderOut: 'M3 6h6l2 2h10v11H3zM9 13.5h6M13 11l2.5 2.5L13 16',
  file: 'M6 3h8l4 4v14H6zM14 3v4h4',
  upload: 'M12 15V4M8 8l4-4 4 4M4 15v5h16v-5',
  download: 'M12 4v11M8 11l4 4 4-4M4 15v5h16v-5',
  text: 'M4 6h16M4 12h16M4 18h10',
  code: 'M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16',
  type: 'M5 7V5h14v2M12 5v14M9 19h6',
  abc: 'M3 18l4-12 4 12M4.4 14h5.2M14 6v12M14 12h3a3 3 0 0 1 0 6h-3M14 6h2.5a3 3 0 0 1 0 6',
  heading: 'M4 5h16v4H4zM4 13h16M4 18h16',
  separator: 'M12 4v16M4 8h4M4 16h4M16 8h4M16 16h4',
  archive: 'M3 4h18v5H3zM5 9v11h14V9M10 13h4',
  filter: 'M3 5h18l-7 8v6l-4-2v-4z',
  search: `${circle(10.5, 10.5, 6.5)}M15.5 15.5L21 21`,
  hash: 'M9 4L7 20M17 4l-2 16M4 9h16M3 15h16',
  ruler: 'M3 16L16 3l5 5L8 21zM7.5 12.5l2 2M11 9l2 2M14.5 5.5l2 2',
  ban: `${circle(12, 12, 9)}M5.7 5.7l12.6 12.6`,
  // personas, organización y facturación
  user: `${circle(12, 8, 4)}M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7`,
  users: `${circle(9, 8, 3.5)}M2.5 20c0-3.8 2.9-6 6.5-6s6.5 2.2 6.5 6M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14.5c2.2.8 3.5 2.7 3.5 5.5`,
  tag: `M3 12V3h9l9 9-9 9zM${7.5} ${7.5}h.01`,
  coins: `${circle(9, 9, 6)}M15.5 9.3a6 6 0 1 1-6.2 6.2M9 6.5v5`,
  building: 'M5 21V3h10v18M15 9h4v12M3 21h18M8 7h4M8 11h4M8 15h4',
  shapes: `M12 3l4.5 7.5h-9zM4 14h6v6H4zM${13.5} ${17}a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0-7 0`,
  box: 'M12 3l9 4.5v9L12 21l-9-4.5v-9zM3 7.5l9 4.5 9-4.5M12 12v9',
  id: 'M3 5h18v14H3zM7 15.5c.5-1.6 4.5-1.6 5 0M14.5 9.5h4M14.5 13.5h4M9.5 8.2a1.8 1.8 0 1 0 0 3.6a1.8 1.8 0 1 0 0-3.6',
  // seguridad y anonimización
  key: `${circle(8, 15, 4.5)}M11.2 11.8L20 3M16 7l3 3M13.5 9.5l2.5 2.5`,
  lock: 'M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4M12 15v2',
  shield: 'M12 3l8 3v6c0 5-3.4 8-8 9-4.6-1-8-4-8-9V6z',
  eye: `M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z${circle(12, 12, 3)}`,
  eyeOff: 'M4 4l16 16M9.9 5.2A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3 3.9M6.1 6.6A17 17 0 0 0 2 12s3.5 7 10 7a10 10 0 0 0 4-.8M9.9 9.9a3 3 0 0 0 4.2 4.2',
  fingerprint: 'M5 5.5A9.5 9.5 0 0 1 19 5.5M3.5 14v-2a8.5 8.5 0 0 1 17 0v3M7 19.5c-.6-2-.9-4-.9-7.5a5.9 5.9 0 0 1 11.8 0v3.5c0 1.8.3 2.8.8 3.5M12 11v2.5c0 3.2.8 5.7 2.2 7.5M9.2 12a2.8 2.8 0 0 1 5.6 0v2.5M9.3 15.5c.2 2.2.8 4 1.7 5.5',
  link: 'M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1.5 1.5M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1.5-1.5',
  wand: 'M4 20L15 9M13 7l4 4M18 3v3M16.5 4.5h3M7 4v3M5.5 5.5h3M20 13v3M18.5 14.5h3',
  // ejecución, tiempo y operación
  clock: `${circle(12, 12, 9)}M12 7v5l3.5 2`,
  calendar: 'M4 5h16v16H4zM4 10h16M8 3v4M16 3v4',
  globe: `${circle(12, 12, 9)}M3 12h18M12 3c2.5 2.6 3.7 5.600 3.700 9S14.500 18.400 12 21c-2.500-2.600-3.700-5.600-3.700-9S9.500 5.600 12 3z`,
  flag: 'M5 21V4M5 4h13l-3 4.5 3 4.5H5',
  bell: 'M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 21h4',
  cpu: 'M6 6h12v12H6zM10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4',
  server: 'M4 4h16v7H4zM4 13h16v7H4zM8 7.5h.01M8 16.5h.01',
  cloud: 'M7 19a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 9.5 4.8 4.8 0 0 1 17.5 19z',
  zap: 'M13 3L5 14h6l-1 7 8-11h-6z',
  gauge: 'M4 18a9 9 0 1 1 16 0M12 15l4-5M12 15.5v.01',
  gear: `${circle(12, 12, 3.2)}M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1`,
  history: 'M3.5 12a8.5 8.5 0 1 0 2.8-6.3M4 3v4h4M12 8v4.5l3 1.8',
  list: 'M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01',
  // acciones
  check: 'M4 12.5l5 5L20 6.5',
  checkCircle: `${circle(12, 12, 9)}M7.5 12.5l3 3 6-6.5`,
  checkAll: 'M2 12.5l5 5L17 7M12 16l1.5 1.5L22 8.5',
  flask: 'M9 3h6M10 3v6l-5.5 9.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3M7.5 15h9',
  rocket: 'M5 15c-1.5 1-2 4.5-2 6 1.500 0 5-.5 6-2M9 15l-3-3c2-5 6.500-9 15-9 0 8.500-4 13-9 15zM15 9h.01',
  play: 'M7 4l13 8-13 8z',
  refresh: 'M20 11a8 8 0 0 0-14.5-3.5M4 13a8 8 0 0 0 14.5 3.500M5 3v5h5M19 21v-5h-5',
  undo: 'M8 5L3 10l5 5M3 10h11a6 6 0 0 1 0 12h-3',
  diff: 'M7 3v14M3.500 13.500L7 17l3.500-3.500M17 21V7M13.500 10.500L17 7l3.500 3.500',
  plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4',
  edit: 'M4 20v-4L16 4l4 4L8 20zM14 6l4 4',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  plus: 'M12 5v14M5 12h14',
  x: 'M6 6l12 12M18 6L6 18',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6',
  arrowUp: 'M12 19V5M6 11l6-6 6 6',
  arrowDown: 'M12 5v14M6 13l6 6 6-6',
  arrowLeft: 'M19 12H5M11 6l-6 6 6 6',
  arrowRight: 'M5 12h14M13 6l6 6-6 6',
  alert: 'M12 3l10 18H2zM12 10v5M12 18h.01',
};

// Un mismo concepto, un mismo icono en la ingesta y en la anonimización.
export const TAG_ICONS = { centro_costo: 'coins', owner: 'users', unidad: 'building', tipo: 'shapes', proyecto_global: 'globe', proyecto: 'box' };
export const ACTION_ICONS = { keep: 'eye', hash: 'fingerprint', redact: 'eyeOff', drop: 'trash' };

// Elemento <svg> del icono; `null` si no se pide o no existe (h() y replaceChildren lo omiten).
export function icon(name) {
  if (!name || !Object.hasOwn(ICONS, name)) return null;
  const svg = document.createElementNS(SVG, 'svg');
  const attrs = { class: 'ic', viewBox: '0 0 24 24', width: '16', height: '16', fill: 'none', stroke: 'currentColor', 'stroke-width': '2',
    'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false', 'data-ic': name };
  for (const [k, v] of Object.entries(attrs)) svg.setAttribute(k, v);
  const path = document.createElementNS(SVG, 'path');
  path.setAttribute('d', ICONS[name]);
  svg.append(path);
  return svg;
}

// Cambia el texto de un botón o título sin perder su icono (`textContent` lo borraría).
export function setLabel(el, name, text) {
  el.replaceChildren(...[icon(name), text].filter(Boolean));
}

// Control sin etiqueta visible (buscadores, filas de importación): el icono a su izquierda dice qué va ahí.
export function withIcon(name, control) {
  const wrap = document.createElement('span');
  wrap.className = 'ctl';
  wrap.append(...[icon(name), control].filter(Boolean));
  return wrap;
}

// Plantillas HTML estáticas: `data-icon` (nombre del icono) pone el icono al principio y `data-icon-end` al final.
export function hydrate(root) {
  for (const el of root.querySelectorAll('[data-icon], [data-icon-end]')) {
    const start = icon(el.getAttribute('data-icon'));
    const end = icon(el.getAttribute('data-icon-end'));
    if (start) el.prepend(start);
    if (end) el.append(end);
  }
}
