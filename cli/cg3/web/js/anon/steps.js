// Lógica pura (sin DOM) del editor de normalizadores por pasos y de la comparación con lo desplegado.
// Las reglas de validez viven en el servidor (`ref.parse_steps`); aquí solo se arma la lista y se detectan cambios.

// Pasos sin argumentos y con argumentos, en el mismo vocabulario del schema.
export const PLAIN = ['trim', 'lower', 'upper', 'digits', 'alnum', 'strip_leading_zeros', 'strip_accents'];
export const WITH_ARGS = ['pad_left', 'take_last', 'take_first', 'replace', 'null_if'];
export const STEP_LABELS = {
  trim: 'trim — quitar espacios de los bordes', lower: 'lower — minúsculas', upper: 'upper — mayúsculas',
  digits: 'digits — dejar solo dígitos', alnum: 'alnum — dejar solo letras y dígitos', strip_leading_zeros: 'strip_leading_zeros — quitar ceros a la izquierda',
  strip_accents: 'strip_accents — quitar tildes', pad_left: 'pad_left — rellenar a la izquierda hasta un ancho',
  take_last: 'take_last — conservar los últimos n', take_first: 'take_first — conservar los primeros n',
  replace: 'replace — reemplazar con expresión regular', null_if: 'null_if — volver nulo (no se hashea)',
};
export const ALL_STEPS = [...PLAIN, ...WITH_ARGS];
export const MAX_STEPS = 12;

// Un normalizador simple equivale a estos pasos (sirve de punto de partida al pasar a «por pasos»).
const AS_STEPS = {
  none: [], trim: ['trim'], lower: ['lower'], upper: ['upper'], digits: ['digits'],
  alnum_upper: ['alnum', 'upper'], email: ['trim', 'lower'],
};

// Paso de la interfaz ({name, ...args} con textos editables) <-> paso de la config (texto u objeto de una clave).
export function defaultStep(name) {
  switch (name) {
    case 'pad_left': return { name, width: 10, char: '0' };
    case 'take_last': case 'take_first': return { name, n: 4 };
    case 'replace': return { name, pattern: '', with: '' };
    case 'null_if': return { name, values: '', pattern: '' };
    default: return { name };
  }
}

export function stepsFromSimple(spec) {
  const base = AS_STEPS[spec == null ? 'none' : spec];
  return (base && base.length ? base : ['trim']).map(defaultStep);
}

const toInt = (x) => (x === '' || x == null ? null : Number(x));
export const splitLines = (text) => String(text || '').split('\n').map((x) => x.replace(/\r$/, '')).filter((x) => x !== '');

export function toConfig(ui) {
  return ui.map((s) => {
    switch (s.name) {
      case 'pad_left': { const o = { width: toInt(s.width) }; if (s.char) o.char = s.char; return { pad_left: o }; }
      case 'take_last': case 'take_first': return { [s.name]: toInt(s.n) };
      case 'replace': { const o = { pattern: s.pattern }; if (s.with) o.with = s.with; return { replace: o }; }
      case 'null_if': {
        const values = splitLines(s.values); const o = {};
        if (values.length) o.values = values;
        if (s.pattern) o.pattern = s.pattern;
        return { null_if: o };
      }
      default: return s.name;
    }
  });
}

export function fromConfig(list) {
  return (list || []).map((st) => {
    if (typeof st === 'string') return { name: st };
    const [name, a] = Object.entries(st)[0] || ['', null];
    switch (name) {
      case 'pad_left': return { name, width: a?.width ?? '', char: a?.char ?? '0' };
      case 'take_last': case 'take_first': return { name, n: a ?? '' };
      case 'replace': return { name, pattern: a?.pattern ?? '', with: a?.with ?? '' };
      case 'null_if': {
        const d = Array.isArray(a) ? { values: a } : (a || {});
        return { name, values: (d.values || []).join('\n'), pattern: d.pattern || '' };
      }
      default: return { name };
    }
  });
}

// Comprobación mínima en el cliente (campos obligatorios); la validación completa es la del servidor.
export function stepProblem(s) {
  switch (s.name) {
    case 'pad_left': {
      const w = toInt(s.width);
      if (!Number.isInteger(w) || w < 1 || w > 64) return 'el ancho es un entero entre 1 y 64';
      if (s.char && !/^[0-9A-Za-z]$/.test(s.char)) return 'el carácter de relleno es una letra o un dígito';
      return null;
    }
    case 'take_last': case 'take_first': {
      const n = toInt(s.n);
      return Number.isInteger(n) && n >= 1 && n <= 64 ? null : 'n es un entero entre 1 y 64';
    }
    case 'replace': return s.pattern ? null : 'falta la expresión regular';
    case 'null_if': return splitLines(s.values).length || s.pattern ? null : 'indique valores (uno por línea) o una expresión regular';
    default: return null;
  }
}

export function move(list, i, delta) {
  const j = i + delta;
  if (j < 0 || j >= list.length) return list;
  const out = list.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

// Texto corto de un normalizador: «digits → pad_left → null_if» o el tipo.
export const isTemplate = (spec) => !!spec && typeof spec === 'object' && !Array.isArray(spec) && 'template' in spec;

export function describe(spec) {
  if (isTemplate(spec)) return `plantilla ${spec.template} v${spec.version}`;
  if (Array.isArray(spec)) return spec.map((st) => (typeof st === 'string' ? st : Object.keys(st)[0])).join(' → ');
  if (spec && typeof spec === 'object') return spec.type;
  return spec || 'none';
}

// Una plantilla se compara por alias y versión (la copia de pasos que escribe `deploy` no cuenta).
const canon = (spec) => JSON.stringify(spec == null ? 'none' : (isTemplate(spec) ? { template: spec.template, version: spec.version } : spec));
export const sameNormalizer = (a, b) => canon(a) === canon(b);

// Copia de los normalizadores de las columnas hash tal como están desplegados: {nombre: normalizador}.
// Pasos de una plantilla en la versión indicada, sacados del catálogo que entrega el servidor ([{alias, vigente, versiones}]).
export function templateSteps(catalog, alias, version) {
  const t = (catalog || []).find((x) => x.alias === alias);
  const v = t && t.versiones && t.versiones[String(version)];
  return v ? v.steps : null;
}

// Plantilla sin la copia de pasos de `deploy` (lo que el usuario escribe): {template, version}.
export const templateRef = (spec) => ({ template: spec.template, version: spec.version });

export function snapshot(config) {
  const out = {};
  for (const c of (config && config.columns) || []) {
    if (c.action === 'hash' && c.name) out[c.name] = JSON.parse(JSON.stringify(c.normalizer == null ? 'none' : c.normalizer));
  }
  return out;
}

// Columnas hash que ya existían desplegadas y cuyo normalizador cambió: sus tokens cambian y hay que reprocesar.
export function changedColumns(baseline, columns) {
  if (!baseline) return [];
  const out = [];
  for (const c of columns || []) {
    if (c.action !== 'hash' || !(c.name in baseline)) continue;
    if (!sameNormalizer(baseline[c.name], c.normalizer)) out.push({ name: c.name, before: baseline[c.name], after: c.normalizer == null ? 'none' : c.normalizer });
  }
  return out;
}
