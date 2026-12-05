# 17. Normalización y plantillas: guía completa

<!-- Generado por docs/tools/generar_17_normalizacion.py: no edite las tablas a mano; edite el script y regenere. -->

> **Para quién es.** Para el **data engineer** que decide cómo se normaliza una columna antes de anonimizarla, y para el **administrador o arquitecto de datos** que crea y mantiene las **plantillas** del catálogo. Complementa [docs/13 §4](13-anonimizacion.md) (referencia corta) y las guías por rol ([docs/15](15-guia-administrador.md), [docs/16](16-guia-data-engineer.md)).
>
> **Cómo leer los ejemplos.** Cada tabla muestra el **valor original** (antes de anonimizar), el **valor normalizado** (lo que entra al HMAC) y el **token** (lo que llega a `analytics`). Los tokens se calcularon con una **llave de demostración de esta documentación** (`sha256("cg3-docs-demo")`, versión 1, aislamiento `project`, tabla `clientes`; **no es una llave real**) y se muestran los primeros 12 caracteres hexadecimales de 64. En su ambiente los tokens serán otros, pero **dos valores que dan el mismo token aquí lo darán allí**. Un valor `null` o que queda vacío se muestra como `nulo`: **no se hashea** y llega nulo a `analytics`.
>
> **Estas salidas no son texto escrito a mano:** las produjo el mismo código que usa el job y las verifica una prueba automática (`cli/tests/test_docs_normalization.py`). Si cambia un paso, esa prueba falla hasta que se actualice este documento.

## Contenido

