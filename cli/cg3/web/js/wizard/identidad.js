// Paso 1: identidad de la ingesta (nombre de la tabla, descripción, owner).
import { alertBox, field, h } from '../dom.js';
import { icon } from '../icons.js';

export const title = 'Identidad';
const TABLA_RE = /^[a-z][a-z0-9_]{1,62}$/;

export function render(ctx) {
  const d = ctx.draft;
  const editing = ctx.mode === 'editar';
  const tabla = h('input', { id: 'f-tabla', value: d.tabla || '', placeholder: 'ventas_diarias', autocomplete: 'off', readonly: editing });
  const desc = h('input', { id: 'f-desc', value: d.descripcion || '', placeholder: 'Ventas diarias por canal', autocomplete: 'off' });
  const owner = h('input', { id: 'f-owner', value: d.owner || '', placeholder: 'equipo-analytics', autocomplete: 'off' });

  tabla.addEventListener('input', () => {
    d.tabla = tabla.value.trim();
    d.source.prefix = d.tabla ? `${d.tabla}/` : '';           // tabla = carpeta de origen = carpeta de destino
    d.target.prefix = d.source.prefix;
    d.target.catalog = { ...(d.target.catalog || {}), table: d.tabla };
    ctx.changed();
  });
  desc.addEventListener('input', () => { d.descripcion = desc.value; ctx.changed(); });
  owner.addEventListener('input', () => {
    d.owner = owner.value.trim();
    if (!d.tags.owner || d.tags.owner === ctx.ownerAuto) { d.tags.owner = d.owner; ctx.ownerAuto = d.owner; }   // sugiere el tag owner
    ctx.changed();
  });

  return h('div', {},
    h('h2', {}, icon('id'), 'Identidad de la ingesta'),
    editing ? alertBox('warn', 'Edición de una ingesta existente', ['El nombre de la tabla no se puede cambiar: es la carpeta de origen y de destino.']) : null,
    h('div', { class: 'grid' },
      field('Tabla', tabla, 'Minúsculas, números y _ ; empieza con letra (2 a 63 caracteres). Es también la carpeta en el bucket de entrada: <tabla>/.', 'table'),
      field('Owner', owner, 'Equipo responsable. Se propone como tag «owner».', 'users')),
    field('Descripción (opcional)', desc, 'Qué contiene la tabla y de dónde viene.', 'text'));
}

export function validate(ctx) {
  const d = ctx.draft;
  const errors = [];
  if (!TABLA_RE.test(d.tabla || '')) errors.push('El nombre de la tabla no es válido: use minúsculas, números y _, empezando con una letra.');
  else if (ctx.mode === 'nueva' && ctx.existing.has(d.tabla)) errors.push(`Ya existe una ingesta «${d.tabla}». Para modificarla, ábrala con «Editar» desde la lista.`);
  if (!(d.owner || '').trim()) errors.push('Indique el owner (equipo responsable).');
  return errors;
}
