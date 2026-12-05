# Diagramas del proyecto: imágenes y prompts para regenerarlas

Las ocho imágenes de [generated_images/](generated_images/) ilustran la documentación y el README principal. Este archivo conserva los **prompts** con los que se generaron, por si hay que rehacerlas tras un cambio de arquitectura. La **fuente de verdad** de cada hecho es `docs/`: si algo cambia, actualice primero el documento y después el prompt.

| # | Imagen | Público | Mensaje en una frase |
|---|---|---|---|
| 1 | [CG3-vista-general.png](generated_images/CG3-vista-general.png) | Directivos y negocio | Los datos originales entran, se protegen y los analistas reciben datos seudonimizados. |
| 2 | [CG3-dato-personal.png](generated_images/CG3-dato-personal.png) | Directivos y negocio | Cada dato personal se elimina o se cambia por un token; el mismo dato da siempre el mismo token. |
| 3 | [CG3-componentes.png](generated_images/CG3-componentes.png) | Arquitectura y seguridad | Dos stacks independientes (ingesta y anonimización) sobre buckets S3 separados por capa. |
| 4 | [CG3-llave-token.png](generated_images/CG3-llave-token.png) | Arquitectura y seguridad | Del secreto por versión al token: solo el rol del job puede leer la llave. |
| 5 | [CG3-publica-particion-anon.png](generated_images/CG3-publica-particion-anon.png) | Arquitectura y seguridad | Del marcador de la partición a la publicación auditada en `analytics`. |
| 6 | [CG3-ciclo-vida-anon.png](generated_images/CG3-ciclo-vida-anon.png) | Data engineers | init → validar → vista previa → desplegar → ejecutar → operar y reprocesar. |
| 7 | [CG3-normalizar-dni-ejemplo.png](generated_images/CG3-normalizar-dni-ejemplo.png) | Data engineers | Cuatro formas de escribir un DNI producen el mismo token; el texto basura queda nulo. |
| 8 | [CG3-plantillas-normalizacion.png](generated_images/CG3-plantillas-normalizacion.png) | Administrador y arquitecto de datos | El catálogo versionado se copia al desplegar; una versión nueva nunca cambia lo ya desplegado. |

## Cómo usarlos

1. Copie **solo el bloque del prompt** (es autosuficiente: ya incluye el estilo común) y genere en formato horizontal 16:9, 2560 × 1440 o más.
2. Revise la imagen: las IA fallan sobre todo en **ortografía de las etiquetas, flechas con el sentido contrario y elementos inventados**. Si falla una, pida solo la corrección («cambia la etiqueta X por …, no toques el resto»).
3. Si deforma el texto, pida el diagrama sin texto y rotule después en una herramienta de diseño.

## Reglas que valen para los ocho

- **Es seudonimización, no anonimato absoluto.** Ningún diagrama debe decir «datos 100 % anónimos», «irreversible» a secas ni «sin riesgo de reidentificación» (`docs/13 §1`, principio 6). Lo correcto: «seudonimizados» y «no se puede revertir sin la llave».
- **Cero datos reales.** Los ejemplos usan personas, documentos y correos inventados (`ana@acme.example`, proyecto `acme-lake`, cuenta `111111111111`). Los tokens que aparecen son de ejemplo, generados con una llave de demostración, no de una llave real.
- **Nunca se dibuja una llave con su valor**, ni un secreto, ni un id de cuenta real.
- **Las etiquetas van en español**, tal como están escritas en cada prompt. Los nombres técnicos (`cg3_anon_<hash8>`, `_CG3_SUCCESS`, `key_version`) se conservan en su forma original.
- **Los diagramas son una foto de la documentación.** Si cambia la arquitectura, actualice primero `docs/` y después el prompt correspondiente; la fuente de verdad de cada hecho está citada en el archivo.

## Paleta y estilo común