1. [Qué es normalizar y por qué importa](#1-qué-es-normalizar-y-por-qué-importa)
2. [Reglas que siempre se cumplen](#2-reglas-que-siempre-se-cumplen)
3. [Normalizadores simples](#3-normalizadores-simples)
4. [Los 12 pasos del normalizador por pasos](#4-los-12-pasos-del-normalizador-por-pasos)
5. [Combinaciones: recetas probadas](#5-combinaciones-recetas-probadas)
6. [El orden de los pasos: todas las parejas](#6-el-orden-de-los-pasos-todas-las-parejas)
7. [Lo que no se recomienda hacer](#7-lo-que-no-se-recomienda-hacer)
8. [Plantillas: cómo funcionan](#8-plantillas-cómo-funcionan)
9. [Cómo crear una plantilla (administrador)](#9-cómo-crear-una-plantilla-administrador)
10. [Versionar, migrar y retirar plantillas](#10-versionar-migrar-y-retirar-plantillas)
11. [Cómo usa una plantilla el data engineer](#11-cómo-usa-una-plantilla-el-data-engineer)
12. [Catálogo de referencia con ejemplos](#12-catálogo-de-referencia-con-ejemplos)
13. [Errores de validación y cómo corregirlos](#13-errores-de-validación-y-cómo-corregirlos)
14. [Preguntas frecuentes](#14-preguntas-frecuentes)
15. [Listas de verificación](#15-listas-de-verificación)


## 1. Qué es normalizar y por qué importa

![Cuatro formas de escribir un documento producen el mismo token](assets/diagramas/generated_images/CG3-normalizar-dni-ejemplo.png)

Anonimizar con `hash` convierte un valor en un **token**: `HMAC-SHA256(subllave, valor_normalizado)`. El mismo valor siempre da el mismo token, y eso permite **unir tablas** sin conocer la persona. El problema es que, para el HMAC, **`12345678` y ` 12.345.678` son dos valores distintos**: producen dos tokens distintos y el *join* se rompe sin ningún error.

**Normalizar** es escribir cada valor en una *forma canónica* antes de calcular el token, para que las distintas maneras de escribir lo mismo den **un único token**.

```mermaid
flowchart LR
    V[Valor original<br/>en el origen] --> N[Normalizador<br/>trim, digits, plantilla…]
    N --> E{¿Quedó nulo<br/>o vacío?}
    E -- sí --> NULO[Sale nulo<br/>no se hashea]
    E -- no --> H[HMAC-SHA256<br/>subllave del dominio]
    H --> T[Token de 64 hex<br/>en analytics]
```

Sin normalizador (`none`), tres escrituras del mismo DNI dan tres tokens:

<!-- cg3-ejemplo {"spec": "none", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 12345678"` | `" 12345678"` | `7d558e1a3585…` |
| `"12.345.678"` | `"12.345.678"` | `67f748b62c25…` |
| `"12345678 "` | `"12345678 "` | `89a51ea34245…` |

Con un normalizador adecuado (aquí, los pasos `trim` y `digits`), las cuatro dan el mismo token:

<!-- cg3-ejemplo {"spec": ["trim", "digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 12345678"` | `"12345678"` | `9569b8288e45…` |
| `"12.345.678"` | `"12345678"` | `9569b8288e45…` |
| `"12345678 "` | `"12345678"` | `9569b8288e45…` |

**Regla práctica:** toda columna `hash` que se vaya a **unir** con otra tabla necesita un normalizador. `cg3 anon validate` avisa cuando falta ("hash sin normalizador").


## 2. Reglas que siempre se cumplen

Valen para todos los normalizadores, los pasos y las plantillas. Cada regla tiene su ejemplo.


### 2.1 Nulo y vacío nunca se hashean

Un valor nulo sigue nulo. Un valor que **queda vacío** (después de cualquier paso) pasa a nulo. Nunca se calcula un token de un texto vacío, porque todas las personas sin dato compartirían el mismo token y *se unirían entre sí*.

<!-- cg3-ejemplo {"spec": ["digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `null` | nulo | nulo (no se hashea) |
| `""` | nulo | nulo (no se hashea) |
| `"   "` | nulo | nulo (no se hashea) |
| `"---"` | nulo | nulo (no se hashea) |
| `"N/A"` | nulo | nulo (no se hashea) |
| `"12"` | `"12"` | `257b864d5fe6…` |

`---`, `N/A` y los espacios no tienen dígitos: `digits` los deja vacíos y por eso salen nulos.


### 2.2 En un normalizador por pasos, un vacío en cualquier paso vuelve a ser nulo

Esto evita que un paso posterior "invente" un valor. Aquí `pad_left` no convierte un vacío en `00000000`:

<!-- cg3-ejemplo {"spec": ["digits", {"pad_left": {"width": 8}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `""` | nulo | nulo (no se hashea) |
| `"---"` | nulo | nulo (no se hashea) |
| `"7"` | `"00000007"` | `d695ea56bd43…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |


### 2.3 El orden de los pasos es el orden escrito

Los pasos se aplican de izquierda a derecha. La sección 6 muestra, pareja por pareja, cuándo el orden cambia el resultado.


### 2.4 Mayúsculas, minúsculas y acentos: solo el alfabeto latino, sin normalización Unicode

`lower`/`upper` usan las reglas del motor para el alfabeto latino. **No** se aplica normalización Unicode (NFC/NFKC): una `é` escrita como una sola letra y una `é` escrita como `e` + acento combinado son valores distintos, y `strip_accents` solo conoce las letras precompuestas de su tabla (`áàâäãå éèêë íìîï óòôöõ úùûü ýÿ ç ñ` y sus mayúsculas).

<!-- cg3-ejemplo {"spec": ["strip_accents"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Peña"` | `"Pena"` | `5e244aff01c5…` |
| `"Pérez"` | `"Perez"` | `c943df6669af…` |
| `"Ångström"` | `"Angstrom"` | `f0f07d4eb0d0…` |
| `"e\u0301"` | `"e\u0301"` | `e3b80d0a36e6…` |
| `"日本語"` | `"日本語"` | `370952509842…` |

La `e` con acento combinado (`e` + U+0301) y el texto en japonés **no se tocan**: están fuera de la tabla.


### 2.5 Todo se convierte a texto antes de normalizar

Una columna numérica se convierte a texto con `cast(string)` de Spark. Para enteros no hay sorpresas (`12345678` → `"12345678"`), pero **un `double` se escribe en notación científica** cuando es grande. Comprobado con Spark 3.5.3 local:

| Valor en la columna (tipo) | Texto que ve el normalizador |
|---|---|
| `12345678` (`int`) | `"12345678"` |
| `20240131` (`int`) | `"20240131"` |
| `12345678.0` (`double`) | `"1.2345678E7"` |
| `1.0E10` (`double`) | `"1.0E10"` |
| `true` (`boolean`) | `"true"` |

**Consecuencia:** un documento guardado como `double` se rompe (`1.2345678E7`). Declare identificadores como `string` (o `bigint`/`int` si caben) en el origen o en la ingesta. La vista previa de Python escribe `12345678.0`: con tipos no texto, **la vista previa puede diferir del job**; confíe en el job (o use datos como `string`).


### 2.6 Mismo valor normalizado + mismo dominio + misma llave = mismo token

El token depende de **cuatro cosas**: el valor normalizado, el `domain`, la `key_version` y el aislamiento (`project` o `table`). Cambie cualquiera y cambia el token:

| Cambio | Token (demo) |
|---|---|
| Base: dominio `persona_id`, aislamiento `project` | `9569b8288e45…` |
| Otro dominio: `cliente_id` | `144e1295268b…` |
| Aislamiento `table` en la tabla `clientes` | `07e90ced6817…` |
| Aislamiento `table` en la tabla `ventas` | `0e6bfefc2aab…` |
| Un carácter distinto (`12345679`) | `92750e37cc96…` |

Con aislamiento `project` el token es **el mismo en todas las tablas del proyecto** (permite el *join*); con `table` es distinto en cada tabla (sin *join*, máxima separación). Una diferencia de un solo carácter cambia **todo** el token: no hay tokens "parecidos".


### 2.7 Cambiar la normalización de una columna ya publicada cambia sus tokens

Cambiar los pasos, la plantilla, su versión, el `domain` o la `key_version` de una columna ya publicada **cambia sus tokens**. Las particiones antiguas conservan los tokens viejos y las nuevas llevan los nuevos: **no se unen entre sí** hasta reprocesar todo con `cg3 anon run <nombre> --env <ambiente> --force`. La UI lo avisa ("Cambia los tokens de esta columna"). Ver [sección 10](#10-versionar-migrar-y-retirar-plantillas).


### 2.8 Las expresiones regulares son de Java

Los pasos `replace` y `null_if` (con `pattern`) y el normalizador `regex` los ejecuta **Spark (Java)** en el job. La vista previa y `cg3 anon preview` los evalúan con Python. Para patrones simples coinciden; para los complejos, pruebe en ambos. Diferencias a recordar: los grupos con nombre son `(?<nombre>…)` en Java (no `(?P<nombre>…)`, que se rechaza), la referencia al grupo en el reemplazo es `$1` (no `\1`), `(?s)` hace que `.` incluya saltos de línea, y las banderas como `(?i)` deben ir **al comienzo** del patrón (Python rechaza `^(?i)…`).


## 3. Normalizadores simples

Se escriben como un texto (`normalizer: digits`) o un objeto (`phone`, `regex`). Son la forma más corta cuando una sola regla basta. Si necesita dos o más reglas, use una lista de pasos ([sección 4](#4-los-12-pasos-del-normalizador-por-pasos)) o una plantilla.


### 3.1 `none`

No normaliza: el valor se hashea tal cual (solo nulo y vacío siguen siendo nulos). **Es el valor por defecto y casi nunca lo que quiere** para identificadores.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: none}
```

<!-- cg3-ejemplo {"spec": "none", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 12345678"` | `" 12345678"` | `7d558e1a3585…` |
| `""` | nulo | nulo (no se hashea) |


### 3.2 `trim`

Quita espacios en blanco **de los bordes** (incluye tabulaciones, saltos de línea y los espacios Unicode: `U+00A0`, `U+2003`, `U+3000`…). No toca los espacios del interior.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: trim}
```

<!-- cg3-ejemplo {"spec": "trim", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"  Ana Ruiz  "` | `"Ana Ruiz"` | `a73dcb0c6ce7…` |
| `"\tAna\n"` | `"Ana"` | `35a1025aa370…` |
| `"\u00a012345\u00a0"` | `"12345"` | `fcc299a36b29…` |
| `"Ana  Ruiz"` | `"Ana  Ruiz"` | `c3800247a6fc…` |


### 3.3 `lower`

Todo a minúsculas.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: lower}
```

<!-- cg3-ejemplo {"spec": "lower", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"JUAN.PEREZ"` | `"juan.perez"` | `967651a1f0c2…` |
| `"Juan Pérez"` | `"juan pérez"` | `fc2504367968…` |
| `"ÑANDÚ"` | `"ñandú"` | `306e6bbd873c…` |


### 3.4 `upper`

Todo a mayúsculas.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: upper}
```

<!-- cg3-ejemplo {"spec": "upper", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ab-123"` | `"AB-123"` | `5611c149bb3a…` |
| `"Juan Pérez"` | `"JUAN PÉREZ"` | `c63ec1a8bbf0…` |
| `"ñandú"` | `"ÑANDÚ"` | `27d2b6a0a450…` |


### 3.5 `digits`

Deja **solo los dígitos 0-9**; todo lo demás se elimina (letras, signos, espacios).

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: digits}
```

<!-- cg3-ejemplo {"spec": "digits", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678-9"` | `"123456789"` | `04cb74b00fea…` |
| `"+51 987 654 321"` | `"51987654321"` | `c09ca585460c…` |
| `"DNI: 4567"` | `"4567"` | `295786f2ab24…` |
| `"ABC"` | nulo | nulo (no se hashea) |


### 3.6 `alnum_upper`

Deja solo letras A-Z y dígitos (sin acentos ni `ñ`: los caracteres no ASCII **se eliminan**) y lo pasa a mayúsculas. Es el normalizador clásico para códigos y placas.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: alnum_upper}
```

<!-- cg3-ejemplo {"spec": "alnum_upper", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ab-123 xy"` | `"AB123XY"` | `f68eff0d2f10…` |
| `"12.345.678-k"` | `"12345678K"` | `367ea166431a…` |
| `"Peña-01"` | `"PEA01"` | `0a0145423d82…` |
| `"***"` | nulo | nulo (no se hashea) |


### 3.7 `email`

`trim` + `lower`. **No** quita puntos, `+etiquetas` ni cambia dominios: `juan.perez@x.com` y `juanperez@x.com` siguen siendo personas distintas.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: email}
```

<!-- cg3-ejemplo {"spec": "email", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"  Juan.Perez@Example.COM "` | `"juan.perez@example.com"` | `0cacfd19ece6…` |
| `"juan.perez@example.com"` | `"juan.perez@example.com"` | `0cacfd19ece6…` |
| `"juan.perez+promo@example.com"` | `"juan.perez+promo@example.com"` | `aeaf3670a8aa…` |


### 3.8 `phone`

Deja solo dígitos, quita un `00` inicial (prefijo internacional de marcado) y, **si indica `default_country_code` y `national_length`**, antepone el código de país a los números que tengan exactamente esa longitud (los locales). Sirve para unificar `987654321` con `+51 987 654 321`. Con `national_length` sin `default_country_code` la validación falla.

**Sin parámetros** (solo dígitos y quitar `00`):

<!-- cg3-ejemplo {"spec": {"type": "phone"}, "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"51987654321"` | `c09ca585460c…` |
| `"0051987654321"` | `"51987654321"` | `c09ca585460c…` |
| `"987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"(01) 234-5678"` | `"012345678"` | `893b2a8c7f66…` |

**Con `default_country_code: "51"` y `national_length: 9`** (los números de 9 dígitos reciben el 51):

<!-- cg3-columna -->
```yaml
- {name: telefono, action: hash, domain: telefono, classification: pii, normalizer: {type: phone, default_country_code: '51', national_length: 9}}
```

<!-- cg3-ejemplo {"spec": {"type": "phone", "default_country_code": "51", "national_length": 9}, "dominio": "telefono"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"51987654321"` | `2b2f17f4501a…` |
| `"0051987654321"` | `"51987654321"` | `2b2f17f4501a…` |
| `"987654321"` | `"51987654321"` | `2b2f17f4501a…` |
| `"987-654-321"` | `"51987654321"` | `2b2f17f4501a…` |
| `"(01) 234-5678"` | `"51012345678"` | `111e0c12f5f6…` |
| `"+34 612 345 678"` | `"34612345678"` | `4da1fe5d8f81…` |

Limitaciones: `phone` antepone el código a **cualquier** número de exactamente 9 dígitos. Por eso el fijo `(01) 234-5678` (que con el 0 inicial tiene 9 dígitos) también recibe el `51` (`51012345678`), y un número español escrito **sin** prefijo lo recibiría igual (el de la última fila no, porque ya trae `34`). Para reglas por país use las plantillas `telefono_*` ([sección 12](#12-catálogo-de-referencia-con-ejemplos)).


### 3.9 `regex`

Un solo `regexp_replace` de Java: `pattern` (obligatorio) y `replace` (por defecto vacío; `$1` referencia grupos). Úselo solo si ninguna combinación de pasos sirve: **un normalizador por pasos con `replace` hace lo mismo y se puede combinar**.

<!-- cg3-columna -->
```yaml
- {name: codigo, action: hash, domain: persona_id, classification: pii, normalizer: {type: regex, pattern: ^CL-, replace: ''}}
```

<!-- cg3-ejemplo {"spec": {"type": "regex", "pattern": "^CL-", "replace": ""}, "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"CL-00123"` | `"00123"` | `11667481dfb2…` |
| `"CL-ABC"` | `"ABC"` | `b17958498486…` |
| `"PE-00123"` | `"PE-00123"` | `f9db6e092e5e…` |
| `"cl-00123"` | `"cl-00123"` | `210608bf6eb6…` |

Distingue mayúsculas: `cl-00123` no coincide. Para ignorar mayúsculas use `(?i)` en el patrón o pase antes por `upper` en un normalizador por pasos.

<!-- cg3-ejemplo {"spec": {"type": "regex", "pattern": "([0-9]{3})-([0-9]{4})", "replace": "$1$2"}, "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"555-1234"` | `"5551234"` | `989ea90c541e…` |
| `"555 1234"` | `"555 1234"` | `c74223f08099…` |
| `"5551234"` | `"5551234"` | `989ea90c541e…` |

`$1$2` junta los dos grupos.


## 4. Los 12 pasos del normalizador por pasos

Un normalizador por pasos es una **lista**; cada paso es un nombre o un objeto con **una sola clave**. Hasta 12 pasos. Se aplican en orden y un vacío en cualquier punto sale nulo.

```yaml
normalizer:
  - trim                                  # paso sin argumentos: solo el nombre
  - digits
  - {pad_left: {width: 8}}               # paso con argumentos: un objeto de UNA clave
  - {null_if: {values: ["0"], pattern: "^0+$"}}
```

| Paso | Argumentos | Qué hace |
|---|---|---|
| `trim` | — | Quita espacios (incluye Unicode) de los bordes |
| `lower` | — | Minúsculas |
| `upper` | — | Mayúsculas |
| `digits` | — | Solo dígitos 0-9 |
| `alnum` | — | Solo letras A-Z/a-z y dígitos; **no cambia** mayúsculas ni minúsculas; elimina acentos y `ñ` (caracteres no ASCII) |
| `strip_leading_zeros` | — | Quita ceros iniciales; un valor solo de ceros queda `0` (no se vacía) |
| `strip_accents` | — | Cambia letras acentuadas por la base (`á→a`, `ñ→n`, `ç→c`); lo que no está en la tabla no se toca |
| `pad_left` | `width` (1-64), `char` (una letra o dígito; por defecto `0`) | Rellena a la izquierda hasta `width`; **nunca recorta** |
| `take_last` | entero 1-64 | Se queda con los últimos *n* caracteres (si es más corto, no cambia) |
| `take_first` | entero 1-64 | Se queda con los primeros *n* caracteres |
| `replace` | `pattern` (1-200 caracteres), `with` (por defecto vacío) | Reemplazo con regex de Java (`$1` en `with`) |
| `null_if` | lista de textos, u objeto con `values` (hasta 50 textos de 1-64 caracteres) y/o `pattern` | Vuelve **nulo** el valor si coincide **exactamente** con alguno de `values` o si el `pattern` encuentra coincidencia |


### 4.1 trim

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim]}
```

<!-- cg3-ejemplo {"spec": ["trim"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"  12345 "` | `"12345"` | `fcc299a36b29…` |
| `"\t12345\n"` | `"12345"` | `fcc299a36b29…` |
| `"12 345"` | `"12 345"` | `8b64ac7e6ac7…` |
| `" "` | nulo | nulo (no se hashea) |

Los espacios del interior no se tocan (`12 345` queda igual). Un valor de solo espacios queda vacío → nulo.


### 4.2 lower

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [lower]}
```

<!-- cg3-ejemplo {"spec": ["lower"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ABC-Def"` | `"abc-def"` | `86aee430b019…` |
| `"ÑANDÚ"` | `"ñandú"` | `306e6bbd873c…` |
| `"123"` | `"123"` | `93b9b08066f0…` |


### 4.3 upper

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [upper]}
```

<!-- cg3-ejemplo {"spec": ["upper"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"abc-Def"` | `"ABC-DEF"` | `3be82b5faa0b…` |
| `"ñandú"` | `"ÑANDÚ"` | `27d2b6a0a450…` |
| `"123"` | `"123"` | `93b9b08066f0…` |


### 4.4 digits

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [digits]}
```

<!-- cg3-ejemplo {"spec": ["digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"(01) 234-5678"` | `"012345678"` | `893b2a8c7f66…` |
| `"ABC-123"` | `"123"` | `93b9b08066f0…` |
| `"٣٤٥"` | nulo | nulo (no se hashea) |

Solo los dígitos ASCII `0-9` cuentan: los dígitos de otros alfabetos (`٣٤٥`, árabe) **se eliminan**.


### 4.5 alnum

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [alnum]}
```

<!-- cg3-ejemplo {"spec": ["alnum"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ab-12 Cd"` | `"ab12Cd"` | `a90eb53a7a6e…` |
| `"José-01"` | `"Jos01"` | `73dd138b8a3b…` |
| `"A_B.C"` | `"ABC"` | `b17958498486…` |

`José` pierde la `é` porque no es ASCII: use `strip_accents` **antes** (sección 6).


### 4.6 strip_leading_zeros

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [strip_leading_zeros]}
```

<!-- cg3-ejemplo {"spec": ["strip_leading_zeros"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"000123"` | `"123"` | `93b9b08066f0…` |
| `"0"` | `"0"` | `b729dda75f07…` |
| `"000"` | `"0"` | `b729dda75f07…` |
| `"100"` | `"100"` | `cbd795625610…` |
| `"0a0"` | `"a0"` | `c81534f0f823…` |
| `"00 12"` | `" 12"` | `6c3a98c53f10…` |

`000` y `0` quedan en `0` (nunca se vacía un valor formado solo por ceros). Combínelo con `null_if` si `0` es basura.


### 4.7 strip_accents

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [strip_accents]}
```

<!-- cg3-ejemplo {"spec": ["strip_accents"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Peña"` | `"Pena"` | `5e244aff01c5…` |
| `"ÁÉÍÓÚ"` | `"AEIOU"` | `4a9aa1b845d4…` |
| `"Çatalhöyük"` | `"Catalhoyuk"` | `116456664e44…` |
| `"Zoë"` | `"Zoe"` | `3eb3480f6582…` |


### 4.8 pad_left (ancho 8, relleno 0)

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{pad_left: {width: 8}}]}
```

<!-- cg3-ejemplo {"spec": [{"pad_left": {"width": 8}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"123"` | `"00000123"` | `2bb38644de91…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `"123456789"` | `"123456789"` | `04cb74b00fea…` |
| `""` | nulo | nulo (no se hashea) |

Solo rellena: `123456789` (más largo que 8) queda intacto, no se recorta. Un vacío sigue vacío → nulo.


### 4.9 pad_left con `char`

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{pad_left: {width: 6, char: X}}]}
```

<!-- cg3-ejemplo {"spec": [{"pad_left": {"width": 6, "char": "X"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"123"` | `"XXX123"` | `5f5652a405e9…` |
| `"AB"` | `"XXXXAB"` | `1adaffbc5cb8…` |

`char` es una sola letra o dígito.


### 4.10 take_last: 4

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{take_last: 4}]}
```

<!-- cg3-ejemplo {"spec": [{"take_last": 4}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"123456789"` | `"6789"` | `8294ed9717e3…` |
| `"123"` | `"123"` | `93b9b08066f0…` |
| `"1234"` | `"1234"` | `b18b6553be68…` |

Un valor de 4 o menos caracteres no cambia.


### 4.11 take_first: 3

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{take_first: 3}]}
```

<!-- cg3-ejemplo {"spec": [{"take_first": 3}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"123456789"` | `"123"` | `93b9b08066f0…` |
| `"12"` | `"12"` | `257b864d5fe6…` |
| `"abc"` | `"abc"` | `c3fe0d707c9e…` |


### 4.12 replace: quitar todo lo que no sea dígito

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{replace: {pattern: '[^0-9]', with: ''}}]}
```

<!-- cg3-ejemplo {"spec": [{"replace": {"pattern": "[^0-9]", "with": ""}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12-34 x"` | `"1234"` | `b18b6553be68…` |
| `"abc"` | nulo | nulo (no se hashea) |

`with` vacío = quitar. Si el resultado queda vacío, sale nulo.


### 4.13 replace: espacios repetidos a uno

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{replace: {pattern: \s+, with: ' '}}]}
```

<!-- cg3-ejemplo {"spec": [{"replace": {"pattern": "\\s+", "with": " "}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Ana    Ruiz"` | `"Ana Ruiz"` | `a73dcb0c6ce7…` |
| `"Ana Ruiz"` | `"Ana Ruiz"` | `a73dcb0c6ce7…` |
| `"Ana\t\tRuiz"` | `"Ana Ruiz"` | `a73dcb0c6ce7…` |

`\s+` en Java incluye tabulaciones y saltos de línea.


### 4.14 replace con grupos (`$1-$2`)

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{replace: {pattern: '^(\d{3})(\d{4})$', with: $1-$2}}]}
```

<!-- cg3-ejemplo {"spec": [{"replace": {"pattern": "^(\\d{3})(\\d{4})$", "with": "$1-$2"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"5551234"` | `"555-1234"` | `eaff8e30d585…` |
| `"55512345"` | `"55512345"` | `36e9802221b5…` |

El segundo valor tiene 8 dígitos y no coincide con el patrón: queda igual.


### 4.15 null_if con lista de valores

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{null_if: ['0', N/A]}]}
```

<!-- cg3-ejemplo {"spec": [{"null_if": ["0", "N/A"]}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0"` | nulo | nulo (no se hashea) |
| `"N/A"` | nulo | nulo (no se hashea) |
| `"n/a"` | `"n/a"` | `e2a0781fb30d…` |
| `"00"` | `"00"` | `2918a3fce2de…` |
| `"123"` | `"123"` | `93b9b08066f0…` |

Compara **exactamente**: `n/a` y `00` **no** coinciden (use `lower` antes, o `pattern`).


### 4.16 null_if con pattern

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{null_if: {pattern: ^0+$}}]}
```

<!-- cg3-ejemplo {"spec": [{"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0"` | nulo | nulo (no se hashea) |
| `"000000"` | nulo | nulo (no se hashea) |
| `"0123"` | `"0123"` | `558b83fa4f40…` |
| `"123"` | `"123"` | `93b9b08066f0…` |

`^0+$`: solo ceros. `0123` no coincide.


### 4.17 null_if con `values` y `pattern` a la vez

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [{null_if: {values: [SIN DATO], pattern: ^-+$}}]}
```

<!-- cg3-ejemplo {"spec": [{"null_if": {"values": ["SIN DATO"], "pattern": "^-+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"SIN DATO"` | nulo | nulo (no se hashea) |
| `"---"` | nulo | nulo (no se hashea) |
| `"sin dato"` | `"sin dato"` | `2cbcfb1788e4…` |
| `"-"` | nulo | nulo (no se hashea) |

Se anula si cumple **cualquiera** de las dos condiciones.


## 5. Combinaciones: recetas probadas

Patrones que se repiten. Cada receta indica **cuándo usarla**, la secuencia (con el *porqué* de su orden) y ejemplos con valores sucios reales.


### 5.1 Identificador numérico con separadores

**Cuándo:** DNI, cédula, cuenta: llega con puntos, guiones o espacios.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, digits]}
```

<!-- cg3-ejemplo {"spec": ["trim", "digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678"` | `"12345678"` | `9569b8288e45…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 12-345-678 "` | `"12345678"` | `9569b8288e45…` |
| `"DNI 12345678"` | `"12345678"` | `9569b8288e45…` |

Orden: `trim` primero es redundante aquí (`digits` ya quita los espacios) pero deja la intención clara; `digits` hace el trabajo.


### 5.2 Identificador numérico con ceros a la izquierda que a veces se pierden

**Cuándo:** Una hoja de cálculo le quitó el cero a `01234567`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, digits, {pad_left: {width: 8}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "digits", {"pad_left": {"width": 8}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"01234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"1234567"` | `"01234567"` | `9463cf98e0e4…` |
| `" 1234567 "` | `"01234567"` | `9463cf98e0e4…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |

`pad_left` va **después** de `digits`: primero se limpia, luego se rellena.


### 5.3 Igual que 5.2, pero ceros y basura son nulos

**Cuándo:** El origen usa `0` o `00000000` para "sin dato".

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, digits, {null_if: {pattern: ^0+$}}, {pad_left: {width: 8}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "digits", {"null_if": {"pattern": "^0+$"}}, {"pad_left": {"width": 8}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"01234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"1234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"00000000"` | nulo | nulo (no se hashea) |
| `"N/A"` | nulo | nulo (no se hashea) |
| `""` | nulo | nulo (no se hashea) |

`null_if` va **antes** de `pad_left`. Con `pattern: "^0+$"` también funcionaría después, pero con `values: ["0"]` no, porque `pad_left` ya habría convertido `0` en `00000000` (ver 6.2.1 y 7.9).


### 5.4 Identificador con ceros que a veces sobran

**Cuándo:** Unas fuentes guardan `0012345`, otras `12345`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, digits, strip_leading_zeros, {null_if: {pattern: ^0+$}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0012345"` | `"12345"` | `fcc299a36b29…` |
| `"12345"` | `"12345"` | `fcc299a36b29…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"000"` | nulo | nulo (no se hashea) |

`strip_leading_zeros` deja `0` en los ceros puros; `null_if` los convierte en nulo.


### 5.5 Identificador alfanumérico con dígito verificador (RUT)

**Cuándo:** `12.345.678-k`, `12345678K`, `012345678-K`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, alnum, upper, strip_leading_zeros, {null_if: {pattern: ^0+$}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "alnum", "upper", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678-k"` | `"12345678K"` | `367ea166431a…` |
| `"12345678K"` | `"12345678K"` | `367ea166431a…` |
| `"012345678-K"` | `"12345678K"` | `367ea166431a…` |
| `"0-0"` | nulo | nulo (no se hashea) |

No use `digits`: perdería la `K`. `upper` va antes o después de `alnum` indistintamente; `strip_leading_zeros` va después de `alnum` para que los guiones no estorben.


### 5.6 Código alfanumérico (producto, placa, póliza)

**Cuándo:** `ab-123 xy`, `AB123XY`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, alnum, upper]}
```

<!-- cg3-ejemplo {"spec": ["trim", "alnum", "upper"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ab-123 xy"` | `"AB123XY"` | `f68eff0d2f10…` |
| `"AB123XY"` | `"AB123XY"` | `f68eff0d2f10…` |
| `" Ab_123.Xy "` | `"AB123XY"` | `f68eff0d2f10…` |

El normalizador simple `alnum_upper` hace lo mismo en una línea.


### 5.7 Nombre completo (si de verdad debe unirse por nombre)

**Cuándo:** Con tildes, mayúsculas y espacios dobles. **Poco recomendable como llave** (ver 7.13), pero a veces no hay otra.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, strip_accents, lower, {replace: {pattern: \s+, with: ' '}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "strip_accents", "lower", {"replace": {"pattern": "\\s+", "with": " "}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"  José  Peña "` | `"jose pena"` | `b9ef8206d9ea…` |
| `"JOSE PENA"` | `"jose pena"` | `b9ef8206d9ea…` |
| `"jose peña"` | `"jose pena"` | `b9ef8206d9ea…` |
| `"José\tPeña"` | `"jose pena"` | `b9ef8206d9ea…` |

`strip_accents` antes de `lower` (da igual el orden entre ambos aquí) y el `replace` al final, cuando ya no hay mayúsculas.


### 5.8 Correo electrónico

**Cuándo:** Mayúsculas y espacios.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: email}
```

<!-- cg3-ejemplo {"spec": "email", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Juan.Perez@Example.com"` | `"juan.perez@example.com"` | `0cacfd19ece6…` |
| `" juan.perez@example.com "` | `"juan.perez@example.com"` | `0cacfd19ece6…` |
| `"JUAN.PEREZ@EXAMPLE.COM"` | `"juan.perez@example.com"` | `0cacfd19ece6…` |

Con el normalizador simple `email` basta; no intente "unificar" los puntos de Gmail.


### 5.9 Teléfono móvil de un solo país con y sin prefijo

**Cuándo:** `+51 987 654 321`, `987654321`, `0051 987654321`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, digits, {replace: {pattern: '^(00)?51(?=[0-9]{9}$)', with: ''}}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "digits", {"replace": {"pattern": "^(00)?51(?=[0-9]{9}$)", "with": ""}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"0051987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"987-654-321"` | `"987654321"` | `a31b1c1ce3a3…` |

El `replace` usa una **búsqueda hacia delante** `(?=[0-9]{9}$)`: solo quita el `51` cuando lo que sigue son exactamente 9 dígitos.


### 5.10 Teléfono: últimos N dígitos (solo si sabe que es seguro)

**Cuándo:** Todos los números son del mismo país y llegan con prefijos variables.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [digits, {take_last: 9}]}
```

<!-- cg3-ejemplo {"spec": ["digits", {"take_last": 9}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"0051987654321"` | `"987654321"` | `a31b1c1ce3a3…` |

Riesgo de colisión si hay números de otros países: ver 7.4.


### 5.11 IMEI / IMSI

**Cuándo:** Dígitos de longitud fija; a veces con guiones o espacios.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [digits, {null_if: {pattern: ^0+$}}]}
```

<!-- cg3-ejemplo {"spec": ["digits", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"35-209900-176148-1"` | `"352099001761481"` | `32cb64170422…` |
| `"352099001761481"` | `"352099001761481"` | `32cb64170422…` |
| `"000000000000000"` | nulo | nulo (no se hashea) |

No use `take_first`/`take_last` para "corregir" la longitud: oculta datos corruptos (ver 7.5).


### 5.12 Valor que viene con texto basura

**Cuándo:** El origen escribe `SIN DATO`, `N/A`, `-`, `NULL`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, upper, {null_if: [SIN DATO, N/A, 'NULL', '-']}]}
```

<!-- cg3-ejemplo {"spec": ["trim", "upper", {"null_if": ["SIN DATO", "N/A", "NULL", "-"]}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"sin dato"` | nulo | nulo (no se hashea) |
| `" N/A "` | nulo | nulo (no se hashea) |
| `"n/a"` | nulo | nulo (no se hashea) |
| `"Null"` | nulo | nulo (no se hashea) |
| `"-"` | nulo | nulo (no se hashea) |
| `"ABC"` | `"ABC"` | `b17958498486…` |

`upper` **antes** de `null_if`: `null_if` compara exacto y distingue mayúsculas.


### 5.13 Documento de un país con prefijo de tipo

**Cuándo:** `DNI-12345678`, `12345678`.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, {replace: {pattern: '(?i)^DNI-?', with: ''}}, digits]}
```

<!-- cg3-ejemplo {"spec": ["trim", {"replace": {"pattern": "(?i)^DNI-?", "with": ""}}, "digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"DNI-12345678"` | `"12345678"` | `9569b8288e45…` |
| `"dni 12345678"` | `"12345678"` | `9569b8288e45…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |

El `(?i)` va **dentro** del patrón y **al comienzo** (`(?i)^DNI-?`): Java lo acepta en cualquier posición, pero la vista previa (Python) rechaza una bandera global que no esté al inicio (`^(?i)…` da error).


### 5.14 Código de cliente con ceros significativos

**Cuándo:** Los ceros **sí** importan (`007` ≠ `7`): solo limpia separadores y mayúsculas.

<!-- cg3-columna -->
```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: [trim, alnum, upper]}
```

<!-- cg3-ejemplo {"spec": ["trim", "alnum", "upper"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"cli-007"` | `"CLI007"` | `9152cb062037…` |
| `"CLI007"` | `"CLI007"` | `9152cb062037…` |
| `"cli-7"` | `"CLI7"` | `336491d4dc1f…` |

No agregue `strip_leading_zeros`: `CLI007` y `CLI7` serían la misma persona.


## 6. El orden de los pasos: todas las parejas

Dos pasos pueden **conmutar** (da igual el orden) o **no** (el resultado cambia). Esta sección compara **las 66 parejas** de 12 pasos representativos sobre un corpus de prueba. Cuando el orden importa, la tabla muestra **una entrada concreta** y los dos resultados; cuando no se encontró diferencia en el corpus, se indica "no" (eso no es una demostración matemática, pero el corpus incluye espacios, acentos, ceros, texto y vacíos).

<!-- cg3-orden-pasos {"trim": "trim", "lower": "lower", "upper": "upper", "digits": "digits", "alnum": "alnum", "strip_leading_zeros": "strip_leading_zeros", "strip_accents": "strip_accents", "pad_left(8)": {"pad_left": {"width": 8}}, "take_last(5)": {"take_last": 5}, "take_first(3)": {"take_first": 3}, "replace(-→_)": {"replace": {"pattern": "-", "with": "_"}}, "null_if(0,N/A)": {"null_if": ["0", "N/A"]}} -->
<!-- cg3-orden-corpus ["  Ab-0012 ", "ÁÉ 0099", "000", "0", "12345678901", "a.b-c", "N/A", "0-0", "ñandú 007", "n/a", "  ", "x"] -->
| Paso A | Paso B | ¿Importa el orden? | Entrada | A luego B | B luego A |
|---|---|---|---|---|---|
| `trim` | `lower` | no | — | — | — |
| `trim` | `upper` | no | — | — | — |
| `trim` | `digits` | no | — | — | — |
| `trim` | `alnum` | no | — | — | — |
| `trim` | `strip_leading_zeros` | no | — | — | — |
| `trim` | `strip_accents` | no | — | — | — |
| `trim` | `pad_left(8)` | **Sí** | `"  Ab-0012 "` | `"0Ab-0012"` | `"Ab-0012"` |
| `trim` | `take_last(5)` | **Sí** | `"  Ab-0012 "` | `"-0012"` | `"0012"` |
| `trim` | `take_first(3)` | **Sí** | `"  Ab-0012 "` | `"Ab-"` | `"A"` |
| `trim` | `replace(-→_)` | no | — | — | — |
| `trim` | `null_if(0,N/A)` | no | — | — | — |
| `lower` | `upper` | **Sí** | `"  Ab-0012 "` | `"  AB-0012 "` | `"  ab-0012 "` |
| `lower` | `digits` | no | — | — | — |
| `lower` | `alnum` | no | — | — | — |
| `lower` | `strip_leading_zeros` | no | — | — | — |
| `lower` | `strip_accents` | no | — | — | — |
| `lower` | `pad_left(8)` | no | — | — | — |
| `lower` | `take_last(5)` | no | — | — | — |
| `lower` | `take_first(3)` | no | — | — | — |
| `lower` | `replace(-→_)` | no | — | — | — |
| `lower` | `null_if(0,N/A)` | **Sí** | `"N/A"` | `"n/a"` | nulo |
| `upper` | `digits` | no | — | — | — |
| `upper` | `alnum` | no | — | — | — |
| `upper` | `strip_leading_zeros` | no | — | — | — |
| `upper` | `strip_accents` | no | — | — | — |
| `upper` | `pad_left(8)` | no | — | — | — |
| `upper` | `take_last(5)` | no | — | — | — |
| `upper` | `take_first(3)` | no | — | — | — |
| `upper` | `replace(-→_)` | no | — | — | — |
| `upper` | `null_if(0,N/A)` | **Sí** | `"n/a"` | nulo | `"N/A"` |
| `digits` | `alnum` | no | — | — | — |
| `digits` | `strip_leading_zeros` | **Sí** | `"  Ab-0012 "` | `"12"` | `"0012"` |
| `digits` | `strip_accents` | no | — | — | — |
| `digits` | `pad_left(8)` | **Sí** | `"  Ab-0012 "` | `"00000012"` | `"0012"` |
| `digits` | `take_last(5)` | no | — | — | — |
| `digits` | `take_first(3)` | **Sí** | `"  Ab-0012 "` | `"001"` | nulo |
| `digits` | `replace(-→_)` | no | — | — | — |
| `digits` | `null_if(0,N/A)` | no | — | — | — |
| `alnum` | `strip_leading_zeros` | **Sí** | `"ÁÉ 0099"` | `"99"` | `"0099"` |
| `alnum` | `strip_accents` | **Sí** | `"ÁÉ 0099"` | `"0099"` | `"AE0099"` |
| `alnum` | `pad_left(8)` | **Sí** | `"  Ab-0012 "` | `"00Ab0012"` | `"Ab0012"` |
| `alnum` | `take_last(5)` | **Sí** | `"  Ab-0012 "` | `"b0012"` | `"0012"` |
| `alnum` | `take_first(3)` | **Sí** | `"  Ab-0012 "` | `"Ab0"` | `"A"` |
| `alnum` | `replace(-→_)` | no | — | — | — |
| `alnum` | `null_if(0,N/A)` | **Sí** | `"N/A"` | `"NA"` | nulo |
| `strip_leading_zeros` | `strip_accents` | no | — | — | — |
| `strip_leading_zeros` | `pad_left(8)` | **Sí** | `"ÁÉ 0099"` | `"0ÁÉ 0099"` | `"ÁÉ 0099"` |
| `strip_leading_zeros` | `take_last(5)` | **Sí** | `"  Ab-0012 "` | `"0012 "` | `"12 "` |
| `strip_leading_zeros` | `take_first(3)` | no | — | — | — |
| `strip_leading_zeros` | `replace(-→_)` | no | — | — | — |
| `strip_leading_zeros` | `null_if(0,N/A)` | **Sí** | `"000"` | nulo | `"0"` |
| `strip_accents` | `pad_left(8)` | no | — | — | — |
| `strip_accents` | `take_last(5)` | no | — | — | — |
| `strip_accents` | `take_first(3)` | no | — | — | — |
| `strip_accents` | `replace(-→_)` | no | — | — | — |
| `strip_accents` | `null_if(0,N/A)` | no | — | — | — |
| `pad_left(8)` | `take_last(5)` | **Sí** | `"  Ab-0012 "` | `"0012 "` | `"0000012 "` |
| `pad_left(8)` | `take_first(3)` | **Sí** | `"  Ab-0012 "` | `"  A"` | `"00000  A"` |
| `pad_left(8)` | `replace(-→_)` | no | — | — | — |
| `pad_left(8)` | `null_if(0,N/A)` | **Sí** | `"0"` | `"00000000"` | nulo |
| `take_last(5)` | `take_first(3)` | **Sí** | `"  Ab-0012 "` | `"001"` | `"  A"` |
| `take_last(5)` | `replace(-→_)` | no | — | — | — |
| `take_last(5)` | `null_if(0,N/A)` | no | — | — | — |
| `take_first(3)` | `replace(-→_)` | no | — | — | — |
| `take_first(3)` | `null_if(0,N/A)` | no | — | — | — |
| `replace(-→_)` | `null_if(0,N/A)` | no | — | — | — |

**Resumen:** de 66 parejas, el orden **importa en 22** y no se encontró diferencia en 44. Conclusión práctica: los pasos que solo "limpian" (`trim`, `digits`, `alnum`, `strip_accents`) conmutan casi siempre entre sí (la excepción obvia es `lower`/`upper`: el último gana), pero **cualquier paso que mire el contenido** (`null_if`, `replace`, `pad_left`, `take_*`, `strip_leading_zeros`) **depende de lo que hizo el paso anterior**.


### 6.1 Orden recomendado

Cuando dude, use este orden. Casi siempre funciona:

```mermaid
flowchart LR
    A[1. Limpiar bordes<br/>trim] --> B[2. Unificar<br/>lower / upper /<br/>strip_accents]
    B --> C[3. Quitar ruido<br/>digits / alnum / replace]
    C --> D[4. Ajustar forma<br/>strip_leading_zeros /<br/>take_* / pad_left]
    D --> E[5. Anular basura<br/>null_if]
```

Excepción: `null_if` va **antes** de `pad_left` si lo que quiere anular son ceros (`0`), porque `pad_left` los convierte en `0000…`. Si anula con `pattern: "^0+$"` también funciona después. Regla simple: **anule la basura lo antes que pueda**, justo después de limpiar.


### 6.2 Cinco órdenes que dan resultados distintos (con ejemplos completos)


### 6.2.1 `pad_left` antes o después de `null_if`

**A → B:** `[{pad_left: {width: 8}}, {null_if: ['0']}]` &nbsp;&nbsp; **B → A:** `[{null_if: ['0']}, {pad_left: {width: 8}}]`

<!-- cg3-orden-caso {"a": {"pad_left": {"width": 8}}, "b": {"null_if": ["0"]}} -->
| Valor original | A luego B | B luego A |
|---|---|---|
| `"0"` | `"00000000"` | nulo |
| `"7"` | `"00000007"` | `"00000007"` |
| `"00"` | `"00000000"` | `"00000000"` |

pad_left → null_if: `0` se rellena a `00000000` y `null_if ["0"]` ya no lo encuentra. null_if → pad_left: `0` se anula.


### 6.2.2 `alnum` antes o después de `strip_accents`

**A → B:** `[alnum, strip_accents]` &nbsp;&nbsp; **B → A:** `[strip_accents, alnum]`

<!-- cg3-orden-caso {"a": "alnum", "b": "strip_accents"} -->
| Valor original | A luego B | B luego A |
|---|---|---|
| `"Peña"` | `"Pea"` | `"Pena"` |
| `"José"` | `"Jos"` | `"Jose"` |
| `"Muñoz"` | `"Muoz"` | `"Munoz"` |

alnum → strip_accents: `alnum` elimina `ñ`/`é` (no son ASCII) y `strip_accents` ya no encuentra qué cambiar: `Peña` → `Pea`. strip_accents → alnum conserva las letras base.


### 6.2.3 `take_last` antes o después de `digits`

**A → B:** `[{take_last: 4}, digits]` &nbsp;&nbsp; **B → A:** `[digits, {take_last: 4}]`

<!-- cg3-orden-caso {"a": {"take_last": 4}, "b": "digits"} -->
| Valor original | A luego B | B luego A |
|---|---|---|
| `"12-34-56"` | `"456"` | `"3456"` |
| `"ab12"` | `"12"` | `"12"` |
| `"1234567"` | `"4567"` | `"4567"` |

take_last → digits: toma 4 caracteres **con** guiones y luego quita lo no numérico (quedan 2 o 3 dígitos). digits → take_last: toma 4 dígitos.


### 6.2.4 `upper` antes o después de un `replace` sensible a mayúsculas

**A → B:** `[upper, {replace: {pattern: ^DNI, with: ''}}]` &nbsp;&nbsp; **B → A:** `[{replace: {pattern: ^DNI, with: ''}}, upper]`

<!-- cg3-orden-caso {"a": "upper", "b": {"replace": {"pattern": "^DNI", "with": ""}}} -->
| Valor original | A luego B | B luego A |
|---|---|---|
| `"dni123"` | `"123"` | `"DNI123"` |
| `"DNI123"` | `"123"` | `"123"` |
| `"Dni123"` | `"123"` | `"DNI123"` |

El patrón `^DNI` solo reconoce mayúsculas. Si `upper` va después, `dni123` no se limpia.


### 6.2.5 `strip_leading_zeros` antes o después de `pad_left`

**A → B:** `[strip_leading_zeros, {pad_left: {width: 6}}]` &nbsp;&nbsp; **B → A:** `[{pad_left: {width: 6}}, strip_leading_zeros]`

<!-- cg3-orden-caso {"a": "strip_leading_zeros", "b": {"pad_left": {"width": 6}}} -->
| Valor original | A luego B | B luego A |
|---|---|---|
| `"000123"` | `"000123"` | `"123"` |
| `"123"` | `"000123"` | `"123"` |
| `"7"` | `"000007"` | `"7"` |

strip → pad: `000123` → `123` → `000123` (se vuelve a rellenar: ancho fijo de 6). pad → strip: el `strip` deshace el relleno y queda `123` (o `7`): **se pierde el ancho fijo**.


## 7. Lo que no se recomienda hacer

Cada punto muestra **qué se escribió, qué pasa con datos reales y por qué es un problema**. Los dos daños más graves son: **falsos positivos** (dos personas distintas con el mismo token, que se *unen* sin serlo) y **falsos negativos** (la misma persona con tokens distintos, que **no** se une). Un falso positivo es peor: genera datos erróneos sin que nadie lo note.


### 7.1 `hash` sin normalizador en un identificador que se va a unir

**Escrito:** `normalizer: none`

<!-- cg3-ejemplo {"spec": "none", "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 12345678"` | `" 12345678"` | `7d558e1a3585…` |
| `"12.345.678"` | `"12.345.678"` | `67f748b62c25…` |
| `"12345678 "` | `"12345678 "` | `89a51ea34245…` |

**Problema:** Cuatro formas de escribir la misma persona dan cuatro tokens: el *join* entre tablas pierde filas **sin avisar**.

**Mejor:** una plantilla del catálogo o `[trim, digits]`.


### 7.2 `digits` en un código alfanumérico

**Escrito:** `normalizer: [digits]`

<!-- cg3-ejemplo {"spec": ["digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"CLI-00123"` | `"00123"` | `11667481dfb2…` |
| `"PRV-00123"` | `"00123"` | `11667481dfb2…` |
| `"ADM-00123"` | `"00123"` | `11667481dfb2…` |

**Problema:** Los tres códigos pertenecen a **entidades distintas** pero quedan igual (`00123`) y comparten token: **falso positivo**.

**Mejor:** `[trim, alnum, upper]` (conserva las letras).


### 7.3 `strip_leading_zeros` donde los ceros son significativos

**Escrito:** `normalizer: [strip_leading_zeros]`

<!-- cg3-ejemplo {"spec": ["strip_leading_zeros"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"007"` | `"7"` | `16140315e193…` |
| `"7"` | `"7"` | `16140315e193…` |
| `"0007"` | `"7"` | `16140315e193…` |
| `"00"` | `"0"` | `b729dda75f07…` |

**Problema:** `007` (agente 7 de la sede 00) y `7` quedan igual: **falso positivo**. Úselo solo si sabe que los ceros son relleno (cédulas, DNI numéricos).

**Mejor:** `[trim, alnum, upper]` si los ceros cuentan.


### 7.4 `take_last` para "arreglar" prefijos de teléfono

**Escrito:** `normalizer: [digits, {take_last: 9}]`

<!-- cg3-ejemplo {"spec": ["digits", {"take_last": 9}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"+34 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"+57 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"987654321"` | `"987654321"` | `a31b1c1ce3a3…` |

**Problema:** Los números de **Perú, España y Colombia** que terminan igual comparten token: **falso positivo entre países**. Solo es seguro si todos los números son del mismo país.

**Mejor:** la plantilla `telefono_<país>` (quita solo el prefijo de ese país) o una regla que quite `51` solo cuando sobran 9 dígitos.


### 7.5 `take_first` o `take_last` para forzar una longitud

**Escrito:** `normalizer: [digits, {take_first: 10}]`

<!-- cg3-ejemplo {"spec": ["digits", {"take_first": 10}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"20123456789"` | `"2012345678"` | `f0f2cc73b92e…` |
| `"20123456780"` | `"2012345678"` | `f0f2cc73b92e…` |
| `"2012345678"` | `"2012345678"` | `f0f2cc73b92e…` |

**Problema:** Dos RUC distintos (`…789` y `…780`) quedan en `2012345678`: **falso positivo**. Además, un valor corrupto de longitud errónea se mezcla con uno válido.

**Mejor:** no recorte; deje que los valores inválidos den tokens propios (o anúlelos con `null_if`).


### 7.6 `lower` en identificadores que distinguen mayúsculas

**Escrito:** `normalizer: [lower]`

<!-- cg3-ejemplo {"spec": ["lower"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"aB3xK9"` | `"ab3xk9"` | `01447146026d…` |
| `"AB3XK9"` | `"ab3xk9"` | `01447146026d…` |
| `"ab3xk9"` | `"ab3xk9"` | `01447146026d…` |

**Problema:** Los tres son identificadores **distintos** (base62, tokens de sesión, claves) pero comparten token: **falso positivo**.

**Mejor:** no normalice mayúsculas si el identificador las distingue (`none` o `trim`).


### 7.7 `replace` demasiado amplio

**Escrito:** `normalizer: [{replace: {pattern: '0', with: ''}}]`

<!-- cg3-ejemplo {"spec": [{"replace": {"pattern": "0", "with": ""}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"1001"` | `"11"` | `ca5104035480…` |
| `"11"` | `"11"` | `ca5104035480…` |
| `"10"` | `"1"` | `9a003137a322…` |
| `"0"` | nulo | nulo (no se hashea) |

**Problema:** Quitar **todos** los ceros mezcla `1001` con `11` y `10` con `1`: **falso positivo**, y `0` queda nulo.

**Mejor:** pregunte qué ceros sobran (los iniciales: `strip_leading_zeros`).


### 7.8 `replace` que lo borra todo

**Escrito:** `normalizer: [{replace: {pattern: .*, with: ''}}]`

<!-- cg3-ejemplo {"spec": [{"replace": {"pattern": ".*", "with": ""}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | nulo | nulo (no se hashea) |
| `"abc"` | nulo | nulo (no se hashea) |
| `""` | nulo | nulo (no se hashea) |

**Problema:** Todo queda vacío → **todas las filas salen nulas**: se pierde la columna entera sin ningún error. Compruebe siempre con la vista previa.


### 7.9 `pad_left` antes de `null_if` con valores exactos

**Escrito:** `normalizer: [{pad_left: {width: 8}}, {null_if: ['0']}]`

<!-- cg3-ejemplo {"spec": [{"pad_left": {"width": 8}}, {"null_if": ["0"]}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0"` | `"00000000"` | `1b6a299be436…` |
| `"7"` | `"00000007"` | `d695ea56bd43…` |
| `"00000000"` | `"00000000"` | `1b6a299be436…` |

**Problema:** El `0` se rellena a `00000000` y `null_if ["0"]` no lo reconoce: **todos los `0` comparten un token** (todas las personas sin dato "se unen").

**Mejor:** primero `null_if`, luego `pad_left` (o `null_if` con `pattern: "^0+$"`).


### 7.10 `null_if` con valores que distinguen mayúsculas

**Escrito:** `normalizer: [{null_if: [N/A, SIN DATO]}]`

<!-- cg3-ejemplo {"spec": [{"null_if": ["N/A", "SIN DATO"]}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"N/A"` | nulo | nulo (no se hashea) |
| `"n/a"` | `"n/a"` | `e2a0781fb30d…` |
| `"Sin dato"` | `"Sin dato"` | `9c3ccdf8a8f2…` |
| `"SIN DATO"` | nulo | nulo (no se hashea) |

**Problema:** `n/a` y `Sin dato` **no** se anulan y reciben un token compartido por todas las filas con ese texto.

**Mejor:** `[trim, upper, {null_if: [...]}]`.


### 7.11 `alnum` antes de `strip_accents`

**Escrito:** `normalizer: [alnum, strip_accents]`

<!-- cg3-ejemplo {"spec": ["alnum", "strip_accents"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Peña"` | `"Pea"` | `a7075c94fbf1…` |
| `"Pea"` | `"Pea"` | `a7075c94fbf1…` |
| `"Muñoz"` | `"Muoz"` | `0dd4846af65c…` |
| `"Muoz"` | `"Muoz"` | `0dd4846af65c…` |

**Problema:** `alnum` elimina la `ñ` y deja `Pea`/`Muoz`: `Peña` y `Pea` (otra persona) comparten token: **falso positivo**.

**Mejor:** `strip_accents` primero: `[strip_accents, alnum]` da `Pena`/`Munoz`.


### 7.12 `alnum` sobre correos

**Escrito:** `normalizer: [alnum, lower]`

<!-- cg3-ejemplo {"spec": ["alnum", "lower"], "dominio": "email"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"juan.perez@example.com"` | `"juanperezexamplecom"` | `2a8ad27c4951…` |
| `"juanperez@example.com"` | `"juanperezexamplecom"` | `2a8ad27c4951…` |
| `"juan_perez@example.com"` | `"juanperezexamplecom"` | `2a8ad27c4951…` |
| `"juan.perez@example.org"` | `"juanperezexampleorg"` | `34625b01c50b…` |

**Problema:** Los puntos y guiones del correo **distinguen** personas (`juan.perez` ≠ `juanperez`), pero `alnum` los borra: tres personas distintas comparten token. (El dominio `.org` queda distinto solo porque es otra palabra.)

**Mejor:** el normalizador simple `email` (solo `trim` + `lower`).


### 7.13 Hashear nombres y apellidos como si fueran identificadores

**Escrito:** `normalizer: [trim, strip_accents, lower]`

<!-- cg3-ejemplo {"spec": ["trim", "strip_accents", "lower"], "dominio": "nombre"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"Juan Pérez"` | `"juan perez"` | `bf250d8f9fbc…` |
| `"juan perez"` | `"juan perez"` | `bf250d8f9fbc…` |
| `"Juan  Pérez"` | `"juan  perez"` | `7f6da435cb25…` |
| `"Juan Perez Soto"` | `"juan perez soto"` | `5c49009a4a90…` |

**Problema:** Dos personas pueden llamarse igual (**homónimos**: falso positivo) y una persona se escribe de muchas formas (falso negativo, como `Juan  Pérez` con dos espacios). Un nombre **no es un identificador**: use el documento.

**Mejor:** unir por documento; si no hay otra llave, acepte que el resultado es aproximado y documéntelo.


### 7.14 Normalizadores distintos para el mismo dominio en tablas distintas

**Escrito:** `normalizer: [digits]`

<!-- cg3-ejemplo {"spec": ["digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678"` | `"12345678"` | `9569b8288e45…` |

**Problema:** Si la tabla A usa `digits` y la tabla B usa `none` para el **mismo dominio**, el mismo documento da dos tokens y el *join* falla (ver abajo).

**Mejor:** una **plantilla** del catálogo en todas las tablas del dominio.

Comparación del mismo valor `12.345.678` con dos normalizadores en el mismo dominio:

| Tabla | Normalizador | Token (demo) |
|---|---|---|
| `clientes` | `digits` | `9569b8288e45…` |
| `ventas` | `none` | `67f748b62c25…` |


### 7.15 Más pasos de los necesarios

Agregar pasos "por si acaso" no daña, pero oculta la intención y complica los cambios futuros. Estas dos secuencias dan **exactamente** lo mismo:

<!-- cg3-ejemplo {"spec": ["trim", "trim", "digits", "digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"  12.345 "` | `"12345"` | `fcc299a36b29…` |
| `"A1B2"` | `"12"` | `257b864d5fe6…` |

`digits` ya quita los espacios y se aplica una sola vez: basta `[digits]`.


### 7.16 Hashear datos de pocos valores posibles

Sexo, estado civil, `activo/inactivo`, país, departamento: con tan pocos valores, un token **se descubre por frecuencia** (el token más frecuente es probablemente el valor más frecuente) aunque no se conozca la llave. La normalización no arregla esto. Use `keep` (si no es sensible), `redact` o generalice.

<!-- cg3-ejemplo {"spec": ["trim", "upper"], "dominio": "sexo"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"M"` | `"M"` | `94ef12b8b556…` |
| `"F"` | `"F"` | `faae24372d7a…` |
| `"M"` | `"M"` | `94ef12b8b556…` |
| `"M"` | `"M"` | `94ef12b8b556…` |
| `"F"` | `"F"` | `faae24372d7a…` |

Observe que `M` aparece 3 veces con el mismo token: quien vea la tabla ve la distribución sin conocer la llave.


### 7.17 Expresiones regulares con retroceso catastrófico

Patrones como `(a+)+$` pueden tardar un tiempo exponencial con ciertos textos. La vista previa corta a los 10 segundos con un error; **en el job de Glue no hay ese tope**, y una sola fila problemática puede detener el procesamiento. Escriba patrones simples, anclados y sin cuantificadores anidados; prefiera los pasos (`digits`, `alnum`, `trim`…) a una regex.


### 7.18 Cambiar una plantilla o un paso "en caliente"

Editar los pasos de una columna ya anonimizada, o cambiar la versión de su plantilla, cambia los tokens y rompe los *joins* con lo ya publicado hasta reprocesar todo. Planifíquelo ([sección 10](#10-versionar-migrar-y-retirar-plantillas)).


### 7.19 Normalizar columnas `double`

Un `double` se convierte a texto como `1.2345678E7` ([sección 2.5](#25-todo-se-convierte-a-texto-antes-de-normalizar)). Un `digits` sobre ese texto da `123456787`: un identificador **incorrecto sin ningún error**. Declare los identificadores como `string`.

<!-- cg3-ejemplo {"spec": ["digits"], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"1.2345678E7"` | `"123456787"` | `4c70b79a313f…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |

La primera fila es lo que vería un `double` de valor `12345678.0` convertido a texto por Spark.


### 7.20 Probar solo con los valores "bonitos"

Pruebe siempre con **valores sucios reales**: vacíos, espacios, ceros, `N/A`, acentos, mayúsculas, prefijos y valores muy largos o cortos. La UI tiene "Probar con valores de ejemplo" y el CLI `cg3 anon preview`.


## 8. Plantillas: cómo funcionan

![Plantillas versionadas del catálogo](assets/diagramas/generated_images/CG3-plantillas-normalizacion.png)

Una **plantilla** es una secuencia de pasos con **nombre** (alias) y **versión**, publicada en un catálogo único. En lugar de que cada equipo escriba su propia secuencia para el DNI de Perú, todos escriben `normalizer: {template: dni_pe, version: 1}` y **todos normalizan igual**. Por eso dos tablas de equipos distintos pueden unirse por DNI.

```mermaid
sequenceDiagram
    participant ADM as Administrador / arquitecto
    participant SCH as anon.schema.json (catálogo)
    participant DE as Data engineer
    participant CLI as cg3 anon deploy / UI
    participant S3 as Config en S3
    participant JOB as Job de anonimización
    ADM->>SCH: crea dni_pe v1 (pasos + ejemplos)
    DE->>CLI: normalizer: {template: dni_pe, version: 1}
    CLI->>SCH: busca dni_pe v1
    CLI->>S3: sube la config con los pasos COPIADOS
    JOB->>S3: lee la config (no lee el catálogo)
    JOB->>JOB: aplica los pasos y calcula el token
```

**Propiedades que importan:**

| Propiedad | Qué significa en la práctica |
|---|---|
| **Alias + versión fija** | La config declara `{template, version}`. Una versión nueva **nunca** se aplica sola |
| **Los pasos se copian al desplegar** | Lo desplegado no cambia aunque el catálogo cambie después; el job no necesita el catálogo |
| **Una versión publicada no se modifica** | Un cambio de regla es una versión nueva (`2`); las viejas se conservan |
| **Solo el administrador edita el catálogo** | El data engineer **elige**, no edita; si necesita algo propio, usa pasos propios |
| **Cada versión trae ejemplos** | Las pruebas verifican que los ejemplos, la referencia de Python y Spark den lo mismo |
| **Cada equipo puede recortar el catálogo** | Borrar las plantillas de países que no usa es seguro (ver [sección 10.4](#104-recortar-el-catálogo-por-país)) |


### 8.1 Dónde vive el catálogo

En `schema/anon.schema.json`, en la clave de nivel superior **`x-normalizer-templates`**. Es JSON; cada entrada es un alias:

```json
{
  "x-normalizer-templates": {
    "dni_pe": {
      "pais": "PE",
      "tipo": "documento",
      "descripcion": "DNI de Perú (8 dígitos, siempre sin dígito verificador). Quita separadores y rellena con ceros a la izquierda; ceros o texto sin dígitos quedan nulos.",
      "current": 1,
      "versions": {
        "1": {
          "steps": [
            "trim",
            "digits",
            {
              "pad_left": {
                "width": 8
              }
            },
            {
              "null_if": {
                "pattern": "^0+$"
              }
            }
          ],
          "examples": [
            [
              "12345678",
              "12345678"
            ],
            [
              " 1234567",
              "01234567"
            ],
            [
              "01234567",
              "01234567"
            ]
          ]
        }
      }
    }
  }
}
```

| Campo | Obligatorio | Qué es |
|---|---|---|
| *clave* (`dni_pe`) | sí | **Alias**: minúsculas, dígitos y `_`; empieza con letra; entre 2 y 41 caracteres. Convención: `<qué>_<país>` |
| `pais` | sí | Código ISO de 2 letras en mayúsculas (`PE`) o vacío (`""`) para plantillas genéricas |
| `tipo` | sí | `documento` o `telefono` (la UI lo muestra; puede añadir otros) |
| `descripcion` | sí | Una o dos frases: **qué formato asume**, qué hace y **qué no cubre**. La UI la muestra |
| `current` | sí | Número de la versión vigente: la que ofrece la UI. Debe existir en `versions` |
| `versions` | sí | Objeto `"1"`, `"2"`… (consecutivas, sin saltos) |
| `versions.N.steps` | sí | Lista de pasos (1 a 12), la misma sintaxis que `normalizer: [...]` |
| `versions.N.examples` | sí | Lista de `[entrada, salida]`; `null` en la salida = nulo. **Al menos uno** |


### 8.2 Cómo se ve en la config del data engineer

Antes de desplegar, lo que escribe la persona:

```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: {template: dni_pe, version: 1}}
```

Lo que `deploy` sube a S3 (los pasos copiados; **no se escribe a mano**):

```yaml
- name: documento
  action: hash
  domain: persona_id
  classification: pii
  normalizer:
    template: dni_pe
    version: 1
    steps:
    - trim
    - digits
    - pad_left: {width: 8}
    - null_if: {pattern: ^0+$}
```

Si alguien altera esos `steps` a mano, `cg3 anon validate` lo rechaza ("los pasos guardados no coinciden…").


## 9. Cómo crear una plantilla (administrador)

Quién: el **administrador o arquitecto de datos**. Dónde: `schema/anon.schema.json`, clave `x-normalizer-templates`. Cuándo: cuando un tipo de dato (documento, teléfono…) lo usan **varios equipos** y deben normalizarlo igual.


### 9.1 Método en siete pasos

```mermaid
flowchart TD
    A[1. Reunir variantes reales<br/>muestras de cada fuente] --> B[2. Definir la forma canónica<br/>una sola escritura]
    B --> C[3. Elegir los pasos<br/>orden: limpiar, unificar,<br/>forma, anular basura]
    C --> D[4. Probar con valores sucios<br/>vista previa / Probar]
    D --> E{¿Hay falsos<br/>positivos o negativos?}
    E -- sí --> C
    E -- no --> F[5. Escribir ejemplos<br/>y descripción con supuestos]
    F --> G[6. Revisión con el equipo<br/>del país y de datos]
    G --> H[7. Publicar versión 1<br/>y avisar a los equipos]
```

1. **Reunir variantes reales.** Pida a cada equipo 20-50 valores *sucios* reales (con espacios, separadores, ceros perdidos, basura). No diseñe con datos de ejemplo bonitos.
2. **Definir la forma canónica.** Decida la escritura única: p. ej. "DNI = 8 dígitos con ceros a la izquierda, sin separadores". Anote qué hace con lo que no encaja (nulo o se deja).
3. **Elegir los pasos** siguiendo el orden recomendado de la [sección 6.1](#61-orden-recomendado).
4. **Probar con valores sucios** en la UI ("Probar con valores de ejemplo") o con el CLI, buscando **falsos positivos** (dos personas distintas con el mismo resultado) y **falsos negativos** (la misma persona con resultados distintos).
5. **Escribir descripción y ejemplos.** La descripción dice **qué asume** ("siempre sin dígito verificador", "solo el número, sin anexo") y **qué no cubre**. Los ejemplos incluyen casos felices, valores sucios, nulos y basura.
6. **Revisar** con alguien que conozca el formato (el equipo del país) y con un data engineer.
7. **Publicar** como versión `"1"`, con `"current": 1`, y avisar a los equipos.


### 9.2 Ejemplo completo A: documento de identidad (creado desde cero)

**Caso didáctico** (no está en el catálogo): la cédula de identidad de Uruguay, 7 u 8 dígitos con dígito verificador, escrita como `1.234.567-8`. Las fuentes del ejemplo la entregan siempre **con** el verificador.

**Paso 1-2: variantes y forma canónica.** Llegan `1.234.567-8`, `12345678`, ` 1 234 567 8 `, `01234567-8`, `0`, `S/D`. Forma canónica: solo dígitos, sin ceros a la izquierda; basura = nulo.

**Paso 3: pasos.** Limpiar (`trim`, `digits`) → forma (`strip_leading_zeros`) → anular basura (`null_if`).

**Paso 4: prueba con valores sucios.**

<!-- cg3-ejemplo {"spec": ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"1.234.567-8"` | `"12345678"` | `9569b8288e45…` |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 1 234 567 8 "` | `"12345678"` | `9569b8288e45…` |
| `"01234567-8"` | `"12345678"` | `9569b8288e45…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"S/D"` | nulo | nulo (no se hashea) |
| `""` | nulo | nulo (no se hashea) |

**Paso 5-7: la entrada del catálogo.**

```json
{
  "ci_uy": {
    "pais": "UY",
    "tipo": "documento",
    "descripcion": "Cédula de identidad de Uruguay con dígito verificador: solo dígitos, sin ceros a la izquierda. Asume siempre con verificador; ceros o texto sin dígitos quedan nulos.",
    "current": 1,
    "versions": {
      "1": {
        "steps": [
          "trim",
          "digits",
          "strip_leading_zeros",
          {
            "null_if": {
              "pattern": "^0+$"
            }
          }
        ],
        "examples": [
          [
            "1.234.567-8",
            "12345678"
          ],
          [
            " 1 234 567 8 ",
            "12345678"
          ],
          [
            "01234567-8",
            "12345678"
          ],
          [
            "0",
            null
          ],
          [
            "S/D",
            null
          ]
        ]
      }
    }
  }
}
```

<!-- cg3-plantilla-ejemplo {"alias": "ci_uy", "steps": ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "examples": [["1.234.567-8", "12345678"], [" 1 234 567 8 ", "12345678"], ["01234567-8", "12345678"], ["0", null], ["S/D", null]]} -->


### 9.3 Ejemplo completo B: teléfono (creado desde cero)

**Caso didáctico:** teléfono de Bolivia: móvil de 8 dígitos que empieza con 6 o 7 (`+591 7xxxxxxx`) y fijos de 7-8 dígitos. Se espera **solo el número, sin anexo**. Forma canónica: los 8 dígitos del móvil, sin prefijo.

**Pasos:** `trim` → `digits` → quitar `591` (con `00` opcional) **solo si lo que sigue son 8 dígitos** → anular ceros.

<!-- cg3-ejemplo {"spec": ["trim", "digits", {"replace": {"pattern": "^(00)?591(?=[0-9]{8}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "telefono"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+591 7123 4567"` | `"71234567"` | `6f54b6235ee1…` |
| `"00591 71234567"` | `"71234567"` | `6f54b6235ee1…` |
| `"71234567"` | `"71234567"` | `6f54b6235ee1…` |
| `"7 123 4567"` | `"71234567"` | `6f54b6235ee1…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"591"` | `"591"` | `0a41e440f28e…` |

El último valor, `591`, es demasiado corto para tener prefijo + número: se deja tal cual (`591`). Si **no** quiere que un valor así tenga token, agregue `{null_if: {pattern: "^.{1,5}$"}}` y documéntelo.

<!-- cg3-plantilla-ejemplo {"alias": "telefono_bo", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?591(?=[0-9]{8}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "examples": [["+591 7123 4567", "71234567"], ["00591 71234567", "71234567"], ["71234567", "71234567"], ["0", null]]} -->


### 9.4 Ejemplo completo C: código alfanumérico donde los ceros importan

**Caso didáctico:** código de póliza `POL-00123` (los ceros **son** significativos). Solo se limpian separadores y mayúsculas. **No** se usa `strip_leading_zeros`.

<!-- cg3-ejemplo {"spec": ["trim", "alnum", "upper"], "dominio": "poliza"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"pol-00123"` | `"POL00123"` | `fe37511da1b4…` |
| `"POL00123"` | `"POL00123"` | `fe37511da1b4…` |
| `" Pol 00123 "` | `"POL00123"` | `fe37511da1b4…` |
| `"POL-123"` | `"POL123"` | `4c0bf3293d4a…` |

`POL00123` y `POL123` **siguen siendo distintos**, como debe ser.

<!-- cg3-plantilla-ejemplo {"alias": "poliza", "steps": ["trim", "alnum", "upper"], "examples": [["pol-00123", "POL00123"], ["POL-123", "POL123"]]} -->


### 9.5 Reglas para escribir una buena plantilla

1. **Una plantilla = un formato.** No mezcle documentos distintos en una (p. ej. DNI y RUC): cada uno tiene su alias.
2. **Declare los supuestos** en `descripcion` ("sin dígito verificador", "sin anexo", "solo móviles"). Es lo primero que lee quien elige.
3. **No valide lo que no puede validar.** Estas plantillas **normalizan**; no comprueban dígitos verificadores ni longitudes (salvo lo que haga el relleno). Dígalo.
4. **Anule la basura explícitamente** con `null_if` (al menos `^0+$`), para que `0`, `00000000` o `N/A` no compartan un token.
5. **Cuidado con lo que recorta** (`take_first`/`take_last`): provoca colisiones (ver 7.4 y 7.5). Si la longitud es fija y el dato puede traer prefijos, quite el prefijo con `replace` y una búsqueda hacia delante, no con `take_last`.
6. **Prefiera `replace` con búsqueda hacia delante** (`(?=…)`) para quitar prefijos solo cuando el resto tiene la longitud esperada.
7. **Escriba al menos 5 ejemplos:** feliz, con separadores, con relleno perdido, nulo/basura y un caso límite. Incluya los **casos que no cubre** (con su resultado real) para dejarlos documentados.
8. **Mantenga la plantilla corta.** Más de 6-7 pasos suele ser señal de que mezcla dos formatos.
9. **Alias estables.** No renombre un alias publicado; cree uno nuevo y retire el viejo (ver 10.3).


### 9.6 Cómo probar la plantilla antes de publicarla

1. **Los ejemplos del catálogo se verifican solos.** Las pruebas del proyecto comprueban que cada ejemplo dé lo escrito y que la referencia de Python y Spark coincidan:

```bash
cd cli && python -m unittest tests.test_anon_templates
cd anon && PYTHONPATH=. python -m unittest tests.test_exprs   # paridad con Spark: requiere pyspark y Java
```

2. **Pruebe valores sucios reales** en la UI: `cg3 ui anon` → Editor → Columnas → elija la plantilla → "Probar con valores de ejemplo".
3. **Valide una config que la use:** `cg3 anon validate mi-config.yaml` (rechaza alias o versiones inexistentes y pasos alterados).
4. **Compare con lo existente:** si reemplaza una secuencia que ya se usaba, pruebe los mismos valores con ambas y vea cuáles cambian (el panel de la UI muestra "Desplegado" vs "Ahora").


### 9.7 Errores frecuentes al editar el catálogo

`cg3 anon validate` y las pruebas detectan estos errores. Mensajes reales:

| Error en el catálogo | Qué pasa | Cómo se corrige |
|---|---|---|
| JSON inválido (coma sobrante, comillas) | El CLI no puede leer el schema: todos los comandos de anonimización fallan con `No se encontró anon.schema.json` o un error de JSON | Valide el archivo con `python -m json.tool schema/anon.schema.json` |
| `current` no existe en `versions` | La prueba falla con "`current` N no existe en versions" | Ajuste `current` o agregue la versión |
| Un ejemplo no da lo escrito | La prueba falla con "`'x'` dio `'y'`, el ejemplo dice `'z'`" | Corrija el ejemplo **o** los pasos (según cuál sea el error) |
| Pasos inválidos (`bogus`, `pad_left` sin `width`) | La prueba falla con el mismo mensaje de la [sección 13](#13-errores-de-validación-y-cómo-corregirlos) | Corrija el paso |
| Versiones con saltos (`1` y `3`) | La prueba de versiones consecutivas falla | Numere sin saltos |
| Alias con mayúsculas o espacios | El schema lo rechaza | Use `[a-z][a-z0-9_]{1,40}` |


## 10. Versionar, migrar y retirar plantillas


### 10.1 Cuándo crear una versión nueva

Cree la versión `N+1` cuando **cambie el resultado para algún valor**: un paso nuevo, otro orden, otro patrón, otro ancho. **Nunca edite una versión ya publicada**, aunque "sea un arreglo pequeño": hay configs desplegadas que la declaran y sus tokens ya existen.

| Cambio | ¿Versión nueva? |
|---|---|
| Corregir un error de ortografía en `descripcion` | **No** (no afecta tokens) |
| Agregar un ejemplo | **No** |
| Agregar o quitar un paso, cambiar su orden o un argumento | **Sí** |
| Corregir un patrón de `replace`/`null_if` | **Sí** |
| Cambiar `pais`, `tipo` | **No**, pero evite hacerlo |


### 10.2 Ejemplo de migración v1 → v2

`dni_pe` v1 no tiene en cuenta el dígito verificador. Supongamos que una fuente nueva lo trae (`12345678-9`) y decide que la v2 lo recorta cuando hay exactamente 9 dígitos:

```json
{
  "dni_pe": {
    "current": 2,
    "versions": {
      "1": {
        "steps": [
          "trim",
          "digits",
          {
            "pad_left": {
              "width": 8
            }
          },
          {
            "null_if": {
              "pattern": "^0+$"
            }
          }
        ],
        "examples": [
          "…"
        ]
      },
      "2": {
        "steps": [
          "trim",
          "digits",
          {
            "replace": {
              "pattern": "^([0-9]{8})[0-9]$",
              "with": "$1"
            }
          },
          {
            "pad_left": {
              "width": 8
            }
          },
          {
            "null_if": {
              "pattern": "^0+$"
            }
          }
        ],
        "examples": [
          "…"
        ]
      }
    }
  }
}
```

**Qué valores cambian de token entre v1 y v2** (la diferencia es lo que obliga a reprocesar):

<!-- cg3-migracion {"v1": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}], "v2": ["trim", "digits", {"replace": {"pattern": "^([0-9]{8})[0-9]$", "with": "$1"}}, {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]} -->
| Valor original | Normalizado v1 | Normalizado v2 | ¿Cambia el token? |
|---|---|---|---|
| `"12345678"` | `"12345678"` | `"12345678"` | no |
| `"1234567"` | `"01234567"` | `"01234567"` | no |
| `"12345678-9"` | `"123456789"` | `"12345678"` | **sí** |
| `"123456789"` | `"123456789"` | `"12345678"` | **sí** |
| `"0"` | nulo | nulo | no |
| `"N/A"` | nulo | nulo | no |

Lectura: los DNI normales (`12345678`, `1234567`) **no cambian**; solo cambian los de 9 dígitos. Aun así, la **columna** cambia de versión y por regla se reprocesa **toda** para que no haya mezcla entre particiones antiguas y nuevas.


### 10.3 Qué hace cada rol al publicar una versión nueva

```mermaid
flowchart TD
    A[Admin: agrega la versión 2<br/>y sube current a 2] --> B[Las configs existentes siguen<br/>en v1: nada cambia]
    B --> C[validate muestra un aviso:<br/>hay una versión más nueva]
    C --> D{¿El equipo quiere la v2?}
    D -- no --> E[Se queda en v1<br/>sin cambios]
    D -- sí --> F[Data engineer cambia version: 2<br/>o usa Pasar a la versión vigente en la UI]
    F --> G[La UI avisa: cambia los tokens.<br/>Confirmar que se reprocesará]
    G --> H[deploy copia los pasos de v2]
    H --> I[cg3 anon run nombre --env ambiente --force<br/>reprocesa TODAS las particiones]
```

El administrador **no** reprocesa nada ni toca las configs de los equipos: cada equipo decide cuándo migrar. Para dejar de ofrecer la v1 en nuevas configs, suba `current`; para impedir que se use, ver 10.5.


### 10.4 Recortar el catálogo por país

Cada equipo puede **borrar** de `x-normalizer-templates` las plantillas de los países que no usa. Es seguro si:

- **Borra un alias entero** que ninguna config suya usa. La UI y el CLI dejan de ofrecerlo y las pruebas siguen pasando (no asumen ninguna plantilla concreta).
- **No borra** una versión de un alias que **sigue en uso**: la config que la declara dejaría de validar ("la plantilla X no tiene la versión N").
- Lo ya desplegado **no se rompe** aunque borre su plantilla: la config de S3 lleva los pasos copiados. Solo la **siguiente** validación o despliegue de esa config fallaría.

Si quiere conservar el catálogo completo en un archivo aparte antes de recortar, copie `anon.schema.json`.


### 10.5 Retirar una plantilla

1. Anuncie el retiro y liste las configs que la usan (`grep -r "template: dni_pe"` en el repositorio de configs).
2. Cree la plantilla que la reemplaza (alias nuevo, versión 1) y migre las configs ([10.3](#103-qué-hace-cada-rol-al-publicar-una-versión-nueva)).
3. Cuando ninguna config la use, borre el alias. **No** reutilice el alias para otro formato: una config antigua restaurada desde el historial (`rollback`) declararía el alias con otro significado.


## 11. Cómo usa una plantilla el data engineer


### 11.1 En el YAML

```yaml
columns:
  - {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: {template: dni_pe, version: 1}}
  - {name: celular,   action: hash, domain: telefono,   classification: pii, normalizer: {template: telefono_pe, version: 1}}
```

La `version` es **obligatoria** y es un entero. Un alias o una versión inexistentes se rechazan con la lista de los que sí existen.


### 11.2 En la UI (`cg3 ui anon`)

1. **Editor → Columnas**, columna con acción `hash`.
2. En *Normalizador*, elija **"Plantilla · País · tipo · alias"** (por ejemplo, *Perú · documento · dni_pe*).
3. Se muestran la **descripción** (con sus supuestos), la **versión fija**, los **pasos** y los **ejemplos**.
4. **"Probar con valores de ejemplo"** acepta valores suyos (uno por línea) y muestra el resultado con la plantilla.
5. Si hay una versión más nueva, aparece **"Pasar a la versión vigente"** (explícito; avisa que cambia los tokens).
6. **"Convertir en pasos propios (editable)"** copia los pasos de esa versión a una lista que sí puede editar (y deja de ser una plantilla).


### 11.3 En la línea de comandos

```bash
cg3 anon validate anonimizaciones/clientes_360.yaml --env dev      # rechaza alias/versión inexistentes
cg3 anon plan     anonimizaciones/clientes_360.yaml --env dev      # muestra «normalizador=plantilla dni_pe v1»
cg3 anon preview  anonimizaciones/clientes_360.yaml --env dev      # llave de DEMOSTRACIÓN; datos sintéticos, o --sample muestra.csv
cg3 anon deploy   anonimizaciones/clientes_360.yaml --env dev --yes # copia los pasos de la versión a la config de S3
cg3 anon run clientes_360 --env dev --force                        # reprocesa TODAS las particiones tras cambiar la normalización
```


### 11.4 ¿Plantilla más un paso extra?

**No se puede combinar** una plantilla con pasos adicionales (`template` + `steps` propios). Las opciones:

| Necesito… | Haga esto |
|---|---|
| Exactamente el formato de la plantilla | Use la plantilla |
| La plantilla **más** una regla propia | En la UI: **Convertir en pasos propios**, agregue el paso y úselo en todas sus tablas. Pierde la garantía de "todos normalizan igual": proponga la mejora al administrador |
| Algo distinto | Pasos propios desde cero, o pida una plantilla nueva al administrador |

Los pasos propios convertidos desde una plantilla **dan los mismos tokens** que la plantilla mientras no los edite (mismo valor normalizado, mismo dominio y llave).

<!-- cg3-ejemplo {"spec": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `"1234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"0"` | nulo | nulo (no se hashea) |

Los pasos de `dni_pe` v1 copiados como lista propia dan los mismos tokens que `{template: dni_pe, version: 1}`.


### 11.5 Qué ocurre al cambiar de plantilla o de versión en una columna ya publicada

Es un cambio de normalización: **cambian los tokens** (ver [2.7](#27-cambiar-la-normalización-de-una-columna-ya-publicada-cambia-sus-tokens)). La UI marca la columna ("Cambia los tokens de esta columna"), ofrece "Restaurar el normalizador desplegado" y, en *Despliegue*, **exige confirmar** que entiende que debe reprocesar antes de habilitar *Desplegar*. Esa confirmación es de la interfaz: el CLI no la pide. Después de desplegar, reprocese con `cg3 anon run <nombre> --env <ambiente> --force` (o *Ejecuciones → Forzar*).


## 12. Catálogo de referencia con ejemplos

Las plantillas de la versión 1 que trae el proyecto. **Revíselas con alguien del país antes de usarlas en producción**: definen los tokens de todos. No validan dígitos verificadores ni el plan de numeración. Cada equipo puede recortar el catálogo a sus países ([10.4](#104-recortar-el-catálogo-por-país)), así que **su `anon.schema.json` puede tener menos**.


### 12.1 `cuit_ar` — Argentina, documento

CUIT/CUIL de Argentina (11 dígitos): solo dígitos, sin guiones.

**Pasos:** `[trim, digits, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "cuit_ar", "steps": ["trim", "digits", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"20-12345678-3"` | `"20123456783"` | `378aa50358f7…` |
| `"20123456783"` | `"20123456783"` | `378aa50358f7…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"2012345678"` | `"2012345678"` | `f0f2cc73b92e…` |


### 12.2 `dni_ar` — Argentina, documento

DNI de Argentina (7 u 8 dígitos): solo dígitos, sin puntos ni ceros a la izquierda.

**Pasos:** `[trim, digits, strip_leading_zeros, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "dni_ar", "steps": ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678"` | `"12345678"` | `9569b8288e45…` |
| `"01234567"` | `"1234567"` | `cd25a7679ba3…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.3 `telefono_ar` — Argentina, telefono

Teléfono de Argentina de 10 dígitos (código de área + número), sin 54, sin 9 de móvil internacional, sin 0 troncal y sin 15. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. El 15 local solo se quita en Buenos Aires (11 15); con otros códigos de área hay que usar el formato de 10 dígitos o internacional.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?54(?=[0-9]{10,11}$)', with: ''}}, {replace: {pattern: '^9(?=[0-9]{10}$)', with: ''}}, {replace: {pattern: '^0(?=(?:[0-9]{10}|[0-9]{12})$)', with: ''}}, {replace: {pattern: '^1115(?=[0-9]{8}$)', with: '11'}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_ar", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?54(?=[0-9]{10,11}$)", "with": ""}}, {"replace": {"pattern": "^9(?=[0-9]{10}$)", "with": ""}}, {"replace": {"pattern": "^0(?=(?:[0-9]{10}|[0-9]{12})$)", "with": ""}}, {"replace": {"pattern": "^1115(?=[0-9]{8}$)", "with": "11"}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+54 9 11 1234-5678"` | `"1112345678"` | `e4443641ac68…` |
| `"+54 11 1234 5678"` | `"1112345678"` | `e4443641ac68…` |
| `"011 1234-5678"` | `"1112345678"` | `e4443641ac68…` |
| `"(011) 15 1234 5678"` | `"1112345678"` | `e4443641ac68…` |
| `"0351 412 3456"` | `"3514123456"` | `d98c4d9b34cf…` |
| `"+54 9 351 412 3456"` | `"3514123456"` | `d98c4d9b34cf…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"15 1234 5678"` | `"1512345678"` | `1abefa38170f…` |
| `"0054 9 11 12345678"` | `"1112345678"` | `e4443641ac68…` |


### 12.4 `rut_cl` — Chile, documento

RUT de Chile: dígitos y dígito verificador (K en mayúscula), sin puntos ni guion ni ceros a la izquierda.

**Pasos:** `[trim, alnum, upper, strip_leading_zeros, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "rut_cl", "steps": ["trim", "alnum", "upper", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12.345.678-k"` | `"12345678K"` | `367ea166431a…` |
| `"012345678K"` | `"12345678K"` | `367ea166431a…` |
| `" 9.876.543-2"` | `"98765432"` | `aed3f7671fb0…` |
| `"0-0"` | nulo | nulo (no se hashea) |
| `"12345678-K"` | `"12345678K"` | `367ea166431a…` |
| `"1.234.567-8"` | `"12345678"` | `9569b8288e45…` |


### 12.5 `telefono_cl` — Chile, telefono

Teléfono de Chile de 9 dígitos, sin prefijo de país ni 0 troncal (móvil 9 xxxx xxxx; fijo 2 xxxx xxxx o código regional + 7). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?56(?=[0-9]{9}$)', with: ''}}, {replace: {pattern: '^0(?=[0-9]{9}$)', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_cl", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?56(?=[0-9]{9}$)", "with": ""}}, {"replace": {"pattern": "^0(?=[0-9]{9}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+56 9 8765 4321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"56987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"09 8765 4321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"(2) 2345 6789"` | `"223456789"` | `3341fd908964…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"22345678"` | `"22345678"` | `08d407f3e16e…` |


### 12.6 `cc_co` — Colombia, documento

Cédula de ciudadanía de Colombia: solo dígitos, sin puntos ni ceros a la izquierda.

**Pasos:** `[trim, digits, strip_leading_zeros, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "cc_co", "steps": ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"1.234.567.890"` | `"1234567890"` | `7f0d1ff81e6e…` |
| `"0012345678"` | `"12345678"` | `9569b8288e45…` |
| `"C.C. 52.123.456"` | `"52123456"` | `7926d83c05d4…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.7 `nit_co` — Colombia, documento

NIT de Colombia: solo dígitos. Si el dato trae el dígito de verificación (900.123.456-7) lo conserva: el mismo NIT con y sin él no se unifica.

**Pasos:** `[trim, digits, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "nit_co", "steps": ["trim", "digits", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"900.123.456-7"` | `"9001234567"` | `59a6b13822af…` |
| `"900123456"` | `"900123456"` | `2b01bd00dcbc…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.8 `telefono_co` — Colombia, telefono

Teléfono de Colombia de 10 dígitos, sin prefijo de país (móvil 3xx xxx xxxx; fijo 60X xxx xxxx). Los fijos antiguos de 7 u 8 dígitos no se unifican. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?57(?=[0-9]{10}$)', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_co", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?57(?=[0-9]{10}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+57 300 123 4567"` | `"3001234567"` | `43edda453462…` |
| `"573001234567"` | `"3001234567"` | `43edda453462…` |
| `"(601) 234 5678"` | `"6012345678"` | `757c62800c73…` |
| `"300-123-4567"` | `"3001234567"` | `43edda453462…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"2345678"` | `"2345678"` | `c1aed04e8301…` |


### 12.9 `cedula_ec` — Ecuador, documento

Cédula de Ecuador (10 dígitos; los dos primeros son la provincia y pueden ser 01 a 09). Rellena con ceros a la izquierda por si la hoja de cálculo los perdió.

**Pasos:** `[trim, digits, {pad_left: {width: 10}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "cedula_ec", "steps": ["trim", "digits", {"pad_left": {"width": 10}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0912345678"` | `"0912345678"` | `a47236a64c63…` |
| `"912345678"` | `"0912345678"` | `a47236a64c63…` |
| `"091234567-8"` | `"0912345678"` | `a47236a64c63…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"91234567"` | `"0091234567"` | `940f8a4c1aa6…` |


### 12.10 `ruc_ec` — Ecuador, documento

RUC de Ecuador (13 dígitos: cédula o identificación + establecimiento). Rellena con ceros a la izquierda.

**Pasos:** `[trim, digits, {pad_left: {width: 13}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "ruc_ec", "steps": ["trim", "digits", {"pad_left": {"width": 13}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"0912345678001"` | `"0912345678001"` | `dfedfa06d119…` |
| `"912345678001"` | `"0912345678001"` | `dfedfa06d119…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.11 `telefono_ec` — Ecuador, telefono

Teléfono de Ecuador sin prefijo de país ni 0 troncal: móvil de 9 dígitos y fijo de 8 (código de área de 1 dígito + 7). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?593(?=[0-9]{8,9}$)', with: ''}}, {replace: {pattern: '^0(?=[0-9]{8,9}$)', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_ec", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?593(?=[0-9]{8,9}$)", "with": ""}}, {"replace": {"pattern": "^0(?=[0-9]{8,9}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+593 99 123 4567"` | `"991234567"` | `08aa9f301f84…` |
| `"0991234567"` | `"991234567"` | `08aa9f301f84…` |
| `"(02) 234-5678"` | `"22345678"` | `08d407f3e16e…` |
| `"593 2 2345678"` | `"22345678"` | `08d407f3e16e…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"099123456"` | `"99123456"` | `52faebe407a9…` |


### 12.12 `curp_mx` — México, documento

CURP de México (18 caracteres): letras y dígitos en mayúsculas.

**Pasos:** `[trim, alnum, upper, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "curp_mx", "steps": ["trim", "alnum", "upper", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"gomc 800101 hdfmrr09"` | `"GOMC800101HDFMRR09"` | `23650b2d1f6d…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.13 `rfc_mx` — México, documento

RFC de México (12 o 13 caracteres): mayúsculas, conserva Ñ y &, quita espacios y guiones.

**Pasos:** `[trim, upper, {replace: {pattern: '[^0-9A-ZÑ&]', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "rfc_mx", "steps": ["trim", "upper", {"replace": {"pattern": "[^0-9A-ZÑ&]", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"gom-800101-ab1"` | `"GOM800101AB1"` | `4e558a360f36…` |
| `"ñam 800101 a&1"` | `"ÑAM800101A&1"` | `ae760bf475bf…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.14 `telefono_mx` — México, telefono

Teléfono de México de 10 dígitos, sin prefijo de país (+52, 521) ni prefijos antiguos de celular (044, 045). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?52(?=[0-9]{10,11}$)', with: ''}}, {replace: {pattern: '^(044|045|1)(?=[0-9]{10}$)', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_mx", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?52(?=[0-9]{10,11}$)", "with": ""}}, {"replace": {"pattern": "^(044|045|1)(?=[0-9]{10}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+52 55 1234 5678"` | `"5512345678"` | `39bb9088a636…` |
| `"+52 1 55 1234 5678"` | `"5512345678"` | `39bb9088a636…` |
| `"044 55 1234 5678"` | `"5512345678"` | `39bb9088a636…` |
| `"(55) 1234-5678"` | `"5512345678"` | `39bb9088a636…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"5212345678"` | `"5212345678"` | `db727d18ad5d…` |


### 12.15 `ce_pe` — Perú, documento

Carnet de extranjería de Perú: letras y dígitos en mayúsculas, sin separadores.

**Pasos:** `[trim, alnum, upper, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "ce_pe", "steps": ["trim", "alnum", "upper", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"001-234-567"` | `"001234567"` | `46a67bdb4958…` |
| `"x1234567"` | `"X1234567"` | `6434e1bb0686…` |
| `"0"` | nulo | nulo (no se hashea) |


### 12.16 `dni_pe` — Perú, documento

DNI de Perú (8 dígitos, siempre sin dígito verificador). Quita separadores y rellena con ceros a la izquierda; ceros o texto sin dígitos quedan nulos.

**Pasos:** `[trim, digits, {pad_left: {width: 8}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "dni_pe", "steps": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"12345678"` | `"12345678"` | `9569b8288e45…` |
| `" 1234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"01234567"` | `"01234567"` | `9463cf98e0e4…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"N/A"` | nulo | nulo (no se hashea) |
| `"00000000"` | nulo | nulo (no se hashea) |
| `"12345678-9"` | `"123456789"` | `04cb74b00fea…` |
| `"DNI 4567"` | `"00004567"` | `2e756e6cf2d8…` |


### 12.17 `ruc_pe` — Perú, documento

RUC de Perú (11 dígitos; sirve igual para RUC 10 y RUC 20). Solo deja dígitos; no rellena ni valida la longitud.

**Pasos:** `[trim, digits, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "ruc_pe", "steps": ["trim", "digits", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"10123456789"` | `"10123456789"` | `e5db542db312…` |
| `"20 123456 789"` | `"20123456789"` | `2c398ea26ac1…` |
| `"20-123456789"` | `"20123456789"` | `2c398ea26ac1…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"12345678"` | `"12345678"` | `9569b8288e45…` |


### 12.18 `telefono_pe` — Perú, telefono

Teléfono de Perú sin prefijo de país ni 0 troncal: móvil de 9 dígitos y fijo de 8 (Lima: 1 + 7; provincias: 2 + 6). No valida el plan de numeración. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos.

**Pasos:** `[trim, digits, {replace: {pattern: '^(00)?51(?=[0-9]{8,9}$)', with: ''}}, {replace: {pattern: '^0(?=[0-9]{8}$)', with: ''}}, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "telefono_pe", "steps": ["trim", "digits", {"replace": {"pattern": "^(00)?51(?=[0-9]{8,9}$)", "with": ""}}, {"replace": {"pattern": "^0(?=[0-9]{8}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"+51 987 654 321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"51987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"0051987654321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"987-654-321"` | `"987654321"` | `a31b1c1ce3a3…` |
| `"(01) 234 5678"` | `"12345678"` | `9569b8288e45…` |
| `"+51 1 234 5678"` | `"12345678"` | `9569b8288e45…` |
| `"0"` | nulo | nulo (no se hashea) |
| `"051 123456"` | `"51123456"` | `e1820634bb6b…` |


### 12.19 `doc_alfanumerico` — Genérico, documento

Documento genérico alfanumérico (pasaporte, carnet de extranjería y similares de cualquier país): letras y dígitos en mayúsculas, sin separadores.

**Pasos:** `[trim, alnum, upper, {null_if: {pattern: ^0+$}}]`

<!-- cg3-plantilla {"alias": "doc_alfanumerico", "steps": ["trim", "alnum", "upper", {"null_if": {"pattern": "^0+$"}}], "dominio": "persona_id"} -->
| Valor original | Normalizado | Token (demo) |
|---|---|---|
| `"ab-123 456"` | `"AB123456"` | `aeffc196110d…` |
| `"0"` | nulo | nulo (no se hashea) |


## 13. Errores de validación y cómo corregirlos

Mensajes **reales** de `cg3 anon validate` y del job para un normalizador mal escrito (`validate` antepone `columns.<columna>.` al mensaje):

<!-- cg3-errores -->
| Normalizador escrito | Mensaje | Qué corregir |
|---|---|---|
| `[]` | normalizer: lista de pasos no vacía | lista vacía |
| `["bogus"]` | normalizer[0]: paso desconocido 'bogus'; sin argumentos: trim, lower, upper, digits, alnum, strip_leading_zeros, strip_accents | paso inexistente |
| `["pad_left"]` | normalizer[0]: paso desconocido 'pad_left' (este paso lleva argumentos: escríbalo como {pad_left: …}); sin argumentos: trim, lower, upper, digits, alnum, strip_leading_zeros, strip_accents | paso con argumentos escrito sin ellos |
| `[{"pad_left": {"width": 0}}]` | normalizer[0].pad_left.width: entero entre 1 y 64 | ancho fuera de rango |
| `[{"pad_left": {"width": 8, "char": "00"}}]` | normalizer[0].pad_left.char: un solo carácter (letra o dígito) | relleno de más de un carácter |
| `[{"pad_left": {}}]` | normalizer[0].pad_left.width: entero entre 1 y 64 | falta `width` |
| `[{"take_last": 0}]` | normalizer[0].take_last: entero entre 1 y 64 | n fuera de rango |
| `[{"take_first": "3"}]` | normalizer[0].take_first: entero entre 1 y 64 | n no es entero |
| `[{"replace": {"pattern": ""}}]` | normalizer[0].replace: pattern debe ser un texto de 1 a 200 caracteres | patrón vacío |
| `[{"replace": {"pattern": "(?P<x>a)", "with": ""}}]` | normalizer[0].replace: '(?P<…>' es sintaxis de Python; Spark usa la de Java ('(?<nombre>…)') | sintaxis de Python |
| `[{"replace": {"pattern": "("}}]` | normalizer[0].replace: expresión inválida (missing ), unterminated subpattern at position 0) | regex inválida |
| `[{"replace": {"with": "x"}}]` | normalizer[0].replace: objeto con pattern y, opcional, with (texto) | falta `pattern` |
| `[{"null_if": {}}]` | normalizer[0].null_if: lista de valores, u objeto con values y/o pattern | `null_if` vacío |
| `[{"null_if": {"values": []}}]` | normalizer[0].null_if: indique values o pattern | values vacío sin pattern |
| `[{"null_if": {"values": ["<texto de 65 caracteres>"]}}]` | normalizer[0].null_if.values: hasta 50 textos de 1 a 64 caracteres | valor de más de 64 caracteres |
| `[{"trim": 1}]` | normalizer[0].trim: paso desconocido (con argumentos: pad_left, take_last, take_first, replace, null_if; sin ellos: trim, lower, upper, digits, alnum, strip_leading_zeros, strip_accents) | paso sin argumentos con argumento |
| `[{"digits": {}, "trim": {}}]` | normalizer[0]: cada paso es un texto o un objeto con una sola clave | objeto con dos claves |
| `["trim", … (13 veces)]` | normalizer: hasta 12 pasos | más de 12 pasos |

Errores de **plantilla** (de `cg3 anon validate`). Los de esquema los redacta el validador de JSON Schema (en inglés); el resto son del CLI. Un `…` al final recorta un mensaje largo:

<!-- cg3-errores-plantilla -->
| Escribió | Mensaje | Qué corregir |
|---|---|---|
| `{"template": "no_existe", "version": 1}` | `plantilla desconocida 'no_existe' (hay: cc_co, ce_pe, cedula_ec, cuit_ar, curp_mx, dni_ar, dni_pe, doc_alfanumerico, nit_co, rfc_mx, ruc_ec, ruc_pe, r…` | Use uno de los alias que lista el mensaje |
| `{"template": "dni_pe", "version": 9}` | `la plantilla 'dni_pe' no tiene la versión 9 (hay: 1; vigente: 1)` | Use una versión que exista |
| `{"template": "dni_pe"}` | `normalizer: {'template': 'dni_pe'} is not valid under any of the given schemas` | Agregue `version: 1` |
| `{"template": "dni_pe", "version": "1"}` | `normalizer: {'template': 'dni_pe', 'version': '1'} is not valid under any of the given schemas` | Escriba `1`, no `"1"` |
| `{"template": "dni_pe", "version": 1, "steps": ["trim"]}` | `los pasos guardados no coinciden con dni_pe v1 del catálogo; no se editan a mano (quite `steps` y vuelva a desplegar, o use un normalizador por pasos …` | Quite `steps`: lo escribe `deploy`; si alguien los alteró, `validate` lo rechaza |
| Plantilla con `version` anterior a la vigente | **Aviso** (no error): `… no es la vigente (vN). Pasar a la nueva cambia los tokens de la columna y obliga a reprocesar` | Si quiere la nueva, cambie `version` y reprocese |


## 14. Preguntas frecuentes

**1. ¿Tengo que normalizar todas las columnas `hash`?**

Solo las que se **unen** con otras tablas o fuentes. Una columna `hash` que nunca se une también funciona sin normalizar, pero el validador avisa. Si dos formas de escribir lo mismo deben dar el mismo token, normalice.

**2. ¿Cuándo uso un normalizador simple, pasos o una plantilla?**

Un normalizador simple si una regla basta (`email`, `alnum_upper`). Pasos propios si necesita varias reglas y es algo **solo suyo**. **Una plantilla** si es un formato **compartido** (DNI, RUC, teléfono) en el que varios equipos deben dar el mismo token.

**3. ¿Puedo usar dos plantillas en la misma columna?**

No. Una columna tiene **un** normalizador.

**4. ¿Puedo usar una plantilla en una columna `keep`, `drop` o `redact`?**

No: `normalizer` solo existe en columnas `hash`.

**5. ¿Dos tablas de equipos distintos con la misma plantilla se pueden unir?**

Sí, si usan el **mismo `domain`**, la misma `key_version` y aislamiento `project`. La plantilla garantiza el mismo valor normalizado; el dominio y la llave garantizan el mismo token (sección 2.6).

**6. ¿Y si uso la misma plantilla pero distinto dominio?**

Tokens distintos: no se pueden unir. El dominio es la "familia" de tokens; use el mismo dominio para el mismo tipo de identificador (`persona_id` para todos los DNI).

**7. Mi tabla usa la v1 y hay una v2. ¿Qué pasa?**

Nada: sigue en la v1. `validate` avisa que existe la v2. Pasar a la v2 es una decisión suya y obliga a reprocesar.

**8. ¿El administrador puede cambiar una plantilla y afectar mis datos ya anonimizados?**

No. Sus tokens ya están calculados y su config desplegada lleva los pasos copiados. Un cambio solo le llega si **usted** cambia la `version` y reprocesa.

**9. ¿Qué pasa si el administrador borra la plantilla que uso?**

Su ejecución en producción no se rompe (los pasos están copiados en S3). La **próxima** validación o despliegue de esa config fallará con "plantilla desconocida".

**10. ¿Cómo sé qué hace exactamente una plantilla?**

En la UI: al elegirla se muestran descripción, pasos y ejemplos. En el catálogo (`anon.schema.json`) y en la [sección 12](#12-catálogo-de-referencia-con-ejemplos). El plan del CLI muestra su alias y versión.

**11. ¿Puedo ver el token real de un valor?**

La UI y `preview` usan una **llave de demostración aleatoria**: los tokens cambian en cada vista previa y no coinciden con los reales (a propósito: quien define las reglas no necesita poder calcular tokens reales). Solo el rol del job lee las llaves.

**12. ¿Por qué la vista previa da un resultado distinto al del job con ciertos datos?**

Casos conocidos: columnas no texto (un `double` se escribe distinto, sección 2.5), expresiones regulares complejas (Python vs Java) y minúsculas/mayúsculas de alfabetos no latinos. Para identificadores `string` y reglas simples coinciden (hay pruebas de paridad).

**13. ¿Cómo trata los espacios del interior (`Ana  Ruiz`)?**

`trim` solo quita los de los **bordes**. Para unificar los internos use `{replace: {pattern: "\\s+", with: " "}}` (sección 4.13) o quítelos con `alnum`/`digits` si el dato lo permite.

**14. ¿Se distinguen mayúsculas y minúsculas?**

Sí, a menos que normalice (`lower`/`upper`/`alnum_upper`/`email`). `null_if` y `replace` **también** distinguen: use `lower`/`upper` antes o `(?i)` en el patrón.

**15. ¿Qué pasa con las tildes y la `ñ`?**

`strip_accents` las cambia por la letra base (`ñ→n`). `alnum`, `alnum_upper` y `digits` **eliminan** los caracteres no ASCII (una `ñ` desaparece, no se convierte en `n`): si el dato tiene tildes, `strip_accents` va antes.

**16. ¿Puedo normalizar fechas?**

No hay paso para fechas. Declare la columna como `date`/`timestamp` en el origen (o conviértala en la ingesta o la curación) y evite hashear fechas completas: tienen pocos valores posibles y se descubren por diccionario (7.16).

**17. ¿Puedo poner un paso que no existe (mayúscula inicial, mover caracteres…)?**

No. Los jobs usan solo funciones **nativas** de Spark (sin UDF, pandas ni pyarrow). Combine los pasos existentes; si de verdad falta uno, propóngalo: implica código nuevo con pruebas de paridad.

**18. ¿Cuántos pasos puedo poner?**

Hasta 12 por normalizador y por plantilla. `null_if.values`: hasta 50 textos de 1 a 64 caracteres. Patrones: hasta 200 caracteres. `pad_left.width` y `take_*`: de 1 a 64.

**19. ¿Cuánto cuesta en rendimiento?**

Los pasos son funciones nativas de Spark y se ejecutan por fila dentro del mismo plan: el costo es despreciable frente a leer y escribir. Las regex complejas son las únicas que pueden pesar (7.17). No se ha medido una carga grande en AWS real.

**20. ¿Qué pasa con un valor nulo?**

Sigue nulo y no se hashea, en cualquier normalizador.

**21. ¿Qué pasa con un valor que queda vacío después de normalizar?**

Pasa a nulo (nunca se hashea un texto vacío): sección 2.1.

**22. ¿Cómo pruebo mi secuencia antes de desplegarla?**

UI: *Probar con valores de ejemplo*. CLI: `cg3 anon preview`. Pruebe **valores sucios reales**, no solo los bonitos (7.20).

**23. ¿Puedo exportar la lista de plantillas?**

Es el contenido de `x-normalizer-templates` en `anon.schema.json`; la UI la lee por la ruta local `/api/anon/templates`.

**24. ¿Cómo propongo una plantilla nueva?**

Reúna 20-50 valores reales sucios, describa la forma canónica deseada y entréguelo al administrador o arquitecto de datos con el método de la [sección 9](#9-cómo-crear-una-plantilla-administrador).

**25. ¿Y si mi país no está?**

Use pasos propios mientras tanto (recetas de la sección 5) y pida la plantilla. Mientras no exista una plantilla común, los tokens de equipos distintos solo coinciden si escriben exactamente la misma secuencia.

**26. ¿Puedo editar la plantilla desde la UI?**

No. La UI solo permite **elegir** (y copiar a pasos propios). Editar el catálogo es una tarea del administrador sobre `anon.schema.json`.

**27. ¿Por qué una plantilla mía "convertida a pasos propios" ya no aparece como plantilla?**

Porque deja de depender del catálogo: es una lista suya. Da los mismos tokens mientras no la edite, pero no recibe avisos de versiones nuevas.

**28. ¿Se guarda algún valor real en la documentación, los ejemplos o los registros?**

No. Los ejemplos de esta guía son inventados y los tokens se calcularon con una llave de demostración. En el job, los registros y el manifiesto **no contienen valores ni llaves**.

**29. ¿Los tokens sirven para recuperar el valor original?**

No: es un HMAC-SHA256 con llave. Sin la llave no se puede calcular ni verificar un token. Con **pocos valores posibles** (7.16) la frecuencia delata el contenido; con identificadores de muchos valores, el diccionario de ataque requiere la llave.


## 15. Listas de verificación


### 15.1 Data engineer: antes de usar una normalización

- [ ] Probé con **valores sucios reales** (vacíos, espacios, ceros, basura, acentos, mayúsculas).
- [ ] Usé **la misma plantilla y el mismo dominio** en todas las tablas que se unen por este dato.
- [ ] No usé `digits`/`strip_leading_zeros`/`take_*` donde pueden **mezclar valores distintos** (7.2-7.5).
- [ ] Los identificadores son `string` en el origen (no `double`).
- [ ] `cg3 anon validate` no da errores y entiendo los avisos.
- [ ] Si cambié una normalización **ya publicada**: planifiqué reprocesar con `--force` y avisé a quien usa esa columna.


### 15.2 Administrador: antes de publicar una plantilla o una versión

- [ ] Reuní valores sucios reales de **cada fuente** y definí la forma canónica.
- [ ] Los pasos siguen el orden recomendado y **no recortan** valores sin necesidad.
- [ ] Anula la basura (`null_if`) y el resultado nulo es el esperado.
- [ ] La **descripción declara los supuestos** y lo que no cubre.
- [ ] Hay al menos 5 ejemplos, incluidos nulos, basura y casos que **no** cubre.
- [ ] Un especialista del formato (país) la revisó.
- [ ] Es una versión **nueva** (no edité una publicada) y `current` apunta a ella.
- [ ] Corrí `python -m unittest tests.test_anon_templates` y la paridad con Spark.
- [ ] Avisé a los equipos: la versión nueva **no** se aplica sola y migrar obliga a reprocesar.

