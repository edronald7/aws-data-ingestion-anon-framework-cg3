// Pruebas del front sin navegador: solo los módulos que no dependen del DOM (api, state, borrador de anonimización, helpers).
// Ejecutar: node --test cli/tests/js
import assert from 'node:assert/strict';
import { beforeEach, describe, test } from 'node:test';

// ---- dobles mínimos de lo que los módulos esperan del navegador
const events = [];
globalThis.window = { dispatchEvent: (e) => events.push(e) };
globalThis.document = { querySelector: () => ({ content: 'tok-prueba' }) };
function memoryStorage(opts = {}) {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => { if (opts.throws) throw new Error('cuota'); m.set(k, String(v)); },
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}
globalThis.sessionStorage = memoryStorage();
globalThis.localStorage = memoryStorage();

const WEB = new URL('../../cg3/web/js/', import.meta.url);
const api = await import(new URL('api.js', WEB));
const state = await import(new URL('state.js', WEB));
const draft = await import(new URL('anon/draft.js', WEB));
const ui = await import(new URL('anon/ui.js', WEB));
const steps = await import(new URL('anon/steps.js', WEB));

function fakeFetch(status, body, capture) {
  return async (url, init) => {
    capture && capture.push({ url, init });
    return { ok: status >= 200 && status < 300, status, json: async () => body };
  };
}

describe('api.call', () => {
  beforeEach(() => { events.length = 0; });

  test('envía el token y el cuerpo como JSON por POST', async () => {
    const seen = [];
    globalThis.fetch = fakeFetch(200, { ok: 1 }, seen);
    const r = await api.call('/api/anon/list', { env: 'dev' });
    assert.deepEqual(r, { ok: 1 });
    assert.equal(seen[0].init.method, 'POST');
    assert.equal(seen[0].init.headers['X-CG3-Token'], 'tok-prueba');
    assert.deepEqual(JSON.parse(seen[0].init.body), { env: 'dev' });
  });

  test('un código de puerta cierra la puerta (evento cg3:gate) salvo en consultas silenciosas', async () => {
    for (const code of ['sesion_caducada', 'no_conectado', 'no_instalado', 'ambiente_cambiado']) {
      events.length = 0;
      globalThis.fetch = fakeFetch(200, { error: 'x', code });
      await api.call('/api/anon/list');
      assert.equal(events.length, 1, code);
      assert.equal(events[0].type, 'cg3:gate');
      assert.equal(events[0].detail.code, code);
    }
    events.length = 0;
    await api.call('/api/status', {}, true);
    assert.equal(events.length, 0);
  });

  test('otros códigos de la API no cierran la puerta', async () => {
    globalThis.fetch = fakeFetch(200, { error: 'x', code: 'sin_confirmar' });
    await api.call('/api/anon/run');
    assert.equal(events.length, 0);
  });

  test('errores HTTP se traducen a ApiError con su código', async () => {
    globalThis.fetch = fakeFetch(413, {});
    await assert.rejects(api.call('/x'), (e) => e instanceof api.ApiError && e.code === 'http_413' && /3 MB/.test(e.message));
    globalThis.fetch = fakeFetch(403, {});
    await assert.rejects(api.call('/x'), (e) => e.code === 'http_403' && /Recargue/.test(e.message));
  });

  test('sin servidor se explica qué hacer', async () => {
    globalThis.fetch = async () => { throw new TypeError('fetch failed'); };
    await assert.rejects(api.call('/x'), (e) => e.code === 'sin_servidor' && /cg3 ui/.test(e.message));
  });
});

describe('state', () => {
  beforeEach(() => { sessionStorage._m.clear(); localStorage._m.clear(); state.set({ mode: 'ingesta', ready: false, wizard: null }); });

  test('set notifica a los suscriptores y subscribe devuelve la baja', () => {
    const seen = [];
    const off = state.subscribe((s) => seen.push(s.ready));
    state.set({ ready: true });
    off();
    state.set({ ready: false });
    assert.deepEqual(seen, [true]);
  });

  test('la ruta de inicio depende del modo', () => {
    assert.equal(state.homeRoute(), '#/ingestas');
    state.set({ mode: 'anon' });
    assert.equal(state.homeRoute(), '#/anonimizaciones');
  });

  test('las preferencias sobreviven y un almacenamiento roto no rompe nada', () => {
    state.savePrefs({ profile: 'p', env: 'dev' });
    assert.deepEqual(state.loadPrefs(), { profile: 'p', env: 'dev' });
    localStorage.setItem('cg3.prefs', '{no json');
    assert.deepEqual(state.loadPrefs(), {});
    const saved = globalThis.localStorage;
    globalThis.localStorage = memoryStorage({ throws: true });
    assert.doesNotThrow(() => state.savePrefs({ a: 1 }));
    globalThis.localStorage = saved;
  });

  test('el borrador del asistente se guarda y se restaura', () => {
    state.wizardStart('nueva', { tabla: 'ventas' });
    state.set({ wizard: null });
    assert.deepEqual(state.wizardRestore().draft, { tabla: 'ventas' });
  });
});