| Uso | Color |
|---|---|
| Procesos y cómputo (Lambda, Glue, job) | azul `#1F4E79` |
| Almacenamiento y estado (buckets, logs) | gris `#6B7280` |
| Zona restringida: datos originales con datos personales | naranja `#D97706` |
| Zona publicada: datos seudonimizados | verde `#15803D` |
| Fallos y alertas (solo eso) | rojo `#B91C1C` |

Fondo blanco, íconos planos y simples, sin sombras ni 3D. Los logotipos del proyecto están en [`../logos/`](../logos/) por si quiere incorporarlos a la portada.

## Prompts

### 1. Contexto general

![Contexto general](generated_images/CG3-vista-general.png)

```text
Crea un diagrama de flujo horizontal (formato 16:9, 2560x1440) titulado «Del dato original al dato listo para analizar», para un público directivo sin conocimientos técnicos. Estilo plano y limpio, fondo blanco, tipografía sans-serif grande y legible, íconos simples, sin sombras, sin 3D, sin degradados, sin personas realistas. Todo el texto en español, escrito exactamente como se indica.

Flujo principal de izquierda a derecha, con flechas rectas:
1. Ícono de varios servidores o bases de datos, etiqueta «Sistemas origen».
2. Flecha a un cubo gris, etiqueta «Entrada (input)».
3. Flecha a un engranaje azul, etiqueta «Ingesta». Debajo, en letra pequeña: «Lee, valida y guarda en formato columnar».
4. Flecha a un cubo naranja con un candado, etiqueta «Landing» y debajo «Datos originales (contienen datos personales)».
5. Desde Landing salen dos caminos que llegan a la misma caja azul «Anonimización»:
   - camino 1: flecha directa de Landing a «Anonimización», rótulo «Camino 1».
   - camino 2: de Landing baja una flecha a una caja punteada «Curación externa (opcional)», luego a un cubo naranja punteado con candado «Staging — datos curados (opcional)», y de ahí una flecha a «Anonimización», rótulo «Camino 2».
6. De «Anonimización» sale una flecha a un cubo VERDE, etiqueta «Analytics» y debajo «Datos seudonimizados».
7. De Analytics, una flecha al ícono de un gráfico de barras, etiqueta «Analistas y científicos de datos».

Debajo del flujo, una franja horizontal gris claro etiquetada «Monitoreo y calidad: métricas y alertas», conectada con líneas punteadas a «Ingesta» y a «Anonimización».

Agrupa visualmente Entrada, Ingesta, Landing y Staging en un recuadro de fondo naranja muy claro con el rótulo «Zona restringida: datos originales», y Analytics con su destino en un recuadro de fondo verde muy claro con el rótulo «Zona publicada: datos seudonimizados». Anonimización queda en el borde entre ambas zonas, como una compuerta.

Leyenda pequeña abajo a la derecha: naranja = datos originales, verde = datos seudonimizados, azul = procesos, gris = almacenamiento.

Paleta: azul #1F4E79 para procesos, gris #6B7280 para almacenamiento, naranja #D97706 para la zona restringida, verde #15803D para la zona publicada. Rojo no se usa en este diagrama.
```

No debe aparecer:

- Logotipos de marcas ni nombres de servicios de nube; solo íconos genéricos.
- Las palabras «anónimo», «irreversible» o «100 % seguro»: la capa final es **seudonimizada**.
- Datos reales, nombres de personas, direcciones de correo o números de documento.
- Una flecha de `analytics` hacia atrás (los datos seudonimizados no vuelven al origen).

### 2. La anonimización explicada

![La anonimización explicada](generated_images/CG3-dato-personal.png)

