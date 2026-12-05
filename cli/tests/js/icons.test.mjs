// Iconos de la interfaz: cada etiqueta, botón, casilla, pestaña y entrada de menú lleva el suyo, y ningún nombre usado falta.
// Las pantallas se dibujan con un DOM mínimo (sin navegador). Ejecutar: node --test cli/tests/js/*.test.mjs
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { describe, test } from 'node:test';

// ---- DOM mínimo: lo justo para h(), las vistas y buscar en el árbol
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.nodeType = 1; this.childNodes = []; this.attrs = new Map(); this.listeners = {}; this.files = []; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  removeAttribute(k) { this.attrs.delete(k); }
  get id() { return this.getAttribute('id') || ''; }
  set id(v) { this.setAttribute('id', v); }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', v); }
  get classList() {
    const set = () => new Set(this.className.split(' ').filter(Boolean));
    const put = (s) => { this.className = [...s].join(' '); };
    return { contains: (c) => set().has(c), add: (c) => put(set().add(c)), remove: (c) => { const s = set(); s.delete(c); put(s); },
      toggle: (c, on) => { const s = set(); (on ?? !s.has(c)) ? s.add(c) : s.delete(c); put(s); } };
  }
  get dataset() { return Object.fromEntries([...this.attrs].filter(([k]) => k.startsWith('data-')).map(([k, v]) => [k.slice(5), v])); }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tagName === 'SELECT') return this.options[0]?.getAttribute('value') ?? '';
    return this.getAttribute('value') ?? '';
  }
  set value(v) { this._value = v == null ? '' : String(v); }
  get checked() { return this._checked ?? this.hasAttribute('checked'); }
  set checked(v) { this._checked = !!v; }
  get options() { return this.all().filter((e) => e.tagName === 'OPTION'); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { this.childNodes = [text(v)]; }
  adopt(items) { return items.map((c) => (typeof c === 'string' ? text(c) : c)); }
  append(...items) { this.childNodes.push(...this.adopt(items)); }
  prepend(...items) { this.childNodes.unshift(...this.adopt(items)); }
  replaceChildren(...items) { this.childNodes = this.adopt(items); }
  remove() {}
  focus() {}
  scrollIntoView() {}
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  async fire(type) { for (const fn of this.listeners[type] || []) await fn({ preventDefault() {}, target: this }); }
  all() { return this.childNodes.filter((c) => c.nodeType === 1).flatMap((c) => [c, ...c.all()]); }
  matches(sel) {
    if (sel.startsWith('#')) return this.id === sel.slice(1);
    if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
    if (sel.startsWith('[')) return this.hasAttribute(sel.slice(1, -1));
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(selector) {
    const found = selector.split(',').flatMap((s) => s.trim().split(/\s+/).reduce((scope, part) => scope.flatMap((e) => e.all().filter((x) => x.matches(part))), [this]));
    return [...new Set(found)];
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
const text = (v) => ({ nodeType: 3, textContent: String(v) });

const body = new El('body');
globalThis.window = { dispatchEvent: () => true };
globalThis.document = {
  createElement: (t) => new El(t),
  createElementNS: (_, t) => new El(t),
  createTextNode: text,
  querySelector: (s) => (s.startsWith('meta') ? { content: 'tok' } : body.querySelector(s)),
  querySelectorAll: (s) => body.querySelectorAll(s),
};
const store = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; };
globalThis.sessionStorage = store();
globalThis.localStorage = store();

const TEMPLATE = { alias: 'dni_pe', pais: 'PE', tipo: 'documento', descripcion: 'DNI', vigente: 2,
  versiones: { 1: { steps: ['digits'], ejemplos: [['1', '1']] }, 2: { steps: ['digits'], ejemplos: [] } } };
globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => {
  if (url.endsWith('/templates')) return { plantillas: [TEMPLATE] };
  if (url.endsWith('/anon/list')) return { detalle: true, anonimizaciones: [{ nombre: 'clientes', columnas: 1 }] };
  if (url === '/api/ingestas') return { detalle: true, ingestas: [{ tabla: 'ventas' }] };
  if (url.endsWith('/anon/status')) return { estado: [{ particiones: 1, en_curso: [{ partition_key: 'p=1' }], reintentando: [{ partition_key: 'p=2' }], detenidas: ['p=3'] }] };
  if (url.endsWith('/keys/status')) return { versiones: [{ version: 1, lectura_restringida: true }], usos: [{ nombre: 'clientes', key_version: 1, existe: true }], prefijo: 'x/' };
  if (url.endsWith('/ingestas')) return { ingestas: [] };
  if (url.endsWith('/yaml') || url.endsWith('/dump')) return { yaml: 'version: 1\n' };
  return { ok: true, values: {}, errors: [], warnings: [] };
} });
const settle = () => new Promise((r) => setTimeout(r, 320));        // las comprobaciones diferidas de las vistas usan 250 ms

