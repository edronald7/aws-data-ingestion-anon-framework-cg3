# 12 — UI web local (`cg3 ui`)

Aplicación web **local** para que cualquier data engineer cree o edite ingestas sin escribir el YAML a mano. Se ejecuta en su máquina (`127.0.0.1`), usa su perfil de `~/.aws` y no requiere servidor ni cuenta adicional. Reemplaza al editor de una sola página de la fase 5; el asistente Tk (`cg3 wizard`, [10](10-asistente-instalacion.md)) queda para instalar y desinstalar la plataforma.

> **Estado.** Implementado y verificado en AWS real (conexión, instalación detectada y bloqueo en un ambiente sin instalar) y con pruebas automáticas (`cli/tests/test_ui_web.py`); la interfaz se revisó en el navegador en modo claro, oscuro y ancho móvil. Implementado: estructura de archivos estáticos, tema, **conexión con bloqueos obligatorios** (paso 1), **lista de ingestas de S3 con Nueva y Editar** y el **asistente con Siguiente y Atrás** con los pasos Identidad, Tags, Origen y Revisión (paso 2), **Formato y muestra y Columnas con confirmación de tipos** (paso 3), **Particiones, Destino, Calidad y Alertas, ventana y cómputo** (paso 4) y el editor YAML. Los 10 pasos del asistente están implementados: una ingesta nueva se crea de punta a punta (incluido el despliegue real y su aceptación por el Planner, [11 §13](11-evidencia-pruebas-aws.md#13-prueba-de-la-ui-web-contra-aws-real-2026-11-16)) y una existente se edita sin alterar lo que no se toca.

## 1. Decisión de tecnología

| Opción | Decisión | Motivo |
|---|---|---|
| React + FastAPI | **No** | Exige Node, `package.json`, compilación y más dependencias para un `pip install` que hoy es mínimo; más difícil de mantener por un equipo de Python |
| Una cadena HTML en `ui.py` (`PAGE`) | **No** (era lo anterior) | Mezcla HTML, CSS y JS en Python; no escala a un asistente de varios pasos |
| Servidor de la biblioteca estándar + HTML/CSS/JS en archivos | **Sí** | Sin compilación ni dependencias nuevas; cada vista es un `.html` y un `.js`; el servidor solo sirve archivos y expone la API JSON |

Si en el futuro se quisiera FastAPI, bastaría con reemplazar el servidor: la interfaz solo depende de la API JSON (§5).

```text
cli/cg3/
├── ui.py              servidor local (archivos estáticos + API), token, cabeceras de seguridad
├── uiconn.py          lógica de conexión: perfiles, sesión, instalación (sin HTTP; se prueba aparte)
└── web/
    ├── index.html     esqueleto: cabecera con logo, línea de color, avisos y contenedor de vistas
    ├── css/app.css    tema (tokens de color de la marca, claro y oscuro)
    ├── assets/        logo, isotipo y favicon (copiados de docs/assets/)
    ├── views/         una plantilla HTML por vista (conectar.html, editor.html, …)
    └── js/
        ├── app.js     arranque, router por hash (#/conectar, #/editor), barra de estado
        ├── api.js     llamadas a la API con token; traduce errores de sesión
        ├── state.js   estado compartido mínimo (conexión actual)
        └── views/     un módulo por vista (conectar.js, editor.js, …)
```

## 2. Flujo con las condiciones obligatorias

![UI web de ingestas: conexión con AWS](img/cg3-ui-ingest-f1.png)

Nada que toque AWS se puede usar hasta que haya **sesión activa** y el **proyecto esté instalado** en el ambiente elegido. Si algo falla, se explica qué pasó y cómo resolverlo, y se puede reintentar sin recargar la página.

```mermaid
flowchart TD
    A[1. Conexión<br/>selector de perfil + región + ambiente] --> B{Sesión activa?}
    B -->|no| B1[Aviso: sesión caducada o inválida<br/>comando aws sso login mostrado<br/>+ Reintentar]
    B1 --> A
    B -->|sí| C{Proyecto instalado<br/>en este ambiente?}
    C -->|no| C1[Bloqueo: instale con cg3 wizard<br/>o cg3 bootstrap + Reintentar]
    C1 --> C
    C -->|sí| D[2. Ingestas en S3<br/>lista + Nueva / Editar]
    D --> E[Asistente con Siguiente y Atrás]
    E --> F[Revisión: YAML + validar + plan<br/>simular y desplegar]
```

### Reglas de bloqueo
- **Puerta de entrada:** la barra de navegación solo habilita las vistas que usan AWS cuando la conexión y la instalación están en verde. La página de conexión es la única accesible antes.
- **El servidor también lo exige:** las rutas que tocan AWS (`/api/load`, y `/api/deploy` con `confirm`) devuelven `no_conectado` o `no_instalado` si no se superó la puerta; el bloqueo no depende solo de la interfaz. Validar, ver el plan y simular un deploy son locales y no están bloqueados.
- **Sesión que caduca a mitad de trabajo:** la interfaz comprueba la sesión al volver a la pestaña y cada 2 minutos; si caducó, muestra un banner rojo y devuelve al usuario a la conexión sin perder el YAML en edición.
- **Proyecto no definido** (`cg3.toml` sin `project`): se informa y no se permite continuar.

### Mensajes por situación

| Situación | Qué se muestra | Acción sugerida |
|---|---|---|
| Perfil inexistente | «El perfil X no existe en ~/.aws» | Elegir otro de la lista |
| Sin credenciales | «El perfil X no tiene credenciales» | `aws configure --profile X` |
| SSO caducado | «La sesión SSO del perfil X caducó» | `aws sso login --profile X` (con botón *Copiar*) |
| Credenciales temporales caducadas | «Las credenciales del perfil X caducaron» | Renovarlas y *Reintentar* |
| Credenciales inválidas | «AWS rechazó las credenciales» | Revisar la clave del perfil |
| Sin red | «No se pudo llegar a AWS» | Revisar la conexión o el proxy |
| Proyecto no instalado | Lista de lo que falta (buckets, código, stack…) | `cg3 wizard` o `cg3 bootstrap --env <env> --yes` |
| Instalación parcial | Igual, marcada como parcial | Completar la instalación |
| Sin permisos para comprobar | El error de AWS tal cual | Pedir los permisos de lectura de [04 §5](04-cli-config.md) |

La app **no ejecuta** `aws sso login` por usted: muestra el comando para copiarlo. Es lo más predecible y no depende de que la AWS CLI esté instalada.

## 3. Asistente de una ingesta

Tras la puerta se muestra la lista de ingestas configuradas en S3 (`cg3/config/ingestas/*`) con **Nueva** y **Editar**. Ambas abren un asistente con **Siguiente** y **Atrás**; al editar, parte del YAML desplegado y conserva las claves que el asistente no cubre; el botón «Abrir en el Editor YAML» de la revisión lleva el borrador al editor para completar lo que falte.

| Paso | Contenido | Estado |
|---|---|---|
| 1 Identidad | Tabla (= carpeta de origen), descripción, owner | ✔ |
| 2 Tags | Los 6 tags obligatorios con selectores y ejemplos | ✔ |
| 3 Origen | Prefijo, layout con plantillas y ejemplos, formatos, marcador, minutos de silencio | ✔ |
| 4 Formato y muestra | Separador, codificación, cabecera; **subir una muestra** | ✔ |
| 5 Columnas | Columnas y tipos obtenidos de la muestra, **confirmados uno a uno** | ✔ |
| 6 Particiones | Columna de partición y su origen (ruta) | ✔ |
| 7 Destino | Modo de escritura, compresión, catálogo | ✔ |
| 8 Calidad | Reglas con selector y ejemplo de cada una | ✔ |
| 9 Alertas, ciclo y cómputo | Alertas, `schedule`, workers | ✔ |
| 10 Revisión | YAML generado, validación, plan, simular y desplegar | ✔ |

![Paso 1, Identidad](img/cg3-ui-ingest-f2-w1.png)

![Paso 2, Tags](img/cg3-ui-ingest-f2-w2.png)

![Paso 3, Origen](img/cg3-ui-ingest-f2-w3.png)

![Paso 10, Revisión y despliegue](img/cg3-ui-ingest-f2-w10.png)

### Muestra de datos y confirmación de tipos
- En el paso de columnas se ofrece **subir un archivo de muestra** (csv o txt, con o sin `.gz`). El navegador envía solo los primeros ~4 MB al servidor local, que infiere columnas y tipos con el mismo código de `cg3 init` (`infer.py`).
- Se muestra una tabla con nombre, **tipo detectado (editable)**, `nullable` y valores de ejemplo. **No se puede avanzar hasta confirmar cada columna** (o confirmar todas tras revisarlas).
- La muestra permanece en memoria del proceso local, **no se sube a AWS ni se guarda en disco**, y se descarta al terminar. Importa si contiene datos reales.
- Para parquet y json no hay inferencia: las columnas se definen a mano.
- Las opciones de los selectores salen de `schema/ingesta.schema.json` y las reglas de `semantic_checks`, para que el asistente no se desincronice del validador; el YAML generado siempre se valida antes de desplegar.

## 4. Seguridad
- Solo escucha en `127.0.0.1`; rechaza cualquier `Host` ajeno (anti DNS rebinding); las acciones exigen un token aleatorio embebido al abrir la página.
- Solo se sirven archivos de `web/` con extensiones permitidas (`html`, `css`, `js`, `svg`, `png`, `ico`); se impide salir de esa carpeta.
- Cabeceras: `Content-Security-Policy` estricta (sin scripts ni estilos en línea, sin recursos externos), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`.
- **Una sola persona por equipo:** el token viaja en la página que sirve el servidor, así que cualquier otro usuario o proceso de la misma máquina puede obtenerlo y usar la sesión de AWS abierta. No ejecute `cg3 ui` en equipos compartidos.
- La conexión es única: cada pedido con AWS declara su ambiente y el servidor lo rechaza (`ambiente_cambiado`) si otra pestaña reconectó a uno distinto (modo anon: obligatorio).
- El perfil de AWS elegido debe estar en la lista de perfiles de `~/.aws`; región y ambiente se validan con expresiones estrictas. No se piden ni guardan claves.

## 5. API (todas `POST`, JSON, cabecera `X-CG3-Token`)

| Ruta | Bloqueada sin puerta | Hace |
|---|---|---|
| `/api/profiles` | no | Perfiles de `~/.aws`, perfil y región por defecto, ambientes conocidos, proyecto de `cg3.toml` |
| `/api/connect` | no | Comprueba la sesión (STS) y la instalación del proyecto en el ambiente; guarda la conexión en el servidor |
| `/api/status` | no | Revalida la sesión de la conexión guardada; tras recargar la página la interfaz la retoma con esto |
| `/api/validate`, `/api/plan` | no | Validan o muestran el plan de un YAML (local) |
| `/api/ingestas` | **sí** | Lista las ingestas de S3 con owner, centro de costos y formatos, y sugerencias de valores de tags (hasta 300 configs; con más solo nombres y fecha) |
| `/api/load` | **sí** | Lee la config de una tabla desde S3 (YAML y objeto) |
| `/api/wizard/options` | no | Tags con ayuda y ejemplo, formatos, plantillas de layout, marcadores y valores por defecto |
| `/api/layout/check` | no | Prueba un layout con una ruta de ejemplo usando el parser real |
| `/api/sample/infer` | no | Detecta separador, codificación, cabecera, formatos de fecha y las columnas de una muestra enviada en base64 (acepta `.gz`); admite correcciones (`separator`, `encoding`, `header`, `date_format`, `timestamp_format`) |
| `/api/sample/validate` | no | Valida la muestra contra el formato y las columnas que se están definiendo |
| `/api/cron/check` | no | Valida una expresión `cron(...)` y explica el error (6 campos, rangos, «?» en día-mes o día-semana) |
| `/api/pattern/check` | no | Prueba el patrón de una partición `from: filename` sobre un nombre de archivo |
| `/api/yaml/parse`, `/api/yaml/dump` | no | YAML ↔ objeto (el navegador no lee YAML); el orden de claves es el canónico y los comentarios no se conservan |
| `/api/deploy` | solo con `confirm` | Simula o despliega |

Los errores de sesión llevan un `code` estable (`sso_caducado`, `sin_credenciales`, `no_conectado`, `no_instalado`, …) que la interfaz traduce en el mensaje de §2.

## 6. Tema y estilo
La interfaz usa los dos colores del logo y derivados, con una **línea de color** (degradado cian → azul → naranja) bajo la cabecera. Los tokens están en `web/css/app.css`:

| Token | Valor | Uso |
|---|---|---|
| Azul marino | `#0a2a5e` | Títulos y texto fuerte |
| Azul principal | `#0751a7` | Botones primarios, enlaces, paso activo |
| Azul oscuro | `#063d96` | Hover y bordes de énfasis |
| Cian | `#03b9ec` | Acentos, foco, inicio del degradado |
| Naranja | `#ff7900` | Acento secundario, indicador de progreso, detalles |
| Naranja oscuro | `#b84f00` | Texto sobre fondo claro (contraste suficiente) |
| Éxito / error / aviso | `#16794a` / `#b3261e` / `#8a5a00` | Estados (independientes de la marca) |

Criterios de UX: contraste AA para texto; el naranja de marca no se usa como fondo de texto blanco; foco visible por teclado; botones grandes; tema claro y oscuro según el sistema; diseño que se adapta a pantallas estrechas; los estados nunca dependen solo del color (llevan icono y texto).

**Iconos** (`web/js/icons.js`): cada etiqueta, botón, casilla, título de sección, pestaña, paso del asistente y entrada de menú lleva un icono, en `cg3 ui` y en `cg3 ui anon`, y un mismo concepto usa el mismo icono en los dos. Son SVG propios de línea (sin librerías ni emojis), toman el color del tema y son decorativos (`aria-hidden`): el texto o el `aria-label` siempre acompaña. Las listas desplegables nativas solo admiten texto, así que el icono va en la etiqueta de la lista. Para agregar un elemento: `field(etiqueta, control, ayuda, 'nombre')`, `icon('nombre')` dentro de `h(...)`, `data-icon="nombre"` en las plantillas HTML, y `setLabel(...)` si después se cambia el texto (`textContent` borraría el icono). `cli/tests/js/icons.test.mjs` dibuja las pantallas y falla si queda un elemento sin icono o se usa un nombre que no existe.

## 7. Notas del asistente (paso 2)
- **Borrador:** vive en `sessionStorage` de la pestaña; sobrevive a recargar la página y a una sesión caducada, y se descarta al cerrar la pestaña.
- **Edición:** el nombre de la tabla no se puede cambiar (es la carpeta de origen y de destino). Lo que el asistente aún no cubre se conserva tal cual, pero **al guardar se regenera el YAML**: los comentarios del archivo original no se conservan.
- **Nueva ingesta:** el asistente fija por defecto el destino, la calidad mínima, las alertas, el cómputo y un `schedule` **deshabilitado**; el esquema de columnas sale de la muestra o se define a mano en el paso Columnas.
- **Validaciones:** nombre de tabla con el patrón del schema y sin duplicar una existente, owner, los 6 tags (sin `CAMBIAR`), layout comprobado con el parser real, al menos un formato y minutos sin cambios válidos.

## 8. Muestra de datos y confirmación de tipos (paso 3)

![Paso 4, Formato y muestra](img/cg3-ui-ingest-f2-w4.png)

![Paso 5, Columnas y tipos](img/cg3-ui-ingest-f2-w5.png)
- **Subida:** el navegador lee el archivo (los primeros 3 MB si es más grande), lo envía en base64 al servidor local y este lo analiza en memoria; no se escribe en disco (salvo un archivo temporal que se borra al validar) ni se envía a AWS. Se descomprime `.gz` con tope de 4 MB; `.zip` se rechaza. Si el archivo llegó cortado se descarta la última línea incompleta. Se avisa del BOM UTF-8, de una sola columna detectada (separador probablemente erróneo) y de filas con distinto número de columnas.
- **Formato:** se aplica lo detectado y cada valor se puede corregir; al cambiar separador, codificación, cabecera o formato de fecha o de timestamp la muestra se vuelve a analizar con ese valor forzado. Los formatos parquet y json no necesitan este paso.
- **Columnas:** cada columna aparece como una tarjeta con nombre (limpio y único), tipo detectado, ejemplos, si admite nulos y un check de **tipo confirmado**. Las columnas propuestas por la muestra empiezan **sin confirmar** y no se puede avanzar hasta confirmarlas (una a una o con «Confirmar todas» tras revisarlas); cambiar el tipo cuenta como confirmación. Las ingestas que se editan ya vienen confirmadas.
- **Ayudas:** se avisa si el tipo elegido no es compatible con los valores de la muestra, se sugiere `decimal(p,s)` para números con decimales, los códigos con ceros a la izquierda (007) se proponen como `string`, y «Probar con la muestra» valida los archivos contra las columnas definidas.
- **Admite nulos:** se deja activado por defecto aunque la muestra no tenga vacíos (una muestra no garantiza los archivos futuros); se puede desactivar columna por columna.
- La muestra vive solo en memoria de la pestaña: al recargar la página hay que volver a subirla (las columnas ya definidas se conservan en el borrador).

## 9. Particiones, destino, calidad y cómputo (paso 4)

![Paso 6, Particiones](img/cg3-ui-ingest-f2-w6.png)

![Paso 7, Destino](img/cg3-ui-ingest-f2-w7.png)

![Paso 8, Calidad](img/cg3-ui-ingest-f2-w8.png)

![Paso 9, Alertas y cómputo](img/cg3-ui-ingest-f2-w9.png)
- **Particiones:** se proponen desde el layout (variables con nombre, o `periodo` si usa `{YYYY}/{MM}/{DD}`). Cada una puede venir de las carpetas, del nombre del archivo (con un patrón que se prueba sobre un nombre de ejemplo) o de una columna elegida de la lista de columnas. Se valida que exista la variable en el layout o la columna, que no haya nombres repetidos y que el patrón compile.
- **Destino:** muestra la ruta real (`s3://<landing>/<prefijo>/<partición>=…`) y la base de Athena del proyecto; compresión, columna de fecha de ingesta y tabla del catálogo. El prefijo es el nombre de la tabla (cambiarlo requiere marcarlo expresamente) y no puede empezar con `cg3/`.
- **Calidad:** perfil de métricas, qué hacer ante una violación (avisar o detener) y las reglas. Los formularios de las 8 reglas salen de los metadatos del servidor (`uiapi.QUALITY_RULES`: etiqueta, ayuda, campos, ejemplo, tipos de columna admitidos); una prueba comprueba que coinciden con el schema y con `semantic_checks`. Las columnas se eligen de las definidas en el paso Columnas (filtradas por tipo, p. ej. `freshness` solo date y timestamp).
- **Alertas, ventana y cómputo:** alertas de fallo y de violación; ventana de ejecución con plantillas de cron (diario, laborables, cada hora, mensual…) o personalizada, zona horaria y aviso destacado si la ingesta está deshabilitada; prioridad, workers, tipo de worker (automático por defecto), clase de ejecución, tiempo máximo y ejecución propia.
- **Cambio de esquema** (`schema_drift`): selector al final del paso Columnas.
- **No cubierto en el asistente** (se conserva si ya existe en la config y se edita en el Editor YAML): `source.exclude_glob`, `source.sla_hour`, `quality.profile_columns`, `format.quote`, `partitions[].date_format` en particiones que no vienen del nombre de archivo y `rule.exact`.
- **Comprobación:** al editar una config existente y recorrer los 10 pasos sin cambiar nada, el borrador resultante es idéntico al original (verificado con `ventas_diarias` en AWS real, solo lectura).

## 10. Modo `cg3 ui anon` (anonimización)

![UI de anonimización: lista de anonimizaciones](img/cg3-ui-anon-f1-w1.png)

![Editor: origen y destino](img/cg3-ui-anon-f2-w1.png)

![Editor: columnas](img/cg3-ui-anon-f2-w2.png)

![Editor: vista previa con llave de demostración](img/cg3-ui-anon-f2-w3.png)

![Editor: validar y desplegar](img/cg3-ui-anon-f2-w4.png)

![Claves](img/cg3-ui-anon-f4-w1.png)

Mismo servidor, token, CSP y `localhost` que `cg3 ui`, pero con otro conjunto de rutas y otra puerta: la conexión comprueba el stack `cg3-anon-<proyecto>-<ambiente>` (buckets, código, recursos y versiones de llave, solo números). `/api/mode` informa el modo; una ruta del otro modo responde `{"code": "modo"}`. Detalle de la API y de las garantías en [docs/13 §9](13-anonimizacion.md). Estado: servidor, API y vistas hechos; probados contra moto y revisados en el navegador (no en AWS real).

| Vista (ruta) | Qué hace |
|---|---|
| Conexión | La misma de `cg3 ui`; comprueba la anonimización instalada y «Continuar» va a Anonimizaciones |
| Anonimizaciones (`#/anonimizaciones`) | Lista de S3 con capa, columnas por acción, versión de llave y estado de particiones (hechas, en curso, reintentando, detenidas); Nueva, Editar, Estado |
| Editor (`#/anon-editor`) | Pestañas: *Origen y destino* (identidad, tags, capa, particiones, marcador, privacidad), *Columnas* (lista blanca con acción, dominio, normalizador, clasificación y tipo; importar de una ingesta, del catálogo o de una muestra; las acciones sugeridas por nombre quedan marcadas hasta que se revisan), *Vista previa* (datos sintéticos o muestra en memoria, llave de demostración), *Despliegue* (validar, plan y DDL, diff, simular, desplegar, historial y restaurar) y *YAML* (opciones avanzadas) |
| Ejecuciones (`#/ejecuciones`) | Estado por partición, «qué haría el trigger ahora», lanzamiento manual (simulación o confirmado, con partición y *forzar*) y últimas corridas (Athena) |
| Claves (`#/claves`) | Versiones, si su lectura está restringida al rol del job y qué versión usa cada anonimización; crear la v1 o rotar exige escribir el nombre del proyecto. **Nunca muestra valores** |

El borrador del editor vive en `sessionStorage` (solo la config, nunca muestras ni llaves). Todo texto dinámico se inserta con `textContent`; una prueba prohíbe `innerHTML` y estilos en línea en este código. Las consultas de estado al abrir la página (`quiet`) ya no muestran el aviso «No hay conexión» antes de conectar.