```text
Crea una infografía horizontal (formato 16:9, 2560x1440) titulada «Qué le pasa a un dato personal», para un público directivo sin conocimientos técnicos. Estilo plano y limpio, fondo blanco, tipografía sans-serif grande, íconos simples, sin sombras, sin 3D, sin personas realistas. Todo el texto en español, exactamente como se indica; los datos de las tablas se copian literalmente.

Tres paneles de izquierda a derecha, conectados por flechas anchas, y una franja inferior.

PANEL 1 (recuadro naranja claro, encabezado «1. Datos originales — acceso restringido», con un candado). Una tabla de 2 filas con estas columnas y valores:
| Nombre | DNI | Email | Nacimiento | Ciudad | Monto |
| Ana Pérez Ruiz | 01234567 | ana@acme.example | 1990-04-12 | Lima | 120.50 |
| Luis Soto Vega | 07654321 | luis@acme.example | 1985-11-03 | Cusco | 89.90 |

PANEL 2 (recuadro azul claro, encabezado «2. Una regla para cada columna»). Una lista con la columna a la izquierda y una etiqueta redondeada a la derecha:
- Nombre → «Eliminar» (etiqueta roja suave con una X)
- DNI → «Token» (etiqueta azul con ícono de llave)
- Email → «Token» (etiqueta azul con ícono de llave)
- Nacimiento → «Eliminar» (etiqueta roja suave con una X)
- Ciudad → «Conservar» (etiqueta gris con una marca de verificación)
- Monto → «Conservar» (etiqueta gris con una marca de verificación)
Debajo del panel, un ícono de caja fuerte con una llave y el texto «Llave secreta: solo la usa el proceso, nunca se muestra». Una flecha va de la caja fuerte a las dos filas «Token».

PANEL 3 (recuadro verde claro, encabezado «3. Datos seudonimizados — listos para analizar»). Una tabla de 2 filas con estas columnas y valores:
| persona_id | email_token | Ciudad | Monto |
| 9463cf98… | b27f1e90… | Lima | 120.50 |
| 5d0a7c3e… | 0c4d88a5… | Cusco | 89.90 |
Debajo de la tabla, en letra pequeña: «Tokens de ejemplo».

FRANJA INFERIOR (fondo gris muy claro, tres bloques con íconos):
- Ícono de dos tablas unidas por una flecha: «El mismo DNI siempre da el mismo token: se pueden cruzar tablas sin saber de quién se trata».
- Ícono de un candado cerrado: «Sin la llave secreta no se puede revertir ni recalcular un token».
- Ícono de una advertencia amarilla: «Es seudonimización, no anonimato absoluto: ciudad, fecha o monto combinados aún pueden identificar. Por eso se eliminan o generalizan».

Paleta: naranja #D97706 para datos originales, verde #15803D para datos seudonimizados, azul #1F4E79 para las reglas, gris #6B7280 para texto secundario, rojo suave solo en las etiquetas «Eliminar».
```

No debe aparecer:

- Las palabras «anónimo», «irreversible» a secas, «100 % seguro» o «cifrado» para describir el token (el token es un HMAC, **no** un cifrado que se descifra).
- La llave con un valor, ni caracteres que parezcan una llave real.
- El nombre o el DNI en el Panel 3 (si aparecen, la IA mezcló los paneles).
- Datos reales distintos de los del prompt.

### 3. Componentes en AWS

![Componentes en AWS](generated_images/CG3-componentes.png)

