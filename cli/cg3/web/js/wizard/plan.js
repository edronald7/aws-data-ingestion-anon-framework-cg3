// Pasos del asistente en orden. `module` = null: aún no implementado (se muestra atenuado y se omite al navegar).
import * as identidad from './identidad.js';
import * as tags from './tags.js';
import * as origen from './origen.js';
import * as formato from './formato.js';
import * as columnas from './columnas.js';
import * as particiones from './particiones.js';
import * as destino from './destino.js';
import * as calidad from './calidad.js';
import * as operacion from './operacion.js';
import * as revision from './revision.js';

export const STEPS = [
  { id: 'identidad', title: 'Identidad', module: identidad, icon: 'id' },
  { id: 'tags', title: 'Tags', module: tags, icon: 'tag' },
  { id: 'origen', title: 'Origen', module: origen, icon: 'folder' },
  { id: 'formato', title: 'Formato y muestra', module: formato, icon: 'file' },
  { id: 'columnas', title: 'Columnas', module: columnas, icon: 'columns' },
  { id: 'particiones', title: 'Particiones', module: particiones, icon: 'layers' },
  { id: 'destino', title: 'Destino', module: destino, icon: 'folderOut' },
  { id: 'calidad', title: 'Calidad', module: calidad, icon: 'checkCircle' },
  { id: 'operacion', title: 'Alertas y cómputo', module: operacion, icon: 'bell' },
  { id: 'revision', title: 'Revisión', module: revision, icon: 'rocket' },
];

export const implemented = () => STEPS.map((s, i) => (s.module ? i : -1)).filter((i) => i >= 0);