describe('borrador de anonimización', () => {
  beforeEach(() => { sessionStorage._m.clear(); });

  test('blank devuelve objetos independientes con los 6 tags obligatorios', () => {
    const a = draft.blank(); const b = draft.blank();
    assert.deepEqual(Object.keys(a.tags), ['centro_costo', 'owner', 'unidad', 'tipo', 'proyecto_global', 'proyecto']);
    a.columns.push({ name: 'x' });
    a.tags.owner = 'otro';
    assert.deepEqual(b.columns, []);
    assert.equal(b.tags.owner, '');
  });

  test('prune quita vacíos y marcas de la interfaz sin tocar el original', () => {
    const cfg = draft.blank();
    cfg.nombre = 'clientes';
    cfg.tags.centro_costo = 'CC-1';
    cfg.columns = [{ name: 'doc', action: 'hash', domain: 'persona', classification: '', type: null, sugerida: true, normalizer: 'none' }];
    const out = draft.prune(cfg);
    assert.deepEqual(out.columns[0], { name: 'doc', action: 'hash', domain: 'persona', normalizer: 'none' });
    assert.deepEqual(out.tags, { centro_costo: 'CC-1', tipo: 'anonimizacion' });
    for (const k of ['descripcion', 'owner']) assert.equal(k in out, false, k);
    assert.equal('prefix' in out.target, false);
    assert.equal('partitions' in out.source, false);
    assert.equal(cfg.columns[0].sugerida, true);                       // el original conserva la marca para la interfaz
    assert.equal(cfg.tags.owner, '');
  });

  test('prune conserva las particiones declaradas y el prefijo de destino', () => {
    const cfg = draft.blank();
    cfg.source.partitions = ['periodo'];
    cfg.target.prefix = 'salida';
    const out = draft.prune(cfg);
    assert.deepEqual(out.source.partitions, ['periodo']);
    assert.equal(out.target.prefix, 'salida');
  });

  test('start/load/save: ida y vuelta, JSON corrupto y almacenamiento que falla', () => {
    assert.equal(draft.load(), null);
    const d = draft.start(draft.blank(), true);
    assert.equal(d.existing, true);
    assert.equal(draft.load().existing, true);
    sessionStorage.setItem('cg3.anon.draft', '{roto');
    assert.equal(draft.load(), null);
    const saved = globalThis.sessionStorage;
    globalThis.sessionStorage = memoryStorage({ throws: true });
    assert.doesNotThrow(() => draft.save({ a: 1 }));
    globalThis.sessionStorage = saved;
  });

  test('el borrador guardado nunca contiene muestras ni llaves (solo la config)', () => {
    const d = draft.start(draft.blank(), false);
    const stored = JSON.stringify(draft.load());
    assert.deepEqual(Object.keys(d).sort(), ['baseline', 'config', 'existing', 'sugeridas']);
    assert.ok(!/data|sample|muestra|secret|key"/i.test(Object.keys(draft.load()).join(',')), stored.slice(0, 80));
  });

  test('yamlOf pide el YAML al servidor con la config ya depurada', async () => {
    const seen = [];
    globalThis.fetch = fakeFetch(200, { yaml: 'version: 1\n' }, seen);
    const d = draft.start(draft.blank(), false);
    d.config.columns = [{ name: 'a', action: 'keep', sugerida: true, type: '' }];
    assert.equal(await draft.yamlOf(d), 'version: 1\n');
    const sent = JSON.parse(seen[0].init.body);
    assert.equal(seen[0].url, '/api/anon/dump');
    assert.deepEqual(sent.config.columns, [{ name: 'a', action: 'keep' }]);
  });

  test('yamlOf propaga el error del servidor', async () => {
    globalThis.fetch = fakeFetch(200, { error: 'falta la config' });
    await assert.rejects(draft.yamlOf(draft.start(draft.blank(), false)), /falta la config/);
  });
});

describe('helpers de la interfaz de anonimización', () => {
  test('asList separa por comas, recorta y descarta vacíos', () => {
    assert.deepEqual(ui.asList(' periodo, region ,, '), ['periodo', 'region']);
    assert.deepEqual(ui.asList(''), []);
  });

  test('fmtDate devuelve vacío ante una fecha inválida', () => {
    assert.equal(ui.fmtDate('no-es-fecha'), '');
    assert.notEqual(ui.fmtDate('2026-11-18T10:00:00Z'), '');
  });

  test('readSample trunca a 2 MB y avisa', async () => {
    const big = new Uint8Array(ui.SAMPLE_BYTES + 10).fill(65);
    const file = { name: 'm.csv', size: big.length, slice: (a, b) => ({ arrayBuffer: async () => big.slice(a, b).buffer }) };
    const r = await ui.readSample(file);
    assert.equal(r.truncated, true);
    assert.equal(r.filename, 'm.csv');
    assert.equal(Buffer.from(r.data, 'base64').length, ui.SAMPLE_BYTES);
    const small = { name: 's.csv', size: 3, slice: () => ({ arrayBuffer: async () => new TextEncoder().encode('a,b').buffer }) };
    const r2 = await ui.readSample(small);
    assert.equal(r2.truncated, false);
    assert.equal(Buffer.from(r2.data, 'base64').toString(), 'a,b');
  });
});

describe('normalizador por pasos en el editor', () => {
  test('toConfig / fromConfig: ida y vuelta de todos los pasos', () => {
    const cfg = ['trim', 'digits', 'strip_leading_zeros', { pad_left: { width: 10, char: '0' } }, { take_last: 4 }, { take_first: 2 },
      { replace: { pattern: '[^0-9]', with: 'x' } }, { null_if: { values: ['0', 'N/A'], pattern: '^-+$' } }, 'strip_accents'];
    assert.deepEqual(steps.toConfig(steps.fromConfig(cfg)), cfg);
  });

  test('toConfig omite lo opcional vacío y acepta null_if como lista', () => {
    const ui2 = [{ name: 'pad_left', width: '8', char: '' }, { name: 'replace', pattern: 'a', with: '' }, { name: 'null_if', values: '0\r\n\nN/A', pattern: '' }];
    assert.deepEqual(steps.toConfig(ui2), [{ pad_left: { width: 8 } }, { replace: { pattern: 'a' } }, { null_if: { values: ['0', 'N/A'] } }]);
    assert.deepEqual(steps.fromConfig([{ null_if: ['0'] }]), [{ name: 'null_if', values: '0', pattern: '' }]);
  });

  test('stepsFromSimple parte del normalizador simple elegido', () => {
    assert.deepEqual(steps.toConfig(steps.stepsFromSimple('email')), ['trim', 'lower']);
    assert.deepEqual(steps.toConfig(steps.stepsFromSimple('alnum_upper')), ['alnum', 'upper']);
    assert.deepEqual(steps.toConfig(steps.stepsFromSimple('none')), ['trim']);
    assert.deepEqual(steps.toConfig(steps.stepsFromSimple(undefined)), ['trim']);
  });

  test('move reordena sin mutar y respeta los bordes', () => {
    const l = ['a', 'b', 'c'];
    assert.deepEqual(steps.move(l, 1, -1), ['b', 'a', 'c']);
    assert.deepEqual(steps.move(l, 1, 1), ['a', 'c', 'b']);
    assert.deepEqual(steps.move(l, 0, -1), l);
    assert.deepEqual(steps.move(l, 2, 1), l);
    assert.deepEqual(l, ['a', 'b', 'c']);
  });

  test('stepProblem detecta campos obligatorios', () => {
    assert.match(steps.stepProblem({ name: 'pad_left', width: '', char: '0' }), /ancho/);
    assert.match(steps.stepProblem({ name: 'pad_left', width: '65', char: '0' }), /ancho/);
    assert.match(steps.stepProblem({ name: 'pad_left', width: '5', char: '--' }), /relleno/);
    assert.equal(steps.stepProblem({ name: 'pad_left', width: '5', char: '0' }), null);
    assert.match(steps.stepProblem({ name: 'take_last', n: '0' }), /entero/);
    assert.match(steps.stepProblem({ name: 'replace', pattern: '' }), /expresión/);
    assert.match(steps.stepProblem({ name: 'null_if', values: '\n', pattern: '' }), /valores/);
    assert.equal(steps.stepProblem({ name: 'null_if', values: '', pattern: '^0$' }), null);
    assert.equal(steps.stepProblem({ name: 'digits' }), null);
  });

  test('describe y sameNormalizer', () => {
    assert.equal(steps.describe(['digits', { pad_left: { width: 3 } }, { null_if: ['0'] }]), 'digits → pad_left → null_if');
    assert.equal(steps.describe({ type: 'phone' }), 'phone');
    assert.equal(steps.describe(undefined), 'none');
    assert.equal(steps.sameNormalizer(undefined, 'none'), true);
    assert.equal(steps.sameNormalizer(['digits'], ['digits']), true);
    assert.equal(steps.sameNormalizer(['digits', 'lower'], ['lower', 'digits']), false);       // el orden cuenta
  });
});

describe('cambios sobre un proceso desplegado', () => {
  const deployed = () => ({ columns: [
    { name: 'doc', action: 'hash', normalizer: ['digits'] }, { name: 'mail', action: 'hash' }, { name: 'monto', action: 'keep' }] });
  beforeEach(() => { sessionStorage._m.clear(); });

  test('snapshot guarda solo las columnas hash y es una copia', () => {
    const c = deployed(); const snap = steps.snapshot(c);
    assert.deepEqual(snap, { doc: ['digits'], mail: 'none' });
    c.columns[0].normalizer.push('lower');
    assert.deepEqual(snap.doc, ['digits']);
  });

  test('changedColumns marca solo lo que altera tokens ya publicados', () => {
    const snap = steps.snapshot(deployed());
    const cols = deployed().columns;
    assert.deepEqual(steps.changedColumns(snap, cols), []);
    cols[0].normalizer = ['digits', { pad_left: { width: 8 } }];                                 // agregar un paso
    cols[1].normalizer = 'lower';                                                                // simple distinto
    cols.push({ name: 'nueva', action: 'hash', normalizer: 'trim' });                            // columna nueva: no hay tokens previos
    cols[2].action = 'hash';                                                                     // antes keep: tampoco
    assert.deepEqual(steps.changedColumns(snap, cols).map((c) => c.name), ['doc', 'mail']);
    assert.deepEqual(steps.changedColumns(null, cols), []);
    assert.deepEqual(steps.changedColumns(undefined, cols), []);
  });

  test('reordenar o quitar un paso también cuenta como cambio', () => {
    const snap = { doc: ['digits', 'lower'] };
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: ['lower', 'digits'] }]).length, 1);
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: ['digits'] }]).length, 1);
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: ['digits', 'lower'] }]).length, 0);
  });

  test('start(existing) guarda la base y markDeployed la actualiza; una config nueva no tiene base', () => {
    const d = draft.start(deployed(), true);
    assert.deepEqual(d.baseline, { doc: ['digits'], mail: 'none' });
    d.config.columns[0].normalizer = ['digits', 'lower'];
    assert.equal(steps.changedColumns(d.baseline, d.config.columns).length, 1);
    draft.markDeployed(d);
    assert.equal(steps.changedColumns(d.baseline, d.config.columns).length, 0);
    assert.deepEqual(draft.load().baseline.doc, ['digits', 'lower']);
    assert.equal(draft.start(draft.blank(), false).baseline, null);
  });
});