```text
Crea un diagrama de arquitectura horizontal (formato 16:9, 2560x1440) titulado «Componentes de CG3 en AWS», para arquitectos y equipo de seguridad. Estilo plano y técnico, fondo blanco, tipografía sans-serif, íconos genéricos simples (cubo = almacenamiento, engranaje = proceso, llave = secreto, candado = acceso restringido, campana = alerta). No uses logotipos oficiales de nube. Sin sombras, sin 3D. Todo el texto en español, exactamente como se indica; los nombres técnicos se copian tal cual.

Estructura en tres columnas y una franja superior, con flechas rectas y ortogonales (sin cruces innecesarios):

FRANJA SUPERIOR (gris muy claro), «Herramientas locales»: dos cajas «CLI cg3» y «UI web local (localhost)». Una flecha baja de la franja al cubo «artifacts» con la etiqueta «config y código».

COLUMNA IZQUIERDA, recuadro azul muy claro, título «Stack de ingesta · cg3-<proyecto>-<env>»:
- «EventBridge Scheduler (ciclo global)» → «Lambda Planner» → «Job Glue cg3_ingest_<hash8>» → campana «SNS alertas».
- Texto pequeño bajo el Planner: «Agrupa por tags y escribe plan.json».

COLUMNA CENTRAL, recuadro gris muy claro, título «Datos (buckets S3 · <proyecto>-<rol>-<env>)», seis cubos apilados:
- «artifacts» (código y configuración)
- «input» (archivos origen)
- «landing» con candado naranja (datos originales)
- «staging (opcional)» con borde punteado y candado naranja
- «analytics» con borde verde (datos seudonimizados)
- «logs-qa» (estado, métricas, rechazos)

COLUMNA DERECHA, recuadro azul muy claro, título «Stack de anonimización · cg3-anon-<proyecto>-<env>»:
- «EventBridge: marcadores *_SUCCESS» y «Reconcile programado» → «Lambda cg3-anon-trigger» → «Job Glue cg3_anon_<hash8>» → campana «SNS alertas».
- Un bloque «Secrets Manager: una llave por versión» con ícono de llave, con una única flecha dirigida solo al «Job Glue cg3_anon_<hash8>». Junto a la flecha, un candado y el texto «Solo el rol del job lee las llaves».
- Un bloque «KMS: CMK del secreto · CMK de datos» pegado al bloque de Secrets Manager.

Flechas entre columnas (con verbos cortos sobre cada una):
- «input» → «Job Glue cg3_ingest_<hash8>» (leer); el job → «landing» (escribir) y → «logs-qa» (estado y métricas).
- «landing» y «staging» → «Job Glue cg3_anon_<hash8>» (leer).
- «Job Glue cg3_anon_<hash8>» → «analytics» (escribir) y → «logs-qa» (solo cg3/anon/*).
- «artifacts» → «Lambda Planner» y → «Lambda cg3-anon-trigger» (configuración, línea punteada).

Una nota al pie, en un recuadro pequeño: «Los dos stacks son independientes: cada uno con su estado, sus roles y su alerta. Se pueden instalar y operar por separado».

Paleta: azul #1F4E79 procesos, gris #6B7280 almacenamiento, naranja #D97706 candados de datos originales, verde #15803D analytics, rojo #B91C1C solo en las campanas de alerta.
```

No debe aparecer:

- Logotipos o íconos oficiales de proveedores de nube.
- Una flecha del trigger al secreto o a `analytics` (**no tiene acceso**; esto es un punto que Seguridad revisa).
- Una flecha de `analytics` o de los secretos hacia las herramientas locales.
- Ids de cuenta, ARN reales o nombres de buckets reales; solo la forma `<proyecto>-<rol>-<env>`.

### 4. Llaves y aislamiento

![Llaves y aislamiento](generated_images/CG3-llave-token.png)