const WEB = new URL('../../cg3/web/', import.meta.url);
const load = (p) => import(new URL(`js/${p}`, WEB));
const icons = await load('icons.js');
const dom = await load('dom.js');
const state = await load('state.js');
const draft = await load('anon/draft.js');
const { STEPS } = await load('wizard/plan.js');
const editor = await load('views/anon_editor.js');

const hasIcon = (el) => el.all().some((x) => x.tagName === 'SVG');
const describeEl = (e) => `<${e.tagName.toLowerCase()} ${[...e.attrs].map(([k, v]) => `${k}="${v}"`).join(' ')}> «${e.textContent.trim()}»`;

// Todo lo que el usuario lee o pulsa en un formulario. Devuelve cuántos elementos revisó.
function assertIcons(root, where) {
  const targets = root.all().filter((e) => ['LABEL', 'BUTTON', 'H2', 'H3', 'SUMMARY'].includes(e.tagName)
    || (e.tagName === 'A' && e.classList.contains('btn')));
  const bare = targets.filter((e) => !hasIcon(e));
  // los títulos de los avisos (alertBox) no son elementos de formulario
  const alerts = new Set(root.all().filter((e) => e.classList.contains('alert')).flatMap((e) => e.childNodes.filter((c) => c.tagName === 'H3')));
  assert.deepEqual(bare.filter((e) => !alerts.has(e)).map(describeEl), [], `${where}: elementos sin icono`);
  return targets.length;
}