describe('plantillas de normalización en el editor', () => {
  const cat = [{ alias: 'dni_pe', vigente: 2, versiones: { 1: { steps: ['trim', 'digits'] }, 2: { steps: ['trim', 'digits', 'lower'] } } }];

  test('isTemplate y describe', () => {
    assert.equal(steps.isTemplate({ template: 'dni_pe', version: 1 }), true);
    assert.equal(steps.isTemplate(['digits']), false);
    assert.equal(steps.isTemplate('digits'), false);
    assert.equal(steps.isTemplate(null), false);
    assert.equal(steps.describe({ template: 'dni_pe', version: 1, steps: ['trim'] }), 'plantilla dni_pe v1');
  });

  test('templateSteps lee la versión fijada, no la vigente', () => {
    assert.deepEqual(steps.templateSteps(cat, 'dni_pe', 1), ['trim', 'digits']);
    assert.deepEqual(steps.templateSteps(cat, 'dni_pe', 2), ['trim', 'digits', 'lower']);
    assert.equal(steps.templateSteps(cat, 'dni_pe', 9), null);
    assert.equal(steps.templateSteps(cat, 'otra', 1), null);
    assert.equal(steps.templateSteps(null, 'dni_pe', 1), null);
  });

  test('la copia de pasos que escribe deploy no cuenta como cambio; otra versión sí', () => {
    const deployed = { columns: [{ name: 'doc', action: 'hash', normalizer: { template: 'dni_pe', version: 1, steps: ['trim', 'digits'] } }] };
    const snap = steps.snapshot(deployed);
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: { template: 'dni_pe', version: 1 } }]).length, 0);
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: { template: 'dni_pe', version: 2 } }]).length, 1);
    assert.equal(steps.changedColumns(snap, [{ name: 'doc', action: 'hash', normalizer: ['trim', 'digits'] }]).length, 1);          // mismos pasos pero como lista propia
    assert.deepEqual(steps.templateRef(deployed.columns[0].normalizer), { template: 'dni_pe', version: 1 });
  });
});