```text
Crea un diagrama técnico horizontal (formato 16:9, 2560x1440) titulado «De la llave al token: quién puede leer qué», para un público de seguridad y cumplimiento. Estilo plano y sobrio, fondo blanco, tipografía sans-serif, íconos simples (llave, candado, caja fuerte, engranaje). Sin sombras, sin 3D, sin logotipos de marcas. Todo el texto en español, exactamente como se indica; los nombres técnicos se copian tal cual. Nunca dibujes una llave con caracteres visibles: la llave se representa solo con el ícono.

PARTE SUPERIOR (cadena de izquierda a derecha, flechas rectas, cada paso en una caja numerada):
1. Caja gris con ícono de caja fuerte: «Secrets Manager — un secreto por versión de llave» y debajo, en letra pequeña, «cg3/<proyecto>/<env>/anon-master/<n>». Pegada debajo, una caja pequeña «KMS: CMK del secreto» con una línea punteada que dice «cifra».
2. Flecha con candado y la etiqueta «solo el rol del job lo lee» hacia la caja azul «Llave maestra (versión key_version)».
3. Flecha a la caja azul «HKDF-SHA256 — deriva una subllave». A esa caja llega, desde arriba, una caja pequeña «Dominio (ej. persona_id)» y una segunda caja pequeña punteada «+ tabla destino, solo si isolation = table».
4. Flecha a la caja azul «Subllave (una por dominio)».
5. Flecha a la caja azul «HMAC-SHA256». A esta caja llega también, desde abajo, la caja «Valor normalizado (ej. 01234567)».
6. Flecha a una caja VERDE «Token — 64 caracteres hexadecimales».

PARTE INFERIOR IZQUIERDA (recuadro con encabezado «¿Quién puede leer la llave?»), dos columnas:
- Columna «Sí» con marca verde: «Rol del job de anonimización».
- Columna «No» con X roja: «Lambda trigger», «CLI y UI (nunca ven valores de llave)», «Usuarios de analytics».
Nota al pie del recuadro: «Custodios de llaves y consumidores de analytics deben ser roles distintos (práctica de IAM de la organización)».

PARTE INFERIOR CENTRAL (recuadro «Qué cambia el token»), tabla de 3 filas con ícono de marca o X:
- «Mismo dominio y misma versión → mismo token (se pueden cruzar tablas)».
- «Dominio distinto → token distinto».
- «isolation: table → token distinto por tabla (no se pueden cruzar)».

PARTE INFERIOR DERECHA (recuadro «Rotar la llave», tres pasos horizontales con números):
1. «Crear la versión nueva».
2. «Subir key_version en la config».
3. «Reprocesar con --force».
Debajo, con un ícono de advertencia amarilla: «Los tokens cambian. Las anonimizaciones que deban cruzarse usan la misma versión».

Pie de página en letra pequeña: «Desinstalar nunca borra los secretos: sin ellos no se pueden reproducir los tokens publicados».

Paleta: azul #1F4E79 para procesos, gris #6B7280 para almacenamiento, verde #15803D para el token, rojo #B91C1C solo en las X de «No», amarillo de advertencia solo en los dos íconos de advertencia.
```

No debe aparecer:

- Una llave o un token con valor real; el ejemplo `01234567` es un valor ficticio.
- Una flecha del trigger, de la CLI o de la UI hacia el secreto.
- La palabra «cifrado» aplicada al token (el token es un HMAC y no se «descifra»).
- Afirmar que la cuenta raíz queda excluida: en AWS real no está cubierta por la política (`docs/13`, límites).

### 5. Flujo de extremo a extremo

![Flujo de extremo a extremo](generated_images/CG3-publica-particion-anon.png)

