// Muestra de datos del asistente: se lee en el navegador, se envía solo al servidor local y vive solo en memoria.
import { call } from '../api.js';

const MAX_BYTES = 3_000_000;
let current = null;       // { filename, size, truncated, data (base64), result (análisis del servidor) }

export const getSample = () => current;
export const clearSample = () => { current = null; };
export const setSample = (s) => { current = s; };

export async function readSample(file) {
  const buf = new Uint8Array(await file.slice(0, MAX_BYTES).arrayBuffer());
  let bin = '';
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
  return { filename: file.name, size: file.size, truncated: file.size > MAX_BYTES, data: btoa(bin), result: null };
}

// Analiza la muestra; `overrides` corrige separador, codificación, cabecera o formatos de fecha.
export async function analyze(sample, overrides = {}) {
  const r = await call('/api/sample/infer', { data: sample.data, filename: sample.filename, truncated: sample.truncated, ...overrides });
  if (r.error) throw new Error(r.error);
  sample.result = r;
  current = sample;
  return r;
}

export async function probe(ctx) {
  const s = current;
  return call('/api/sample/validate', { data: s.data, filename: s.filename, truncated: s.truncated, format: ctx.draft.format,
    schema: ctx.draft.schema, schema_drift: ctx.draft.schema_drift || 'fail' });
}