describe('icons.js', () => {
  test('icon() entrega un svg decorativo y null si no se pide o no existe', () => {
    const svg = icons.icon('key');
    assert.equal(svg.getAttribute('aria-hidden'), 'true');
    assert.equal(svg.getAttribute('stroke'), 'currentColor');
    assert.equal(svg.getAttribute('style'), null);                          // la CSP no admite estilos en línea
    assert.equal(icons.icon(''), null);
    assert.equal(icons.icon('no-existe'), null);
    assert.equal(icons.icon('constructor'), null);
  });

  test('setLabel conserva el icono y withIcon envuelve el control', () => {
    const b = dom.h('button', {}, 'x');
    icons.setLabel(b, 'edit', 'Editar');
    assert.equal(b.textContent, 'Editar');
    assert.ok(hasIcon(b));
    const wrap = icons.withIcon('search', dom.h('input', { id: 'q' }));
    assert.deepEqual(wrap.childNodes.map((c) => c.tagName), ['SVG', 'INPUT']);
  });

  test('field pone el icono dentro de la etiqueta', () => {
    const f = dom.field('Owner', dom.h('input', { id: 'o' }), 'ayuda', 'users');
    const label = f.querySelector('label');
    assert.ok(hasIcon(label));
    assert.equal(label.textContent, 'Owner');
  });

  test('todo nombre de icono escrito en el código o en el HTML existe', () => {
    const files = ['index.html', ...['views', 'js', 'js/anon', 'js/views', 'js/wizard'].flatMap((d) => readdirSync(new URL(`${d}/`, WEB))
      .filter((f) => /\.(js|html)$/.test(f)).map((f) => `${d}/${f}`))];
    const used = new Set([...Object.values(icons.TAG_ICONS), ...Object.values(icons.ACTION_ICONS), ...STEPS.map((s) => s.icon)]);
    for (const f of files) {
      const src = readFileSync(new URL(f, WEB), 'utf8');
      for (const m of src.matchAll(/(?:\bicon\(|withIcon\(|data-icon(?:-end)?=)['"](\w+)['"]/g)) used.add(m[1]);
    }
    assert.ok(used.size > 50, `solo ${used.size} nombres encontrados`);
    assert.deepEqual([...used].filter((n) => !Object.hasOwn(icons.ICONS, n)), []);
  });
});

describe('plantillas HTML', () => {
  const views = readdirSync(new URL('views/', WEB)).map((f) => `views/${f}`);

  test('cada etiqueta, botón y título de las vistas tiene su icono', () => {
    let n = 0;
    for (const f of views) {
      const src = readFileSync(new URL(f, WEB), 'utf8');
      for (const m of src.matchAll(/<(h1|h2|label|button|a class="btn[^"]*")(\s[^>]*)?>([\s\S]*?)<\/(?:h1|h2|label|button|a)>/g)) {
        if (m[2]?.includes('id="wz-title"') || m[1] === 'h1' && m[2]?.includes('wz-title')) continue;      // lo pone el asistente con setLabel
        assert.match(m[0], /data-icon/, `${f}: ${m[0].slice(0, 90)}`);
        n += 1;
      }
    }
    assert.ok(n >= 35, `solo ${n} elementos revisados`);
  });

  test('el menú de la ingesta tiene icono en cada entrada', () => {
    const src = readFileSync(new URL('index.html', WEB), 'utf8');
    const links = [...src.matchAll(/<a [^>]*data-view=[^>]*>/g)].map((m) => m[0]);
    assert.equal(links.length, 3);
    for (const a of links) assert.match(a, /data-icon=/);
  });
});

const OPTIONS = {
  layouts: [{ layout: '{periodo:YYYYMMDD}/', label: 'diario', example: '20250601/a.csv' }],
  formats: ['csv', 'txt', 'parquet', 'json'].map((v) => ({ value: v, label: v })),
  markers: [{ value: '', label: 'sin marcador' }],
  defaults: { partitions: [{ name: 'periodo', type: 'date', from: 'path' }], format: {}, quality: { rules: [] }, alerts: {}, schedule: {}, compute: {} },
  separators: [{ value: ',', label: ',' }], encodings: ['UTF-8'], date_formats: ['yyyyMMdd'], timestamp_formats: ['yyyyMMdd HHmm'],
  schema_drift: [{ value: 'fail', label: 'fallar' }], partition_types: ['date'], partition_sources: ['path', 'filename', 'column'].map((v) => ({ value: v, label: v })),
  compressions: [{ value: 'snappy', label: 'snappy' }], context: {}, quality_profiles: [{ value: 'full', label: 'full' }], on_violation: [{ value: 'warn', label: 'avisar' }],
  quality_rules: [{ type: 'min_rows', label: 'Filas mínimas', help: '', example: { min: 1 },
    fields: [{ name: 'column', kind: 'column', label: 'Columna' }, { name: 'min', kind: 'int', label: 'Mínimo' }] }],
  cron_presets: [{ cron: 'cron(0 6 * * ? *)', label: 'diario' }], timezones: ['UTC'], priorities: [{ value: 'normal', label: 'normal' }],
  worker_types: [{ value: '', label: 'auto' }], execution_classes: [{ value: 'STANDARD', label: 'estándar' }],
  tags: Object.keys({ centro_costo: 1, owner: 1, unidad: 1, tipo: 1, proyecto_global: 1, proyecto: 1 }).map((name) => ({ name, label: name, help: '', example: '' })),
};

describe('asistente de ingesta', () => {
  const ctx = () => ({
    draft: { tabla: 'ventas', tags: {}, source: { prefix: 'ventas/', formats: ['csv'] }, target: { prefix: 'ventas/' },
      schema: [{ name: 'monto', type: 'decimal(10,2)' }, { name: 'canal', type: 'string' }],
      partitions: [{ name: 'periodo', type: 'date', from: 'path' }, { name: 'f', type: 'date', from: 'filename' }, { name: 'canal', type: 'string', from: 'column' }],
      quality: { rules: [{ type: 'min_rows', min: 1 }] } },
    mode: 'nueva', options: OPTIONS, catalog: { ingestas: [] }, meta: {}, conn: { env: 'dev' }, changed() {}, setMode() {},
  });

  for (const step of STEPS) {
    test(`paso ${step.id}: todo con icono`, async () => {
      assert.ok(icons.ICONS[step.icon], `el paso ${step.id} no tiene icono`);
      const node = step.module.render(ctx());
      await settle();
      assert.ok(assertIcons(node, step.id) >= 2);
    });
  }
});

describe('editor de anonimización', () => {
  test('las cinco pestañas: todo con icono', async () => {
    state.set({ mode: 'anon', ready: true, conn: { env: 'dev', account: '123456789012' } });
    const config = draft.blank();
    config.columns = [
      { name: 'a', action: 'hash', domain: 'a', normalizer: ['trim', { pad_left: { width: 8 } }, { take_last: 4 }, { replace: { pattern: 'x' } }, { null_if: ['0'] }] },
      { name: 'b', action: 'hash', domain: 'b', normalizer: { template: 'dni_pe', version: 1 } },
      { name: 'c', action: 'redact', value: '*' }, { name: 'd', action: 'keep' }, { name: 'e', action: 'drop' },
    ];
    const d = draft.start(config, true);
    d.baseline.a = 'digits';                                                // para que aparezcan el aviso y la casilla de reproceso
    draft.save(d);
    const root = new El('div');
    body.replaceChildren(root);
    root.append(dom.h('span', { id: 'env-label' }), dom.h('span', { id: 'mode-tag' }), dom.h('ol', { id: 'tabs' }), dom.h('section', { id: 'pane' }),
      dom.h('div', { id: 'status' }), dom.h('pre', { id: 'out' }));
    await editor.mount(root);
    const tabs = root.querySelector('#tabs').querySelectorAll('button');
    assert.equal(tabs.length, 5);
    const min = [10, 40, 3, 7, 2];
    for (const [i, tab] of tabs.entries()) {
      await tab.fire('click');
      await settle();
      assert.ok(hasIcon(tab), `pestaña ${tab.textContent}`);
      const n = assertIcons(root.querySelector('#pane'), tab.textContent);
      assert.ok(n >= min[i], `${tab.textContent}: solo ${n} elementos`);
    }
  });
});

describe('listas, ejecuciones y claves', () => {
  // Contenedor con los elementos con id de la plantilla (como `div`: lo que se revisa es lo que agrega el módulo).
  const rootFor = (view) => {
    const root = new El('div');
    for (const m of readFileSync(new URL(`views/${view}.html`, WEB), 'utf8').matchAll(/<(\w+)[^>]*?\sid="([\w-]+)"/g)) {
      root.append(dom.h(['select', 'input', 'table'].includes(m[1]) ? m[1] : 'div', { id: m[2] }));
    }
    root.append(dom.h('tbody', {}));
    return root;
  };

  for (const [view, min] of [['ingestas', 1], ['anonimizaciones', 2], ['ejecuciones', 2], ['claves', 1]]) {
    test(`${view}: lo que se dibuja lleva icono`, async () => {
      state.set({ ready: true, conn: { env: 'dev', account: '123456789012', project: 'acme-lake' } });
      const root = rootFor(view);
      body.replaceChildren(root);
      const mod = await load(`views/${view}.js`);
      await mod.mount(root);
      await settle();
      assert.ok(assertIcons(root, view) >= min);
      for (const id of view === 'claves' ? ['create-title', 'create'] : []) assert.ok(hasIcon(root.querySelector(`#${id}`)), id);
    });
  }
});