```text
Crea un diagrama de secuencia vertical (formato 16:9, 2560x1440) titulado «Cómo se publica una partición anonimizada», para arquitectos y equipo de operación. Estilo plano y técnico, fondo blanco, tipografía sans-serif, íconos genéricos simples, sin sombras, sin 3D, sin logotipos de marcas. Todo el texto en español, exactamente como se indica; los nombres técnicos se copian tal cual.

Siete carriles verticales (cabeceras con ícono, de izquierda a derecha):
1. «Productor (ingesta o curación)» — azul.
2. «S3 origen (landing o staging)» — cubo gris con candado naranja.
3. «Lambda trigger» — azul.
4. «Job Glue de anonimización» — azul.
5. «Secrets Manager» — gris con ícono de llave.
6. «S3 analytics» — cubo verde.
7. «logs-qa (estado)» — cubo gris.

Mensajes numerados (flechas horizontales entre carriles, de arriba hacia abajo), con estas etiquetas exactas:
1. Productor → S3 origen: «Escribe el Parquet por partición».
2. Productor → S3 origen: «Escribe el marcador al final (_CG3_SUCCESS o _SUCCESS)».
3. Sobre el carril del trigger, una nota amarilla: «Se entera por evento de S3 (rápido) o por el reconcile programado (garantía)».
4. Trigger → S3 origen: «Lista y lee la huella del marcador».
5. Trigger → logs-qa: «Compara con el estado y toma el lock».
6. Trigger → Job Glue: «Lanza el job con el plan».
7. Job Glue → Secrets Manager: «Lee la llave de la versión configurada».
8. Job Glue → S3 origen: «Lee la partición».
9. Job Glue → S3 analytics: «Escribe en _cg3_work/<run_id>».
10. Job Glue → S3 analytics: «Audita y lee de vuelta lo escrito».
11. Job Glue → S3 analytics: «Publica la partición y _CG3_SUCCESS».
12. Job Glue → logs-qa: «Guarda estado y métricas, libera el lock».

Agrupa los pasos 9, 10 y 11 con un corchete verde etiquetado «Write-Audit-Publish: solo se publica lo auditado».

Una caja roja clara a la derecha del paso 10, con una flecha punteada desde el paso 10: «Si la auditoría falla: no se publica nada · alerta SNS sin valores · el trigger reintenta con espera (3 intentos)».

Una nota gris al pie: «Una partición sin filas de origen falla: nunca se publica un vacío en silencio».

Paleta: azul #1F4E79 procesos, gris #6B7280 almacenamiento, naranja #D97706 candado de origen, verde #15803D analytics y el corchete, rojo #B91C1C solo en la caja de fallo.
```

No debe aparecer:

- El job escribiendo directamente en la partición final antes de auditar (el orden es: trabajo → auditoría → lectura → publicación).
- Un camino que publique tras una auditoría fallida.
- Valores de datos o de llaves en los mensajes.
- Un SQS, DynamoDB o RDS: la configuración y el estado viven solo en S3.

### 6. Ciclo de vida de un proceso de anonimización

![Ciclo de vida de un proceso de anonimización](generated_images/CG3-ciclo-vida-anon.png)

```text
Crea un diagrama de flujo horizontal (formato 16:9, 2560x1440) titulado «Ciclo de vida de una anonimización», para data engineers. Estilo plano y limpio, fondo blanco, tipografía sans-serif, íconos simples, sin sombras, sin 3D, sin logotipos de marcas. Todo el texto en español, exactamente como se indica; los comandos se escriben en fuente monoespaciada, tal cual.

Dos carriles horizontales (bandas):

CARRIL SUPERIOR, banda gris claro, etiqueta «Administrador — una vez por ambiente»: dos cajas conectadas por una flecha: «cg3 anon bootstrap — instala el stack» → «cg3 anon keys init — crea la versión 1 de la llave». Una flecha punteada sale de la segunda caja hacia el paso «deploy» del carril inferior con la etiqueta «necesario antes de usar columnas hash».

CARRIL INFERIOR, banda azul muy claro, etiqueta «Data engineer — cada proceso», con siete cajas en cadena de izquierda a derecha, cada una con número y comando:
1. «cg3 anon init» con la nota «crea el YAML desde una ingesta, una muestra o una tabla».
2. «Editar la config» con la nota «a mano (YAML) o en la UI: cg3 ui anon».
3. «validate» con la nota «schema y reglas».
4. «plan» con la nota «origen, destino, job y llaves».
5. «preview» con la nota «datos sintéticos, llave de demostración, sin leer datos personales».
6. «deploy» con la nota «escribe en AWS».
7. «run y status» con la nota «automático al llegar el marcador; run sirve para forzar».

Las cajas 1 a 5 llevan un pequeño ícono de laptop con la etiqueta «Local, sin AWS». Las cajas 6 y 7 (y también bootstrap y keys init) llevan un ícono de nube con la etiqueta «Escribe en AWS».

Un candado amarillo sobre los pasos que escriben en AWS, con el texto: «Simula por defecto. Para escribir: --yes».

BUCLE DE CAMBIOS (debajo de la cadena, flecha curva que vuelve de «status» a «Editar la config»), con una caja de decisión «¿Cambió el normalizador, la plantilla o la versión de la llave de una columna hash?»:
- «No» → flecha a «deploy» y la nota «solo aplica a las particiones nuevas».
- «Sí» → caja ámbar «Los tokens cambian: reprocesar con cg3 anon run <nombre> --env <ambiente> --force».

Una pequeña caja lateral «Si algo sale mal: cg3 anon history y cg3 anon rollback restauran una versión anterior de la config».

Paleta: azul #1F4E79 para pasos del data engineer, gris #6B7280 para el administrador, ámbar de advertencia solo en la caja de reprocesar y el candado, verde #15803D solo en una marca de verificación junto a «preview».
```

