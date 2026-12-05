// Paso 2: los 6 tags obligatorios (definen el grupo de ejecución y la facturación por centro de costos).
import { field, h } from '../dom.js';
import { icon, TAG_ICONS } from '../icons.js';

export const title = 'Tags';
const CHARS = /^[\w .:/=+\-@]+$/;

export function render(ctx) {
  const d = ctx.draft;
  const sug = (ctx.catalog && ctx.catalog.sugerencias) || {};
  const fields = ctx.options.tags.map((t) => {
    const list = h('datalist', { id: `dl-${t.name}` }, (sug[t.name] || []).map((v) => h('option', { value: v })));
    const input = h('input', { id: `tag-${t.name}`, list: `dl-${t.name}`, value: d.tags[t.name] === 'CAMBIAR' ? '' : (d.tags[t.name] || ''),
      placeholder: t.example, autocomplete: 'off' });
    input.addEventListener('input', () => { d.tags[t.name] = input.value.trim(); ctx.changed(); });
    const n = (sug[t.name] || []).length;
    return h('div', {}, field(t.label, input, t.help + (n ? ` Sugerencias: ${n} valores usados en otras ingestas.` : ''), TAG_ICONS[t.name]), list);
  });
  return h('div', {}, h('h2', {}, icon('tag'), 'Tags de facturación'),
    h('p', { class: 'hint' }, 'Las ingestas con los mismos 6 tags comparten un job de Glue y reparten su costo al mismo centro de costos.'),
    h('div', { class: 'grid' }, fields));
}

export function validate(ctx) {
  const errors = [];
  for (const t of ctx.options.tags) {
    const v = (ctx.draft.tags[t.name] || '').trim();
    if (!v || v === 'CAMBIAR') errors.push(`Complete el tag «${t.label}».`);
    else if (!CHARS.test(v)) errors.push(`Tag «${t.label}»: solo letras, números, espacio y . : / = + - @ _`);
    else if (v.length > 256) errors.push(`Tag «${t.label}»: máximo 256 caracteres.`);
  }
  return errors;
}
