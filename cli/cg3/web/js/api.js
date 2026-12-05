// Llamadas a la API local. El token se lee de la página (lo embebe el servidor al abrirla).
const token = document.querySelector('meta[name="cg3-token"]').content;

// Códigos que cierran la puerta (sesión o instalación): app.js los escucha y devuelve al usuario a «Conexión».
const GATE_CODES = new Set(['sesion_caducada', 'no_conectado', 'no_instalado', 'ambiente_cambiado']);

export class ApiError extends Error {
  constructor(message, code = 'error') { super(message); this.code = code; }
}

// `quiet`: consulta de estado que no debe cerrar la puerta ni mostrar aviso (p. ej. al abrir la página sin conexión todavía).
export async function call(path, body = {}, quiet = false) {
  let resp;
  try {
    resp = await fetch(path, {
      method: 'POST',
      headers: { 'X-CG3-Token': token, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError('No se pudo contactar con cg3 ui. ¿Sigue ejecutándose en la terminal?', 'sin_servidor');
  }
  if (resp.status === 413) throw new ApiError('El archivo es demasiado grande para procesarlo (límite 3 MB).', 'http_413');
  if (!resp.ok) throw new ApiError(`El servidor rechazó la petición (${resp.status}). Recargue la página.`, `http_${resp.status}`);
  const data = await resp.json();
  if (!quiet && GATE_CODES.has(data.code)) window.dispatchEvent(new CustomEvent('cg3:gate', { detail: data }));
  return data;
}