No debe aparecer:

- Un paso que lea datos personales reales durante `preview` (es sintético).
- `deploy` sin la nota de que simula por defecto y requiere `--yes`.
- Una flecha del data engineer hacia `bootstrap` o `keys init` (son del administrador).
- Comandos inventados; solo los de la lista.

### 7. Cómo se normaliza una columna

![Cómo se normaliza una columna](generated_images/CG3-normalizar-dni-ejemplo.png)

```text
Crea un diagrama explicativo horizontal (formato 16:9, 2560x1440) titulado «Cuatro formas de escribir un DNI, un solo token», para data engineers. Estilo plano y didáctico, fondo blanco, tipografía sans-serif grande; los valores y los nombres de pasos van en fuente monoespaciada, copiados tal cual. Íconos simples, sin sombras, sin 3D, sin logotipos de marcas. Todo el texto en español.

ZONA IZQUIERDA, encabezado «Lo que llega (el mismo DNI, escrito distinto)»: cuatro etiquetas tipo ficha, apiladas, con estos textos exactos:
- « 1234567» (con un espacio al inicio; marca el espacio con un pequeño punto visible y la nota «espacio»)
- «01234567»
- «1234567 » (con un espacio al final; misma marca)
- «12.345.67»
Las cuatro flechas convergen en la tubería central.

ZONA CENTRAL, recuadro azul claro con el encabezado «Normalizador por pasos — plantilla dni_pe, versión 1». Cuatro cajas horizontales conectadas por flechas, cada una con su nombre y una explicación corta debajo:
1. «trim» — «quita espacios de los bordes».
2. «digits» — «deja solo dígitos».
3. «pad_left (ancho 8)» — «completa con ceros a la izquierda».
4. «null_if ^0+$» — «si queda solo ceros, vuelve nulo».
Debajo de la tubería, una flecha verde gruesa con el valor «01234567» en una ficha, etiquetada «Valor normalizado (idéntico para las cuatro entradas)».

ZONA DERECHA: de la ficha «01234567» sale una flecha a una caja azul «HMAC-SHA256 con la subllave del dominio persona_id (key_version 1)» con un pequeño ícono de llave, y de ahí a una ficha VERDE «9463cf98e0e4…» con la etiqueta «Token (ejemplo)». Debajo, en letra pequeña: «Token de ejemplo generado con una llave de demostración, no es una llave real».

FRANJA INFERIOR IZQUIERDA, recuadro ámbar claro con el encabezado «Lo que queda nulo (y no se hashea)»: tres fichas «N/A», «0», «00000000» con una flecha cada una a la ficha gris «nulo». Nota: «Un nulo sigue siendo nulo: no hay token».

FRANJA INFERIOR DERECHA, recuadro rojo muy claro con el encabezado «Sin normalizar»: las cuatro entradas con una flecha cada una a cuatro fichas distintas «a1…», «b2…», «c3…», «d4…» (marcadas como «ejemplo ilustrativo») y la frase «Cuatro tokens distintos para la misma persona: los cruces fallan».

Paleta: azul #1F4E79 para los pasos, verde #15803D para el valor normalizado y el token, gris #6B7280 para nulo, ámbar para el recuadro de nulos, rojo #B91C1C solo en el recuadro «Sin normalizar».
```

No debe aparecer:

- Pasos inventados o en otro orden: es `trim` → `digits` → `pad_left` → `null_if`.
- Un token para `N/A`, `0` o `00000000` (son nulos).
- Presentar `9463cf98e0e4…` como un token real: es un ejemplo con llave de demostración.
- Un dígito verificador: `dni_pe` se maneja **sin** dígito verificador.

### 8. Plantillas de normalización y versiones

![Plantillas de normalización y versiones](generated_images/CG3-plantillas-normalizacion.png)

```text
Crea un diagrama horizontal (formato 16:9, 2560x1440) titulado «Plantillas de normalización: versión fija y copia al desplegar», para administradores y arquitectos de datos. Estilo plano y limpio, fondo blanco, tipografía sans-serif; nombres técnicos y fragmentos de configuración en fuente monoespaciada, copiados tal cual. Íconos simples, sin sombras, sin 3D, sin logotipos de marcas. Todo el texto en español.

PARTE SUPERIOR, cadena de izquierda a derecha con cinco cajas y flechas rectas:
1. Caja gris con ícono de libro, título «Catálogo de plantillas», subtítulo «schema/anon.schema.json — x-normalizer-templates» y una etiqueta con candado «Solo lo edita el administrador o arquitecto de datos». Dentro, tres fichas pequeñas: «dni_pe  v1», «telefono_pe  v1», «rut_cl  v1» y un puntos suspensivos.
2. Caja azul claro «Config del equipo (YAML)» con el fragmento en monoespaciada:
   normalizer:
     template: dni_pe
     version: 1
   y una nota «La versión es obligatoria».
3. Caja azul «cg3 anon deploy» con la nota «expande la plantilla». Una flecha punteada llega a esta caja desde la ficha «dni_pe v1» del catálogo con el rótulo «lee los pasos de esa versión».
4. Caja gris con ícono de cubo «Config en S3» con el fragmento:
   template: dni_pe
   version: 1
   steps: [trim, digits, pad_left, null_if]
   y la nota «copia fija de los pasos».
5. Caja azul con engranaje «Job de anonimización» con la nota «lee solo los pasos copiados». Sobre la flecha entre 4 y 5, un ícono de «catálogo tachado» con el texto «no lee el catálogo» (ni el Planner ni el trigger).

PARTE INFERIOR, franja titulada «Caso: el administrador publica la versión 2» con cuatro pasos numerados horizontales:
1. «El administrador agrega dni_pe v2 al catálogo; v1 no se modifica».
2. «Las configs que usan v1 siguen igual: sus tokens no cambian» (marca verde).
3. «validate avisa: “dni_pe v1 no es la vigente (v2)”» (ícono de aviso amarillo).
4. «Para pasar a v2: cambiar version a 2, deploy y cg3 anon run <nombre> --env <ambiente> --force. Los tokens de esa columna cambian» (ícono de advertencia ámbar).

Una nota lateral con ícono de tijeras: «Cada equipo puede recortar el catálogo y quedarse solo con los países que usa».

Paleta: azul #1F4E79 procesos, gris #6B7280 catálogo y S3, verde #15803D marca de «no cambia», ámbar y amarillo solo en las dos advertencias.
```

No debe aparecer:

- Una flecha del job o del Planner hacia el catálogo.
- Una flecha que modifique la versión 1 al publicar la 2.
- Decir que la versión nueva «se aplica sola»: nunca cambia lo ya desplegado.
- Reglas de validación de un país específico como si fueran oficiales: las plantillas son convenciones del proyecto.

