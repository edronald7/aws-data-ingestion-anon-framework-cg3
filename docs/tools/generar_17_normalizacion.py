"""Genera `docs/17-normalizacion-y-plantillas.md` con salidas REALES del código (referencia de normalizadores y tokens con una llave de demostración).

Uso:  python docs/tools/generar_17_normalizacion.py        (desde la raíz del repositorio; necesita `pyyaml`)

El texto del documento vive AQUÍ: para cambiarlo, edite este script y regenere (así las tablas de ejemplo nunca se escriben a mano).
`cli/tests/test_docs_normalization.py` recalcula cada tabla del documento y falla si algo no coincide con el código.
"""
import hashlib
import itertools
import json
import sys
import unicodedata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "anon"))
sys.path.insert(0, str(ROOT / "cli"))
from cg3anon import keys as K  # noqa: E402
from cg3anon import ref  # noqa: E402

CAT = {k: v for k, v in json.loads((ROOT / "schema" / "anon.schema.json").read_text(encoding="utf-8"))["x-normalizer-templates"].items() if not k.startswith("$")}
_DNI_PE = {"pais": "PE", "tipo": "documento", "descripcion": "DNI de Perú (8 dígitos, siempre sin dígito verificador). Quita separadores y rellena con ceros a la izquierda; ceros o texto sin dígitos quedan nulos.",
           "current": 1, "versions": {"1": {"steps": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}],
                                            "examples": [["12345678", "12345678"], [" 1234567", "01234567"], ["0", None]]}}}
DNI = CAT.get("dni_pe") or _DNI_PE            # los ejemplos didácticos no dependen de que el catálogo conserve `dni_pe`
DEMO = K.MasterKeys({1: hashlib.sha256(b"cg3-docs-demo").digest()})
TABLE = "clientes"
OUT: list[str] = []


def w(*lines):
    OUT.extend(lines)


def y(spec) -> str:
    if isinstance(spec, str):
        return spec
    return yaml.safe_dump(spec, default_flow_style=True, width=10 ** 6, allow_unicode=True, sort_keys=False).strip()


def q(v) -> str:
    if v is None:
        return "`null`"
    esc = any(unicodedata.category(c) in ("Mn", "Cf", "Zs") and c != " " for c in v)     # invisibles o combinados: se escriben como \\uXXXX
    return "`" + json.dumps(v, ensure_ascii=esc) + "`"


def norm(v, spec):
    return ref.normalize(v, spec)


def tok(v, spec, dominio="persona_id", isolation="project", table=TABLE):
    sk = DEMO.subkey(1, dominio, table=table, isolation=isolation)
    t = ref.token(sk, v, spec)
    return t


def short(t):
    return "nulo (no se hashea)" if t is None else "`" + t[:12] + "…`"


def ej(spec, inputs, dominio="persona_id", note=None, cols=("Valor original", "Normalizado", "Token (demo)")):
    """Tabla de ejemplo verificable: marcador + filas `valor | normalizado | token`."""
    w(f'<!-- cg3-ejemplo {json.dumps({"spec": spec, "dominio": dominio}, ensure_ascii=False)} -->')
    w(f"| {cols[0]} | {cols[1]} | {cols[2]} |", "|---|---|---|")
    for v in inputs:
        n = norm(v, spec)
        w(f"| {q(v)} | {q(n) if n is not None else 'nulo'} | {short(tok(v, spec, dominio))} |")
    w("")
    if note:
        w(note, "")


def cfg(spec, name="documento", dominio="persona_id", clasif="pii"):
    """Bloque YAML de una columna, verificable por la prueba de la documentación."""
    w("<!-- cg3-columna -->", "```yaml",
      f"- {{name: {name}, action: hash, domain: {dominio}, classification: {clasif}, normalizer: {y(spec)}}}", "```", "")


def sec(title, level=2):
    w("", "#" * level + " " + title, "")


# ============================================================================================ ENCABEZADO
w("# 17. Normalización y plantillas: guía completa",
  "",
  "<!-- Generado por docs/tools/generar_17_normalizacion.py: no edite las tablas a mano; edite el script y regenere. -->",
  "",
  "> **Para quién es.** Para el **data engineer** que decide cómo se normaliza una columna antes de anonimizarla, y para el **administrador o arquitecto de datos** que crea y mantiene las **plantillas** del catálogo. "
  "Complementa [docs/13 §4](13-anonimizacion.md) (referencia corta) y las guías por rol ([docs/15](15-guia-administrador.md), [docs/16](16-guia-data-engineer.md)).",
  ">",
  "> **Cómo leer los ejemplos.** Cada tabla muestra el **valor original** (antes de anonimizar), el **valor normalizado** (lo que entra al HMAC) y el **token** (lo que llega a `analytics`). "
  "Los tokens se calcularon con una **llave de demostración de esta documentación** (`sha256(\"cg3-docs-demo\")`, versión 1, aislamiento `project`, tabla `clientes`; **no es una llave real**) y se muestran los primeros 12 caracteres hexadecimales de 64. "
  "En su ambiente los tokens serán otros, pero **dos valores que dan el mismo token aquí lo darán allí**. "
  "Un valor `null` o que queda vacío se muestra como `nulo`: **no se hashea** y llega nulo a `analytics`.",
  ">",
  "> **Estas salidas no son texto escrito a mano:** las produjo el mismo código que usa el job y las verifica una prueba automática (`cli/tests/test_docs_normalization.py`). Si cambia un paso, esa prueba falla hasta que se actualice este documento.",
  "")

w("## Contenido", "",
  "1. [Qué es normalizar y por qué importa](#1-qué-es-normalizar-y-por-qué-importa)",
  "2. [Reglas que siempre se cumplen](#2-reglas-que-siempre-se-cumplen)",
  "3. [Normalizadores simples](#3-normalizadores-simples)",
  "4. [Los 12 pasos del normalizador por pasos](#4-los-12-pasos-del-normalizador-por-pasos)",
  "5. [Combinaciones: recetas probadas](#5-combinaciones-recetas-probadas)",
  "6. [El orden de los pasos: todas las parejas](#6-el-orden-de-los-pasos-todas-las-parejas)",
  "7. [Lo que no se recomienda hacer](#7-lo-que-no-se-recomienda-hacer)",
  "8. [Plantillas: cómo funcionan](#8-plantillas-cómo-funcionan)",
  "9. [Cómo crear una plantilla (administrador)](#9-cómo-crear-una-plantilla-administrador)",
  "10. [Versionar, migrar y retirar plantillas](#10-versionar-migrar-y-retirar-plantillas)",
  "11. [Cómo usa una plantilla el data engineer](#11-cómo-usa-una-plantilla-el-data-engineer)",
  "12. [Catálogo de referencia con ejemplos](#12-catálogo-de-referencia-con-ejemplos)",
  "13. [Errores de validación y cómo corregirlos](#13-errores-de-validación-y-cómo-corregirlos)",
  "14. [Preguntas frecuentes](#14-preguntas-frecuentes)",
  "15. [Listas de verificación](#15-listas-de-verificación)", "")

# ============================================================================================ 1
sec("1. Qué es normalizar y por qué importa")
w("![Cuatro formas de escribir un documento producen el mismo token](assets/diagramas/generated_images/CG3-normalizar-dni-ejemplo.png)", "")
w("Anonimizar con `hash` convierte un valor en un **token**: `HMAC-SHA256(subllave, valor_normalizado)`. El mismo valor siempre da el mismo token, y eso permite **unir tablas** sin conocer la persona. "
  "El problema es que, para el HMAC, **`12345678` y ` 12.345.678` son dos valores distintos**: producen dos tokens distintos y el *join* se rompe sin ningún error.",
  "",
  "**Normalizar** es escribir cada valor en una *forma canónica* antes de calcular el token, para que las distintas maneras de escribir lo mismo den **un único token**.", "",
  "```mermaid",
  "flowchart LR",
  "    V[Valor original<br/>en el origen] --> N[Normalizador<br/>trim, digits, plantilla…]",
  "    N --> E{¿Quedó nulo<br/>o vacío?}",
  "    E -- sí --> NULO[Sale nulo<br/>no se hashea]",
  "    E -- no --> H[HMAC-SHA256<br/>subllave del dominio]",
  "    H --> T[Token de 64 hex<br/>en analytics]",
  "```", "",
  "Sin normalizador (`none`), tres escrituras del mismo DNI dan tres tokens:", "")
ej("none", ["12345678", " 12345678", "12.345.678", "12345678 "])
w("Con un normalizador adecuado (aquí, los pasos `trim` y `digits`), las cuatro dan el mismo token:", "")
ej(["trim", "digits"], ["12345678", " 12345678", "12.345.678", "12345678 "])
w("**Regla práctica:** toda columna `hash` que se vaya a **unir** con otra tabla necesita un normalizador. `cg3 anon validate` avisa cuando falta (\"hash sin normalizador\").", "")

# ============================================================================================ 2
sec("2. Reglas que siempre se cumplen")
w("Valen para todos los normalizadores, los pasos y las plantillas. Cada regla tiene su ejemplo.", "")
sec("2.1 Nulo y vacío nunca se hashean", 3)
w("Un valor nulo sigue nulo. Un valor que **queda vacío** (después de cualquier paso) pasa a nulo. Nunca se calcula un token de un texto vacío, porque todas las personas sin dato compartirían el mismo token y *se unirían entre sí*.", "")
ej(["digits"], [None, "", "   ", "---", "N/A", "12"], note="`---`, `N/A` y los espacios no tienen dígitos: `digits` los deja vacíos y por eso salen nulos.")
sec("2.2 En un normalizador por pasos, un vacío en cualquier paso vuelve a ser nulo", 3)
w("Esto evita que un paso posterior \"invente\" un valor. Aquí `pad_left` no convierte un vacío en `00000000`:", "")
ej(["digits", {"pad_left": {"width": 8}}], ["", "---", "7", "12345678"])
sec("2.3 El orden de los pasos es el orden escrito", 3)
w("Los pasos se aplican de izquierda a derecha. La sección 6 muestra, pareja por pareja, cuándo el orden cambia el resultado.", "")
sec("2.4 Mayúsculas, minúsculas y acentos: solo el alfabeto latino, sin normalización Unicode", 3)
w("`lower`/`upper` usan las reglas del motor para el alfabeto latino. **No** se aplica normalización Unicode (NFC/NFKC): una `é` escrita como una sola letra y una `é` escrita como `e` + acento combinado son valores distintos, y `strip_accents` solo conoce las letras precompuestas de su tabla (`áàâäãå éèêë íìîï óòôöõ úùûü ýÿ ç ñ` y sus mayúsculas).", "")
ej(["strip_accents"], ["Peña", "Pérez", "Ångström", "é", "日本語"], note="La `e` con acento combinado (`e` + U+0301) y el texto en japonés **no se tocan**: están fuera de la tabla.")
sec("2.5 Todo se convierte a texto antes de normalizar", 3)
w("Una columna numérica se convierte a texto con `cast(string)` de Spark. Para enteros no hay sorpresas (`12345678` → `\"12345678\"`), pero **un `double` se escribe en notación científica** cuando es grande. "
  "Comprobado con Spark 3.5.3 local:", "",
  "| Valor en la columna (tipo) | Texto que ve el normalizador |", "|---|---|",
  "| `12345678` (`int`) | `\"12345678\"` |",
  "| `20240131` (`int`) | `\"20240131\"` |",
  "| `12345678.0` (`double`) | `\"1.2345678E7\"` |",
  "| `1.0E10` (`double`) | `\"1.0E10\"` |",
  "| `true` (`boolean`) | `\"true\"` |", "",
  "**Consecuencia:** un documento guardado como `double` se rompe (`1.2345678E7`). Declare identificadores como `string` (o `bigint`/`int` si caben) en el origen o en la ingesta. "
  "La vista previa de Python escribe `12345678.0`: con tipos no texto, **la vista previa puede diferir del job**; confíe en el job (o use datos como `string`).", "")
sec("2.6 Mismo valor normalizado + mismo dominio + misma llave = mismo token", 3)
w("El token depende de **cuatro cosas**: el valor normalizado, el `domain`, la `key_version` y el aislamiento (`project` o `table`). Cambie cualquiera y cambia el token:", "")
v = "12345678"
w("| Cambio | Token (demo) |", "|---|---|",
  f"| Base: dominio `persona_id`, aislamiento `project` | {short(tok(v, 'none', 'persona_id'))} |",
  f"| Otro dominio: `cliente_id` | {short(tok(v, 'none', 'cliente_id'))} |",
  f"| Aislamiento `table` en la tabla `clientes` | {short(tok(v, 'none', 'persona_id', 'table', 'clientes'))} |",
  f"| Aislamiento `table` en la tabla `ventas` | {short(tok(v, 'none', 'persona_id', 'table', 'ventas'))} |",
  f"| Un carácter distinto (`12345679`) | {short(tok('12345679', 'none', 'persona_id'))} |", "",
  "Con aislamiento `project` el token es **el mismo en todas las tablas del proyecto** (permite el *join*); con `table` es distinto en cada tabla (sin *join*, máxima separación). "
  "Una diferencia de un solo carácter cambia **todo** el token: no hay tokens \"parecidos\".", "")
sec("2.7 Cambiar la normalización de una columna ya publicada cambia sus tokens", 3)
w("Cambiar los pasos, la plantilla, su versión, el `domain` o la `key_version` de una columna ya publicada **cambia sus tokens**. Las particiones antiguas conservan los tokens viejos y las nuevas llevan los nuevos: "
  "**no se unen entre sí** hasta reprocesar todo con `cg3 anon run <nombre> --env <ambiente> --force`. La UI lo avisa (\"Cambia los tokens de esta columna\"). Ver [sección 10](#10-versionar-migrar-y-retirar-plantillas).", "")
sec("2.8 Las expresiones regulares son de Java", 3)
w("Los pasos `replace` y `null_if` (con `pattern`) y el normalizador `regex` los ejecuta **Spark (Java)** en el job. La vista previa y `cg3 anon preview` los evalúan con Python. "
  "Para patrones simples coinciden; para los complejos, pruebe en ambos. Diferencias a recordar: los grupos con nombre son `(?<nombre>…)` en Java (no `(?P<nombre>…)`, que se rechaza), "
  "la referencia al grupo en el reemplazo es `$1` (no `\\1`), `(?s)` hace que `.` incluya saltos de línea, y las banderas como `(?i)` deben ir **al comienzo** del patrón (Python rechaza `^(?i)…`).", "")

# ============================================================================================ 3
sec("3. Normalizadores simples")
w("Se escriben como un texto (`normalizer: digits`) o un objeto (`phone`, `regex`). Son la forma más corta cuando una sola regla basta. Si necesita dos o más reglas, use una lista de pasos ([sección 4](#4-los-12-pasos-del-normalizador-por-pasos)) o una plantilla.", "")
simple = [
    ("none", "No normaliza: el valor se hashea tal cual (solo nulo y vacío siguen siendo nulos). **Es el valor por defecto y casi nunca lo que quiere** para identificadores.", ["12345678", " 12345678", ""]),
    ("trim", "Quita espacios en blanco **de los bordes** (incluye tabulaciones, saltos de línea y los espacios Unicode: `U+00A0`, `U+2003`, `U+3000`…). No toca los espacios del interior.", ["  Ana Ruiz  ", "\tAna\n", " 12345 ", "Ana  Ruiz"]),
    ("lower", "Todo a minúsculas.", ["JUAN.PEREZ", "Juan Pérez", "ÑANDÚ"]),
    ("upper", "Todo a mayúsculas.", ["ab-123", "Juan Pérez", "ñandú"]),
    ("digits", "Deja **solo los dígitos 0-9**; todo lo demás se elimina (letras, signos, espacios).", ["12.345.678-9", "+51 987 654 321", "DNI: 4567", "ABC"]),
    ("alnum_upper", "Deja solo letras A-Z y dígitos (sin acentos ni `ñ`: los caracteres no ASCII **se eliminan**) y lo pasa a mayúsculas. Es el normalizador clásico para códigos y placas.", ["ab-123 xy", "12.345.678-k", "Peña-01", "***"]),
    ("email", "`trim` + `lower`. **No** quita puntos, `+etiquetas` ni cambia dominios: `juan.perez@x.com` y `juanperez@x.com` siguen siendo personas distintas.", ["  Juan.Perez@Example.COM ", "juan.perez@example.com", "juan.perez+promo@example.com"]),
]
for name, desc, vals in simple:
    sec(f"3.{[s[0] for s in simple].index(name) + 1} `{name}`", 3)
    w(desc, "")
    cfg(name)
    ej(name, vals)

sec("3.8 `phone`", 3)
w("Deja solo dígitos, quita un `00` inicial (prefijo internacional de marcado) y, **si indica `default_country_code` y `national_length`**, antepone el código de país a los números que tengan exactamente esa longitud (los locales). "
  "Sirve para unificar `987654321` con `+51 987 654 321`. Con `national_length` sin `default_country_code` la validación falla.", "")
ph = {"type": "phone", "default_country_code": "51", "national_length": 9}
w("**Sin parámetros** (solo dígitos y quitar `00`):", "")
ej({"type": "phone"}, ["+51 987 654 321", "0051987654321", "987654321", "(01) 234-5678"])
w("**Con `default_country_code: \"51\"` y `national_length: 9`** (los números de 9 dígitos reciben el 51):", "")
cfg(ph, name="telefono", dominio="telefono")
ej(ph, ["+51 987 654 321", "0051987654321", "987654321", "987-654-321", "(01) 234-5678", "+34 612 345 678"], dominio="telefono",
   note="Limitaciones: `phone` antepone el código a **cualquier** número de exactamente 9 dígitos. Por eso el fijo `(01) 234-5678` (que con el 0 inicial tiene 9 dígitos) también recibe el `51` (`51012345678`), y un número español escrito **sin** prefijo lo recibiría igual (el de la última fila no, porque ya trae `34`). "
        "Para reglas por país use las plantillas `telefono_*` ([sección 12](#12-catálogo-de-referencia-con-ejemplos)).")

sec("3.9 `regex`", 3)
w("Un solo `regexp_replace` de Java: `pattern` (obligatorio) y `replace` (por defecto vacío; `$1` referencia grupos). Úselo solo si ninguna combinación de pasos sirve: **un normalizador por pasos con `replace` hace lo mismo y se puede combinar**.", "")
rx = {"type": "regex", "pattern": "^CL-", "replace": ""}
cfg(rx, name="codigo")
ej(rx, ["CL-00123", "CL-ABC", "PE-00123", "cl-00123"], note="Distingue mayúsculas: `cl-00123` no coincide. Para ignorar mayúsculas use `(?i)` en el patrón o pase antes por `upper` en un normalizador por pasos.")
rx2 = {"type": "regex", "pattern": "([0-9]{3})-([0-9]{4})", "replace": "$1$2"}
ej(rx2, ["555-1234", "555 1234", "5551234"], note="`$1$2` junta los dos grupos.")

# ============================================================================================ 4
sec("4. Los 12 pasos del normalizador por pasos")
w("Un normalizador por pasos es una **lista**; cada paso es un nombre o un objeto con **una sola clave**. Hasta 12 pasos. Se aplican en orden y un vacío en cualquier punto sale nulo.", "")
w("```yaml", "normalizer:", "  - trim                                  # paso sin argumentos: solo el nombre",
  "  - digits",
  "  - {pad_left: {width: 8}}               # paso con argumentos: un objeto de UNA clave",
  "  - {null_if: {values: [\"0\"], pattern: \"^0+$\"}}", "```", "")
w("| Paso | Argumentos | Qué hace |", "|---|---|---|",
  "| `trim` | — | Quita espacios (incluye Unicode) de los bordes |",
  "| `lower` | — | Minúsculas |",
  "| `upper` | — | Mayúsculas |",
  "| `digits` | — | Solo dígitos 0-9 |",
  "| `alnum` | — | Solo letras A-Z/a-z y dígitos; **no cambia** mayúsculas ni minúsculas; elimina acentos y `ñ` (caracteres no ASCII) |",
  "| `strip_leading_zeros` | — | Quita ceros iniciales; un valor solo de ceros queda `0` (no se vacía) |",
  "| `strip_accents` | — | Cambia letras acentuadas por la base (`á→a`, `ñ→n`, `ç→c`); lo que no está en la tabla no se toca |",
  "| `pad_left` | `width` (1-64), `char` (una letra o dígito; por defecto `0`) | Rellena a la izquierda hasta `width`; **nunca recorta** |",
  "| `take_last` | entero 1-64 | Se queda con los últimos *n* caracteres (si es más corto, no cambia) |",
  "| `take_first` | entero 1-64 | Se queda con los primeros *n* caracteres |",
  "| `replace` | `pattern` (1-200 caracteres), `with` (por defecto vacío) | Reemplazo con regex de Java (`$1` en `with`) |",
  "| `null_if` | lista de textos, u objeto con `values` (hasta 50 textos de 1-64 caracteres) y/o `pattern` | Vuelve **nulo** el valor si coincide **exactamente** con alguno de `values` o si el `pattern` encuentra coincidencia |",
  "")
steps_docs = [
    ("trim", "trim", ["  12345 ", "\t12345\n", "12 345", " "], "Los espacios del interior no se tocan (`12 345` queda igual). Un valor de solo espacios queda vacío → nulo."),
    ("lower", "lower", ["ABC-Def", "ÑANDÚ", "123"], None),
    ("upper", "upper", ["abc-Def", "ñandú", "123"], None),
    ("digits", "digits", ["(01) 234-5678", "ABC-123", "٣٤٥"], "Solo los dígitos ASCII `0-9` cuentan: los dígitos de otros alfabetos (`٣٤٥`, árabe) **se eliminan**."),
    ("alnum", "alnum", ["ab-12 Cd", "José-01", "A_B.C"], "`José` pierde la `é` porque no es ASCII: use `strip_accents` **antes** (sección 6)."),
    ("strip_leading_zeros", "strip_leading_zeros", ["000123", "0", "000", "100", "0a0", "00 12"], "`000` y `0` quedan en `0` (nunca se vacía un valor formado solo por ceros). Combínelo con `null_if` si `0` es basura."),
    ("strip_accents", "strip_accents", ["Peña", "ÁÉÍÓÚ", "Çatalhöyük", "Zoë"], None),
    ({"pad_left": {"width": 8}}, "pad_left (ancho 8, relleno 0)", ["123", "12345678", "123456789", ""], "Solo rellena: `123456789` (más largo que 8) queda intacto, no se recorta. Un vacío sigue vacío → nulo."),
    ({"pad_left": {"width": 6, "char": "X"}}, "pad_left con `char`", ["123", "AB"], "`char` es una sola letra o dígito."),
    ({"take_last": 4}, "take_last: 4", ["123456789", "123", "1234"], "Un valor de 4 o menos caracteres no cambia."),
    ({"take_first": 3}, "take_first: 3", ["123456789", "12", "abc"], None),
    ({"replace": {"pattern": "[^0-9]", "with": ""}}, "replace: quitar todo lo que no sea dígito", ["12-34 x", "abc"], "`with` vacío = quitar. Si el resultado queda vacío, sale nulo."),
    ({"replace": {"pattern": "\\s+", "with": " "}}, "replace: espacios repetidos a uno", ["Ana    Ruiz", "Ana Ruiz", "Ana\t\tRuiz"], "`\\s+` en Java incluye tabulaciones y saltos de línea."),
    ({"replace": {"pattern": "^(\\d{3})(\\d{4})$", "with": "$1-$2"}}, "replace con grupos (`$1-$2`)", ["5551234", "55512345"], "El segundo valor tiene 8 dígitos y no coincide con el patrón: queda igual."),
    ({"null_if": ["0", "N/A"]}, "null_if con lista de valores", ["0", "N/A", "n/a", "00", "123"], "Compara **exactamente**: `n/a` y `00` **no** coinciden (use `lower` antes, o `pattern`)."),
    ({"null_if": {"pattern": "^0+$"}}, "null_if con pattern", ["0", "000000", "0123", "123"], "`^0+$`: solo ceros. `0123` no coincide."),
    ({"null_if": {"values": ["SIN DATO"], "pattern": "^-+$"}}, "null_if con `values` y `pattern` a la vez", ["SIN DATO", "---", "sin dato", "-"], "Se anula si cumple **cualquiera** de las dos condiciones."),
]
for i, (spec, title, vals, note) in enumerate(steps_docs, 1):
    sec(f"4.{i} {title}", 3)
    cfg([spec], name="documento")
    ej([spec], vals, note=note)

# ============================================================================================ 5
sec("5. Combinaciones: recetas probadas")
w("Patrones que se repiten. Cada receta indica **cuándo usarla**, la secuencia (con el *porqué* de su orden) y ejemplos con valores sucios reales.", "")
RE = [
    ("5.1 Identificador numérico con separadores", "DNI, cédula, cuenta: llega con puntos, guiones o espacios.", ["trim", "digits"],
     ["12.345.678", "12345678", " 12-345-678 ", "DNI 12345678"], "Orden: `trim` primero es redundante aquí (`digits` ya quita los espacios) pero deja la intención clara; `digits` hace el trabajo."),
    ("5.2 Identificador numérico con ceros a la izquierda que a veces se pierden", "Una hoja de cálculo le quitó el cero a `01234567`.", ["trim", "digits", {"pad_left": {"width": 8}}],
     ["01234567", "1234567", " 1234567 ", "12345678"], "`pad_left` va **después** de `digits`: primero se limpia, luego se rellena."),
    ("5.3 Igual que 5.2, pero ceros y basura son nulos", "El origen usa `0` o `00000000` para \"sin dato\".", ["trim", "digits", {"null_if": {"pattern": "^0+$"}}, {"pad_left": {"width": 8}}],
     ["01234567", "1234567", "0", "00000000", "N/A", ""], "`null_if` va **antes** de `pad_left`. Con `pattern: \"^0+$\"` también funcionaría después, pero con `values: [\"0\"]` no, porque `pad_left` ya habría convertido `0` en `00000000` (ver 6.2.1 y 7.9)."),
    ("5.4 Identificador con ceros que a veces sobran", "Unas fuentes guardan `0012345`, otras `12345`.", ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}],
     ["0012345", "12345", "0", "000"], "`strip_leading_zeros` deja `0` en los ceros puros; `null_if` los convierte en nulo."),
    ("5.5 Identificador alfanumérico con dígito verificador (RUT)", "`12.345.678-k`, `12345678K`, `012345678-K`.", ["trim", "alnum", "upper", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}],
     ["12.345.678-k", "12345678K", "012345678-K", "0-0"], "No use `digits`: perdería la `K`. `upper` va antes o después de `alnum` indistintamente; `strip_leading_zeros` va después de `alnum` para que los guiones no estorben."),
    ("5.6 Código alfanumérico (producto, placa, póliza)", "`ab-123 xy`, `AB123XY`.", ["trim", "alnum", "upper"], ["ab-123 xy", "AB123XY", " Ab_123.Xy "], "El normalizador simple `alnum_upper` hace lo mismo en una línea."),
    ("5.7 Nombre completo (si de verdad debe unirse por nombre)", "Con tildes, mayúsculas y espacios dobles. **Poco recomendable como llave** (ver 7.13), pero a veces no hay otra.",
     ["trim", "strip_accents", "lower", {"replace": {"pattern": "\\s+", "with": " "}}], ["  José  Peña ", "JOSE PENA", "jose peña", "José\tPeña"], "`strip_accents` antes de `lower` (da igual el orden entre ambos aquí) y el `replace` al final, cuando ya no hay mayúsculas."),
    ("5.8 Correo electrónico", "Mayúsculas y espacios.", "email", ["Juan.Perez@Example.com", " juan.perez@example.com ", "JUAN.PEREZ@EXAMPLE.COM"], "Con el normalizador simple `email` basta; no intente \"unificar\" los puntos de Gmail."),
    ("5.9 Teléfono móvil de un solo país con y sin prefijo", "`+51 987 654 321`, `987654321`, `0051 987654321`.", ["trim", "digits", {"replace": {"pattern": "^(00)?51(?=[0-9]{9}$)", "with": ""}}],
     ["+51 987 654 321", "0051987654321", "987654321", "987-654-321"], "El `replace` usa una **búsqueda hacia delante** `(?=[0-9]{9}$)`: solo quita el `51` cuando lo que sigue son exactamente 9 dígitos."),
    ("5.10 Teléfono: últimos N dígitos (solo si sabe que es seguro)", "Todos los números son del mismo país y llegan con prefijos variables.", ["digits", {"take_last": 9}],
     ["+51 987 654 321", "987654321", "0051987654321"], "Riesgo de colisión si hay números de otros países: ver 7.4."),
    ("5.11 IMEI / IMSI", "Dígitos de longitud fija; a veces con guiones o espacios.", ["digits", {"null_if": {"pattern": "^0+$"}}],
     ["35-209900-176148-1", "352099001761481", "000000000000000"], "No use `take_first`/`take_last` para \"corregir\" la longitud: oculta datos corruptos (ver 7.5)."),
    ("5.12 Valor que viene con texto basura", "El origen escribe `SIN DATO`, `N/A`, `-`, `NULL`.", ["trim", "upper", {"null_if": ["SIN DATO", "N/A", "NULL", "-"]}],
     ["sin dato", " N/A ", "n/a", "Null", "-", "ABC"], "`upper` **antes** de `null_if`: `null_if` compara exacto y distingue mayúsculas."),
    ("5.13 Documento de un país con prefijo de tipo", "`DNI-12345678`, `12345678`.", ["trim", {"replace": {"pattern": "(?i)^DNI-?", "with": ""}}, "digits"],
     ["DNI-12345678", "dni 12345678", "12345678"], "El `(?i)` va **dentro** del patrón y **al comienzo** (`(?i)^DNI-?`): Java lo acepta en cualquier posición, pero la vista previa (Python) rechaza una bandera global que no esté al inicio (`^(?i)…` da error)."),
    ("5.14 Código de cliente con ceros significativos", "Los ceros **sí** importan (`007` ≠ `7`): solo limpia separadores y mayúsculas.", ["trim", "alnum", "upper"],
     ["cli-007", "CLI007", "cli-7"], "No agregue `strip_leading_zeros`: `CLI007` y `CLI7` serían la misma persona."),
]
for title, when, spec, vals, note in RE:
    sec(title, 3)
    w(f"**Cuándo:** {when}", "")
    cfg(spec)
    ej(spec, vals, note=note)

# ============================================================================================ 6
sec("6. El orden de los pasos: todas las parejas")
w("Dos pasos pueden **conmutar** (da igual el orden) o **no** (el resultado cambia). Esta sección compara **las 66 parejas** de 12 pasos representativos sobre un corpus de prueba. "
  "Cuando el orden importa, la tabla muestra **una entrada concreta** y los dos resultados; cuando no se encontró diferencia en el corpus, se indica \"no\" (eso no es una demostración matemática, pero el corpus incluye espacios, acentos, ceros, texto y vacíos).", "")
PASOS = {
    "trim": "trim", "lower": "lower", "upper": "upper", "digits": "digits", "alnum": "alnum", "strip_leading_zeros": "strip_leading_zeros",
    "strip_accents": "strip_accents", "pad_left(8)": {"pad_left": {"width": 8}}, "take_last(5)": {"take_last": 5}, "take_first(3)": {"take_first": 3},
    "replace(-→_)": {"replace": {"pattern": "-", "with": "_"}}, "null_if(0,N/A)": {"null_if": ["0", "N/A"]},
}
CORPUS = ["  Ab-0012 ", "ÁÉ 0099", "000", "0", "12345678901", "a.b-c", "N/A", "0-0", "ñandú 007", "n/a", "  ", "x"]
w(f"<!-- cg3-orden-pasos {json.dumps(PASOS, ensure_ascii=False)} -->",
  f"<!-- cg3-orden-corpus {json.dumps(CORPUS, ensure_ascii=False)} -->",
  "| Paso A | Paso B | ¿Importa el orden? | Entrada | A luego B | B luego A |", "|---|---|---|---|---|---|")
imp = 0
nomatter = []
for a, b in itertools.combinations(PASOS, 2):
    diff = None
    for v in CORPUS:
        ra, rb = norm(v, [PASOS[a], PASOS[b]]), norm(v, [PASOS[b], PASOS[a]])
        if ra != rb:
            diff = (v, ra, rb)
            break
    if diff:
        imp += 1
        v, ra, rb = diff
        w(f"| `{a}` | `{b}` | **Sí** | {q(v)} | {q(ra) if ra is not None else 'nulo'} | {q(rb) if rb is not None else 'nulo'} |")
    else:
        nomatter.append((a, b))
        w(f"| `{a}` | `{b}` | no | — | — | — |")
w("", f"**Resumen:** de 66 parejas, el orden **importa en {imp}** y no se encontró diferencia en {66 - imp}. "
  "Conclusión práctica: los pasos que solo \"limpian\" (`trim`, `digits`, `alnum`, `strip_accents`) conmutan casi siempre entre sí (la excepción obvia es `lower`/`upper`: el último gana), pero **cualquier paso que mire el contenido** (`null_if`, `replace`, `pad_left`, `take_*`, `strip_leading_zeros`) **depende de lo que hizo el paso anterior**.", "")
sec("6.1 Orden recomendado", 3)
w("Cuando dude, use este orden. Casi siempre funciona:", "",
  "```mermaid", "flowchart LR",
  "    A[1. Limpiar bordes<br/>trim] --> B[2. Unificar<br/>lower / upper /<br/>strip_accents]",
  "    B --> C[3. Quitar ruido<br/>digits / alnum / replace]",
  "    C --> D[4. Ajustar forma<br/>strip_leading_zeros /<br/>take_* / pad_left]",
  "    D --> E[5. Anular basura<br/>null_if]",
  "```", "",
  "Excepción: `null_if` va **antes** de `pad_left` si lo que quiere anular son ceros (`0`), porque `pad_left` los convierte en `0000…`. Si anula con `pattern: \"^0+$\"` también funciona después. Regla simple: **anule la basura lo antes que pueda**, justo después de limpiar.", "")
sec("6.2 Cinco órdenes que dan resultados distintos (con ejemplos completos)", 3)
cases = [
    ("6.2.1 `pad_left` antes o después de `null_if`", {"pad_left": {"width": 8}}, {"null_if": ["0"]}, ["0", "7", "00"], "pad_left → null_if: `0` se rellena a `00000000` y `null_if [\"0\"]` ya no lo encuentra. null_if → pad_left: `0` se anula."),
    ("6.2.2 `alnum` antes o después de `strip_accents`", "alnum", "strip_accents", ["Peña", "José", "Muñoz"], "alnum → strip_accents: `alnum` elimina `ñ`/`é` (no son ASCII) y `strip_accents` ya no encuentra qué cambiar: `Peña` → `Pea`. strip_accents → alnum conserva las letras base."),
    ("6.2.3 `take_last` antes o después de `digits`", {"take_last": 4}, "digits", ["12-34-56", "ab12", "1234567"], "take_last → digits: toma 4 caracteres **con** guiones y luego quita lo no numérico (quedan 2 o 3 dígitos). digits → take_last: toma 4 dígitos."),
    ("6.2.4 `upper` antes o después de un `replace` sensible a mayúsculas", "upper", {"replace": {"pattern": "^DNI", "with": ""}}, ["dni123", "DNI123", "Dni123"], "El patrón `^DNI` solo reconoce mayúsculas. Si `upper` va después, `dni123` no se limpia."),
    ("6.2.5 `strip_leading_zeros` antes o después de `pad_left`", "strip_leading_zeros", {"pad_left": {"width": 6}}, ["000123", "123", "7"], "strip → pad: `000123` → `123` → `000123` (se vuelve a rellenar: ancho fijo de 6). pad → strip: el `strip` deshace el relleno y queda `123` (o `7`): **se pierde el ancho fijo**."),
]
for title, a, b, vals, note in cases:
    sec(title, 3)
    w(f"**A → B:** `{y([a, b])}` &nbsp;&nbsp; **B → A:** `{y([b, a])}`", "")
    w(f'<!-- cg3-orden-caso {json.dumps({"a": a, "b": b}, ensure_ascii=False)} -->',
      "| Valor original | A luego B | B luego A |", "|---|---|---|")
    for v in vals:
        ra, rb = norm(v, [a, b]), norm(v, [b, a])
        w(f"| {q(v)} | {q(ra) if ra is not None else 'nulo'} | {q(rb) if rb is not None else 'nulo'} |")
    w("", note, "")

# ============================================================================================ 7
sec("7. Lo que no se recomienda hacer")
w("Cada punto muestra **qué se escribió, qué pasa con datos reales y por qué es un problema**. Los dos daños más graves son: **falsos positivos** (dos personas distintas con el mismo token, que se *unen* sin serlo) y **falsos negativos** (la misma persona con tokens distintos, que **no** se une). "
  "Un falso positivo es peor: genera datos erróneos sin que nadie lo note.", "")


def anti(title, spec, vals, problem, alt=None, dominio="persona_id"):
    sec(title, 3)
    w(f"**Escrito:** `normalizer: {y(spec)}`", "")
    ej(spec, vals, dominio=dominio)
    w(f"**Problema:** {problem}", "")
    if alt:
        w(f"**Mejor:** {alt}", "")


anti("7.1 `hash` sin normalizador en un identificador que se va a unir", "none", ["12345678", " 12345678", "12.345.678", "12345678 "],
     "Cuatro formas de escribir la misma persona dan cuatro tokens: el *join* entre tablas pierde filas **sin avisar**.", "una plantilla del catálogo o `[trim, digits]`.")
anti("7.2 `digits` en un código alfanumérico", ["digits"], ["CLI-00123", "PRV-00123", "ADM-00123"],
     "Los tres códigos pertenecen a **entidades distintas** pero quedan igual (`00123`) y comparten token: **falso positivo**.", "`[trim, alnum, upper]` (conserva las letras).")
anti("7.3 `strip_leading_zeros` donde los ceros son significativos", ["strip_leading_zeros"], ["007", "7", "0007", "00"],
     "`007` (agente 7 de la sede 00) y `7` quedan igual: **falso positivo**. Úselo solo si sabe que los ceros son relleno (cédulas, DNI numéricos).", "`[trim, alnum, upper]` si los ceros cuentan.")
anti("7.4 `take_last` para \"arreglar\" prefijos de teléfono", ["digits", {"take_last": 9}], ["+51 987 654 321", "+34 987 654 321", "+57 987 654 321", "987654321"],
     "Los números de **Perú, España y Colombia** que terminan igual comparten token: **falso positivo entre países**. Solo es seguro si todos los números son del mismo país.", "la plantilla `telefono_<país>` (quita solo el prefijo de ese país) o una regla que quite `51` solo cuando sobran 9 dígitos.")
anti("7.5 `take_first` o `take_last` para forzar una longitud", ["digits", {"take_first": 10}], ["20123456789", "20123456780", "2012345678"],
     "Dos RUC distintos (`…789` y `…780`) quedan en `2012345678`: **falso positivo**. Además, un valor corrupto de longitud errónea se mezcla con uno válido.", "no recorte; deje que los valores inválidos den tokens propios (o anúlelos con `null_if`).")
anti("7.6 `lower` en identificadores que distinguen mayúsculas", ["lower"], ["aB3xK9", "AB3XK9", "ab3xk9"],
     "Los tres son identificadores **distintos** (base62, tokens de sesión, claves) pero comparten token: **falso positivo**.", "no normalice mayúsculas si el identificador las distingue (`none` o `trim`).")
anti("7.7 `replace` demasiado amplio", [{"replace": {"pattern": "0", "with": ""}}], ["1001", "11", "10", "0"],
     "Quitar **todos** los ceros mezcla `1001` con `11` y `10` con `1`: **falso positivo**, y `0` queda nulo.", "pregunte qué ceros sobran (los iniciales: `strip_leading_zeros`).")
anti("7.8 `replace` que lo borra todo", [{"replace": {"pattern": ".*", "with": ""}}], ["12345678", "abc", ""],
     "Todo queda vacío → **todas las filas salen nulas**: se pierde la columna entera sin ningún error. Compruebe siempre con la vista previa.", None)
anti("7.9 `pad_left` antes de `null_if` con valores exactos", [{"pad_left": {"width": 8}}, {"null_if": ["0"]}], ["0", "7", "00000000"],
     "El `0` se rellena a `00000000` y `null_if [\"0\"]` no lo reconoce: **todos los `0` comparten un token** (todas las personas sin dato \"se unen\").", "primero `null_if`, luego `pad_left` (o `null_if` con `pattern: \"^0+$\"`).")
anti("7.10 `null_if` con valores que distinguen mayúsculas", [{"null_if": ["N/A", "SIN DATO"]}], ["N/A", "n/a", "Sin dato", "SIN DATO"],
     "`n/a` y `Sin dato` **no** se anulan y reciben un token compartido por todas las filas con ese texto.", "`[trim, upper, {null_if: [...]}]`.")
anti("7.11 `alnum` antes de `strip_accents`", ["alnum", "strip_accents"], ["Peña", "Pea", "Muñoz", "Muoz"],
     "`alnum` elimina la `ñ` y deja `Pea`/`Muoz`: `Peña` y `Pea` (otra persona) comparten token: **falso positivo**.", "`strip_accents` primero: `[strip_accents, alnum]` da `Pena`/`Munoz`.")
anti("7.12 `alnum` sobre correos", ["alnum", "lower"], ["juan.perez@example.com", "juanperez@example.com", "juan_perez@example.com", "juan.perez@example.org"],
     "Los puntos y guiones del correo **distinguen** personas (`juan.perez` ≠ `juanperez`), pero `alnum` los borra: tres personas distintas comparten token. (El dominio `.org` queda distinto solo porque es otra palabra.)", "el normalizador simple `email` (solo `trim` + `lower`).", dominio="email")
anti("7.13 Hashear nombres y apellidos como si fueran identificadores", ["trim", "strip_accents", "lower"], ["Juan Pérez", "juan perez", "Juan  Pérez", "Juan Perez Soto"],
     "Dos personas pueden llamarse igual (**homónimos**: falso positivo) y una persona se escribe de muchas formas (falso negativo, como `Juan  Pérez` con dos espacios). Un nombre **no es un identificador**: use el documento.", "unir por documento; si no hay otra llave, acepte que el resultado es aproximado y documéntelo.", dominio="nombre")
anti("7.14 Normalizadores distintos para el mismo dominio en tablas distintas", ["digits"], ["12.345.678"],
     "Si la tabla A usa `digits` y la tabla B usa `none` para el **mismo dominio**, el mismo documento da dos tokens y el *join* falla (ver abajo).", "una **plantilla** del catálogo en todas las tablas del dominio.")
w("Comparación del mismo valor `12.345.678` con dos normalizadores en el mismo dominio:", "")
w("| Tabla | Normalizador | Token (demo) |", "|---|---|---|",
  f"| `clientes` | `digits` | {short(tok('12.345.678', ['digits']))} |",
  f"| `ventas` | `none` | {short(tok('12.345.678', 'none'))} |", "")
sec("7.15 Más pasos de los necesarios", 3)
w("Agregar pasos \"por si acaso\" no daña, pero oculta la intención y complica los cambios futuros. Estas dos secuencias dan **exactamente** lo mismo:", "")
ej(["trim", "trim", "digits", "digits"], ["  12.345 ", "A1B2"], note="`digits` ya quita los espacios y se aplica una sola vez: basta `[digits]`.")
sec("7.16 Hashear datos de pocos valores posibles", 3)
w("Sexo, estado civil, `activo/inactivo`, país, departamento: con tan pocos valores, un token **se descubre por frecuencia** (el token más frecuente es probablemente el valor más frecuente) aunque no se conozca la llave. "
  "La normalización no arregla esto. Use `keep` (si no es sensible), `redact` o generalice.", "")
ej(["trim", "upper"], ["M", "F", "M", "M", "F"], dominio="sexo", note="Observe que `M` aparece 3 veces con el mismo token: quien vea la tabla ve la distribución sin conocer la llave.")
sec("7.17 Expresiones regulares con retroceso catastrófico", 3)
w("Patrones como `(a+)+$` pueden tardar un tiempo exponencial con ciertos textos. La vista previa corta a los 10 segundos con un error; **en el job de Glue no hay ese tope**, y una sola fila problemática puede detener el procesamiento. "
  "Escriba patrones simples, anclados y sin cuantificadores anidados; prefiera los pasos (`digits`, `alnum`, `trim`…) a una regex.", "")
sec("7.18 Cambiar una plantilla o un paso \"en caliente\"", 3)
w("Editar los pasos de una columna ya anonimizada, o cambiar la versión de su plantilla, cambia los tokens y rompe los *joins* con lo ya publicado hasta reprocesar todo. Planifíquelo ([sección 10](#10-versionar-migrar-y-retirar-plantillas)).", "")
sec("7.19 Normalizar columnas `double`", 3)
w("Un `double` se convierte a texto como `1.2345678E7` ([sección 2.5](#25-todo-se-convierte-a-texto-antes-de-normalizar)). Un `digits` sobre ese texto da `123456787`: un identificador **incorrecto sin ningún error**. Declare los identificadores como `string`.", "")
ej(["digits"], ["1.2345678E7", "12345678"], note="La primera fila es lo que vería un `double` de valor `12345678.0` convertido a texto por Spark.")
sec("7.20 Probar solo con los valores \"bonitos\"", 3)
w("Pruebe siempre con **valores sucios reales**: vacíos, espacios, ceros, `N/A`, acentos, mayúsculas, prefijos y valores muy largos o cortos. La UI tiene \"Probar con valores de ejemplo\" y el CLI `cg3 anon preview`.", "")

# ============================================================================================ 8
sec("8. Plantillas: cómo funcionan")
w("![Plantillas versionadas del catálogo](assets/diagramas/generated_images/CG3-plantillas-normalizacion.png)", "")
w("Una **plantilla** es una secuencia de pasos con **nombre** (alias) y **versión**, publicada en un catálogo único. En lugar de que cada equipo escriba su propia secuencia para el DNI de Perú, "
  "todos escriben `normalizer: {template: dni_pe, version: 1}` y **todos normalizan igual**. Por eso dos tablas de equipos distintos pueden unirse por DNI.", "",
  "```mermaid", "sequenceDiagram",
  "    participant ADM as Administrador / arquitecto",
  "    participant SCH as anon.schema.json (catálogo)",
  "    participant DE as Data engineer",
  "    participant CLI as cg3 anon deploy / UI",
  "    participant S3 as Config en S3",
  "    participant JOB as Job de anonimización",
  "    ADM->>SCH: crea dni_pe v1 (pasos + ejemplos)",
  "    DE->>CLI: normalizer: {template: dni_pe, version: 1}",
  "    CLI->>SCH: busca dni_pe v1",
  "    CLI->>S3: sube la config con los pasos COPIADOS",
  "    JOB->>S3: lee la config (no lee el catálogo)",
  "    JOB->>JOB: aplica los pasos y calcula el token",
  "```", "",
  "**Propiedades que importan:**", "",
  "| Propiedad | Qué significa en la práctica |", "|---|---|",
  "| **Alias + versión fija** | La config declara `{template, version}`. Una versión nueva **nunca** se aplica sola |",
  "| **Los pasos se copian al desplegar** | Lo desplegado no cambia aunque el catálogo cambie después; el job no necesita el catálogo |",
  "| **Una versión publicada no se modifica** | Un cambio de regla es una versión nueva (`2`); las viejas se conservan |",
  "| **Solo el administrador edita el catálogo** | El data engineer **elige**, no edita; si necesita algo propio, usa pasos propios |",
  "| **Cada versión trae ejemplos** | Las pruebas verifican que los ejemplos, la referencia de Python y Spark den lo mismo |",
  "| **Cada equipo puede recortar el catálogo** | Borrar las plantillas de países que no usa es seguro (ver [sección 10.4](#104-recortar-el-catálogo-por-país)) |", "")
sec("8.1 Dónde vive el catálogo", 3)
w("En `schema/anon.schema.json`, en la clave de nivel superior **`x-normalizer-templates`**. Es JSON; cada entrada es un alias:", "",
  "```json",
  json.dumps({"x-normalizer-templates": {"dni_pe": {"pais": DNI["pais"], "tipo": DNI["tipo"], "descripcion": DNI["descripcion"], "current": 1,
              "versions": {"1": {"steps": DNI["versions"]["1"]["steps"], "examples": DNI["versions"]["1"]["examples"][:3]}}}}},
             ensure_ascii=False, indent=2),
  "```", "",
  "| Campo | Obligatorio | Qué es |", "|---|---|---|",
  "| *clave* (`dni_pe`) | sí | **Alias**: minúsculas, dígitos y `_`; empieza con letra; entre 2 y 41 caracteres. Convención: `<qué>_<país>` |",
  "| `pais` | sí | Código ISO de 2 letras en mayúsculas (`PE`) o vacío (`\"\"`) para plantillas genéricas |",
  "| `tipo` | sí | `documento` o `telefono` (la UI lo muestra; puede añadir otros) |",
  "| `descripcion` | sí | Una o dos frases: **qué formato asume**, qué hace y **qué no cubre**. La UI la muestra |",
  "| `current` | sí | Número de la versión vigente: la que ofrece la UI. Debe existir en `versions` |",
  "| `versions` | sí | Objeto `\"1\"`, `\"2\"`… (consecutivas, sin saltos) |",
  "| `versions.N.steps` | sí | Lista de pasos (1 a 12), la misma sintaxis que `normalizer: [...]` |",
  "| `versions.N.examples` | sí | Lista de `[entrada, salida]`; `null` en la salida = nulo. **Al menos uno** |", "")
sec("8.2 Cómo se ve en la config del data engineer", 3)
w("Antes de desplegar, lo que escribe la persona:", "", "```yaml",
  "- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: {template: dni_pe, version: 1}}", "```", "",
  "Lo que `deploy` sube a S3 (los pasos copiados; **no se escribe a mano**):", "", "```yaml",
  "- name: documento", "  action: hash", "  domain: persona_id", "  classification: pii", "  normalizer:", "    template: dni_pe", "    version: 1", "    steps:",
  "    - trim", "    - digits", "    - pad_left: {width: 8}", "    - null_if: {pattern: ^0+$}", "```", "",
  "Si alguien altera esos `steps` a mano, `cg3 anon validate` lo rechaza (\"los pasos guardados no coinciden…\").", "")

# ============================================================================================ 9
sec("9. Cómo crear una plantilla (administrador)")
w("Quién: el **administrador o arquitecto de datos**. Dónde: `schema/anon.schema.json`, clave `x-normalizer-templates`. Cuándo: cuando un tipo de dato (documento, teléfono…) lo usan **varios equipos** y deben normalizarlo igual.", "")
sec("9.1 Método en siete pasos", 3)
w("```mermaid", "flowchart TD",
  "    A[1. Reunir variantes reales<br/>muestras de cada fuente] --> B[2. Definir la forma canónica<br/>una sola escritura]",
  "    B --> C[3. Elegir los pasos<br/>orden: limpiar, unificar,<br/>forma, anular basura]",
  "    C --> D[4. Probar con valores sucios<br/>vista previa / Probar]",
  "    D --> E{¿Hay falsos<br/>positivos o negativos?}",
  "    E -- sí --> C",
  "    E -- no --> F[5. Escribir ejemplos<br/>y descripción con supuestos]",
  "    F --> G[6. Revisión con el equipo<br/>del país y de datos]",
  "    G --> H[7. Publicar versión 1<br/>y avisar a los equipos]",
  "```", "",
  "1. **Reunir variantes reales.** Pida a cada equipo 20-50 valores *sucios* reales (con espacios, separadores, ceros perdidos, basura). No diseñe con datos de ejemplo bonitos.",
  "2. **Definir la forma canónica.** Decida la escritura única: p. ej. \"DNI = 8 dígitos con ceros a la izquierda, sin separadores\". Anote qué hace con lo que no encaja (nulo o se deja).",
  "3. **Elegir los pasos** siguiendo el orden recomendado de la [sección 6.1](#61-orden-recomendado).",
  "4. **Probar con valores sucios** en la UI (\"Probar con valores de ejemplo\") o con el CLI, buscando **falsos positivos** (dos personas distintas con el mismo resultado) y **falsos negativos** (la misma persona con resultados distintos).",
  "5. **Escribir descripción y ejemplos.** La descripción dice **qué asume** (\"siempre sin dígito verificador\", \"solo el número, sin anexo\") y **qué no cubre**. Los ejemplos incluyen casos felices, valores sucios, nulos y basura.",
  "6. **Revisar** con alguien que conozca el formato (el equipo del país) y con un data engineer.",
  "7. **Publicar** como versión `\"1\"`, con `\"current\": 1`, y avisar a los equipos.", "")
sec("9.2 Ejemplo completo A: documento de identidad (creado desde cero)", 3)
w("**Caso didáctico** (no está en el catálogo): la cédula de identidad de Uruguay, 7 u 8 dígitos con dígito verificador, escrita como `1.234.567-8`. Las fuentes del ejemplo la entregan siempre **con** el verificador.", "",
  "**Paso 1-2: variantes y forma canónica.** Llegan `1.234.567-8`, `12345678`, ` 1 234 567 8 `, `01234567-8`, `0`, `S/D`. Forma canónica: solo dígitos, sin ceros a la izquierda; basura = nulo.", "",
  "**Paso 3: pasos.** Limpiar (`trim`, `digits`) → forma (`strip_leading_zeros`) → anular basura (`null_if`).", "")
ci = ["trim", "digits", "strip_leading_zeros", {"null_if": {"pattern": "^0+$"}}]
w("**Paso 4: prueba con valores sucios.**", "")
ej(ci, ["1.234.567-8", "12345678", " 1 234 567 8 ", "01234567-8", "0", "S/D", ""], dominio="persona_id")
w("**Paso 5-7: la entrada del catálogo.**", "", "```json",
  json.dumps({"ci_uy": {"pais": "UY", "tipo": "documento",
                        "descripcion": "Cédula de identidad de Uruguay con dígito verificador: solo dígitos, sin ceros a la izquierda. Asume siempre con verificador; ceros o texto sin dígitos quedan nulos.",
                        "current": 1,
                        "versions": {"1": {"steps": ci, "examples": [["1.234.567-8", "12345678"], [" 1 234 567 8 ", "12345678"], ["01234567-8", "12345678"], ["0", None], ["S/D", None]]}}}},
             ensure_ascii=False, indent=2), "```", "")
w("<!-- cg3-plantilla-ejemplo " + json.dumps({"alias": "ci_uy", "steps": ci, "examples": [["1.234.567-8", "12345678"], [" 1 234 567 8 ", "12345678"], ["01234567-8", "12345678"], ["0", None], ["S/D", None]]}, ensure_ascii=False) + " -->", "")
sec("9.3 Ejemplo completo B: teléfono (creado desde cero)", 3)
w("**Caso didáctico:** teléfono de Bolivia: móvil de 8 dígitos que empieza con 6 o 7 (`+591 7xxxxxxx`) y fijos de 7-8 dígitos. Se espera **solo el número, sin anexo**. Forma canónica: los 8 dígitos del móvil, sin prefijo.", "",
  "**Pasos:** `trim` → `digits` → quitar `591` (con `00` opcional) **solo si lo que sigue son 8 dígitos** → anular ceros.", "")
tb = ["trim", "digits", {"replace": {"pattern": "^(00)?591(?=[0-9]{8}$)", "with": ""}}, {"null_if": {"pattern": "^0+$"}}]
ej(tb, ["+591 7123 4567", "00591 71234567", "71234567", "7 123 4567", "0", "591"], dominio="telefono",
   note="El último valor, `591`, es demasiado corto para tener prefijo + número: se deja tal cual (`591`). Si **no** quiere que un valor así tenga token, agregue `{null_if: {pattern: \"^.{1,5}$\"}}` y documéntelo.")
w("<!-- cg3-plantilla-ejemplo " + json.dumps({"alias": "telefono_bo", "steps": tb, "examples": [["+591 7123 4567", "71234567"], ["00591 71234567", "71234567"], ["71234567", "71234567"], ["0", None]]}, ensure_ascii=False) + " -->", "")
sec("9.4 Ejemplo completo C: código alfanumérico donde los ceros importan", 3)
w("**Caso didáctico:** código de póliza `POL-00123` (los ceros **son** significativos). Solo se limpian separadores y mayúsculas. **No** se usa `strip_leading_zeros`.", "")
pol = ["trim", "alnum", "upper"]
ej(pol, ["pol-00123", "POL00123", " Pol 00123 ", "POL-123"], dominio="poliza", note="`POL00123` y `POL123` **siguen siendo distintos**, como debe ser.")
w("<!-- cg3-plantilla-ejemplo " + json.dumps({"alias": "poliza", "steps": pol, "examples": [["pol-00123", "POL00123"], ["POL-123", "POL123"]]}, ensure_ascii=False) + " -->", "")
sec("9.5 Reglas para escribir una buena plantilla", 3)
w("1. **Una plantilla = un formato.** No mezcle documentos distintos en una (p. ej. DNI y RUC): cada uno tiene su alias.",
  "2. **Declare los supuestos** en `descripcion` (\"sin dígito verificador\", \"sin anexo\", \"solo móviles\"). Es lo primero que lee quien elige.",
  "3. **No valide lo que no puede validar.** Estas plantillas **normalizan**; no comprueban dígitos verificadores ni longitudes (salvo lo que haga el relleno). Dígalo.",
  "4. **Anule la basura explícitamente** con `null_if` (al menos `^0+$`), para que `0`, `00000000` o `N/A` no compartan un token.",
  "5. **Cuidado con lo que recorta** (`take_first`/`take_last`): provoca colisiones (ver 7.4 y 7.5). Si la longitud es fija y el dato puede traer prefijos, quite el prefijo con `replace` y una búsqueda hacia delante, no con `take_last`.",
  "6. **Prefiera `replace` con búsqueda hacia delante** (`(?=…)`) para quitar prefijos solo cuando el resto tiene la longitud esperada.",
  "7. **Escriba al menos 5 ejemplos:** feliz, con separadores, con relleno perdido, nulo/basura y un caso límite. Incluya los **casos que no cubre** (con su resultado real) para dejarlos documentados.",
  "8. **Mantenga la plantilla corta.** Más de 6-7 pasos suele ser señal de que mezcla dos formatos.",
  "9. **Alias estables.** No renombre un alias publicado; cree uno nuevo y retire el viejo (ver 10.3).", "")
sec("9.6 Cómo probar la plantilla antes de publicarla", 3)
w("1. **Los ejemplos del catálogo se verifican solos.** Las pruebas del proyecto comprueban que cada ejemplo dé lo escrito y que la referencia de Python y Spark coincidan:", "",
  "```bash", "cd cli && python -m unittest tests.test_anon_templates", "cd anon && PYTHONPATH=. python -m unittest tests.test_exprs   # paridad con Spark: requiere pyspark y Java", "```", "",
  "2. **Pruebe valores sucios reales** en la UI: `cg3 ui anon` → Editor → Columnas → elija la plantilla → \"Probar con valores de ejemplo\".",
  "3. **Valide una config que la use:** `cg3 anon validate mi-config.yaml` (rechaza alias o versiones inexistentes y pasos alterados).",
  "4. **Compare con lo existente:** si reemplaza una secuencia que ya se usaba, pruebe los mismos valores con ambas y vea cuáles cambian (el panel de la UI muestra \"Desplegado\" vs \"Ahora\").", "")
sec("9.7 Errores frecuentes al editar el catálogo", 3)
w("`cg3 anon validate` y las pruebas detectan estos errores. Mensajes reales:", "")
bad_cat = [
    ("`current` apunta a una versión que no existe", "{'x': {'current': 2, 'versions': {'1': {'steps': ['digits'], 'examples': [['1', '1']]}}}}"),
]
w("| Error en el catálogo | Qué pasa | Cómo se corrige |", "|---|---|---|",
  "| JSON inválido (coma sobrante, comillas) | El CLI no puede leer el schema: todos los comandos de anonimización fallan con `No se encontró anon.schema.json` o un error de JSON | Valide el archivo con `python -m json.tool schema/anon.schema.json` |",
  "| `current` no existe en `versions` | La prueba falla con \"`current` N no existe en versions\" | Ajuste `current` o agregue la versión |",
  "| Un ejemplo no da lo escrito | La prueba falla con \"`'x'` dio `'y'`, el ejemplo dice `'z'`\" | Corrija el ejemplo **o** los pasos (según cuál sea el error) |",
  "| Pasos inválidos (`bogus`, `pad_left` sin `width`) | La prueba falla con el mismo mensaje de la [sección 13](#13-errores-de-validación-y-cómo-corregirlos) | Corrija el paso |",
  "| Versiones con saltos (`1` y `3`) | La prueba de versiones consecutivas falla | Numere sin saltos |",
  "| Alias con mayúsculas o espacios | El schema lo rechaza | Use `[a-z][a-z0-9_]{1,40}` |", "")

# ============================================================================================ 10
sec("10. Versionar, migrar y retirar plantillas")
sec("10.1 Cuándo crear una versión nueva", 3)
w("Cree la versión `N+1` cuando **cambie el resultado para algún valor**: un paso nuevo, otro orden, otro patrón, otro ancho. **Nunca edite una versión ya publicada**, aunque \"sea un arreglo pequeño\": hay configs desplegadas que la declaran y sus tokens ya existen.", "",
  "| Cambio | ¿Versión nueva? |", "|---|---|",
  "| Corregir un error de ortografía en `descripcion` | **No** (no afecta tokens) |",
  "| Agregar un ejemplo | **No** |",
  "| Agregar o quitar un paso, cambiar su orden o un argumento | **Sí** |",
  "| Corregir un patrón de `replace`/`null_if` | **Sí** |",
  "| Cambiar `pais`, `tipo` | **No**, pero evite hacerlo |", "")
sec("10.2 Ejemplo de migración v1 → v2", 3)
w("`dni_pe` v1 no tiene en cuenta el dígito verificador. Supongamos que una fuente nueva lo trae (`12345678-9`) y decide que la v2 lo recorta cuando hay exactamente 9 dígitos:", "")
v1 = ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]
v2 = ["trim", "digits", {"replace": {"pattern": "^([0-9]{8})[0-9]$", "with": "$1"}}, {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]
w("```json", json.dumps({"dni_pe": {"current": 2, "versions": {"1": {"steps": v1, "examples": ["…"]}, "2": {"steps": v2, "examples": ["…"]}}}}, ensure_ascii=False, indent=2), "```", "",
  "**Qué valores cambian de token entre v1 y v2** (la diferencia es lo que obliga a reprocesar):", "",
  f'<!-- cg3-migracion {json.dumps({"v1": v1, "v2": v2}, ensure_ascii=False)} -->',
  "| Valor original | Normalizado v1 | Normalizado v2 | ¿Cambia el token? |", "|---|---|---|---|")
for val in ["12345678", "1234567", "12345678-9", "123456789", "0", "N/A"]:
    a, b = norm(val, v1), norm(val, v2)
    w(f"| {q(val)} | {q(a) if a is not None else 'nulo'} | {q(b) if b is not None else 'nulo'} | {'**sí**' if tok(val, v1) != tok(val, v2) else 'no'} |")
w("", "Lectura: los DNI normales (`12345678`, `1234567`) **no cambian**; solo cambian los de 9 dígitos. Aun así, la **columna** cambia de versión y por regla se reprocesa **toda** para que no haya mezcla entre particiones antiguas y nuevas.", "")
sec("10.3 Qué hace cada rol al publicar una versión nueva", 3)
w("```mermaid", "flowchart TD",
  "    A[Admin: agrega la versión 2<br/>y sube current a 2] --> B[Las configs existentes siguen<br/>en v1: nada cambia]",
  "    B --> C[validate muestra un aviso:<br/>hay una versión más nueva]",
  "    C --> D{¿El equipo quiere la v2?}",
  "    D -- no --> E[Se queda en v1<br/>sin cambios]",
  "    D -- sí --> F[Data engineer cambia version: 2<br/>o usa Pasar a la versión vigente en la UI]",
  "    F --> G[La UI avisa: cambia los tokens.<br/>Confirmar que se reprocesará]",
  "    G --> H[deploy copia los pasos de v2]",
  "    H --> I[cg3 anon run nombre --env ambiente --force<br/>reprocesa TODAS las particiones]",
  "```", "",
  "El administrador **no** reprocesa nada ni toca las configs de los equipos: cada equipo decide cuándo migrar. Para dejar de ofrecer la v1 en nuevas configs, suba `current`; para impedir que se use, ver 10.5.", "")
sec("10.4 Recortar el catálogo por país", 3)
w("Cada equipo puede **borrar** de `x-normalizer-templates` las plantillas de los países que no usa. Es seguro si:", "",
  "- **Borra un alias entero** que ninguna config suya usa. La UI y el CLI dejan de ofrecerlo y las pruebas siguen pasando (no asumen ninguna plantilla concreta).",
  "- **No borra** una versión de un alias que **sigue en uso**: la config que la declara dejaría de validar (\"la plantilla X no tiene la versión N\").",
  "- Lo ya desplegado **no se rompe** aunque borre su plantilla: la config de S3 lleva los pasos copiados. Solo la **siguiente** validación o despliegue de esa config fallaría.", "",
  "Si quiere conservar el catálogo completo en un archivo aparte antes de recortar, copie `anon.schema.json`.", "")
sec("10.5 Retirar una plantilla", 3)
w("1. Anuncie el retiro y liste las configs que la usan (`grep -r \"template: dni_pe\"` en el repositorio de configs).",
  "2. Cree la plantilla que la reemplaza (alias nuevo, versión 1) y migre las configs ([10.3](#103-qué-hace-cada-rol-al-publicar-una-versión-nueva)).",
  "3. Cuando ninguna config la use, borre el alias. **No** reutilice el alias para otro formato: una config antigua restaurada desde el historial (`rollback`) declararía el alias con otro significado.", "")

# ============================================================================================ 11
sec("11. Cómo usa una plantilla el data engineer")
sec("11.1 En el YAML", 3)
w("```yaml", "columns:",
  "  - {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: {template: dni_pe, version: 1}}",
  "  - {name: celular,   action: hash, domain: telefono,   classification: pii, normalizer: {template: telefono_pe, version: 1}}",
  "```", "",
  "La `version` es **obligatoria** y es un entero. Un alias o una versión inexistentes se rechazan con la lista de los que sí existen.", "")
sec("11.2 En la UI (`cg3 ui anon`)", 3)
w("1. **Editor → Columnas**, columna con acción `hash`.",
  "2. En *Normalizador*, elija **\"Plantilla · País · tipo · alias\"** (por ejemplo, *Perú · documento · dni_pe*).",
  "3. Se muestran la **descripción** (con sus supuestos), la **versión fija**, los **pasos** y los **ejemplos**.",
  "4. **\"Probar con valores de ejemplo\"** acepta valores suyos (uno por línea) y muestra el resultado con la plantilla.",
  "5. Si hay una versión más nueva, aparece **\"Pasar a la versión vigente\"** (explícito; avisa que cambia los tokens).",
  "6. **\"Convertir en pasos propios (editable)\"** copia los pasos de esa versión a una lista que sí puede editar (y deja de ser una plantilla).", "")
sec("11.3 En la línea de comandos", 3)
w("```bash",
  "cg3 anon validate anonimizaciones/clientes_360.yaml --env dev      # rechaza alias/versión inexistentes",
  "cg3 anon plan     anonimizaciones/clientes_360.yaml --env dev      # muestra «normalizador=plantilla dni_pe v1»",
  "cg3 anon preview  anonimizaciones/clientes_360.yaml --env dev      # llave de DEMOSTRACIÓN; datos sintéticos, o --sample muestra.csv",
  "cg3 anon deploy   anonimizaciones/clientes_360.yaml --env dev --yes # copia los pasos de la versión a la config de S3",
  "cg3 anon run clientes_360 --env dev --force                        # reprocesa TODAS las particiones tras cambiar la normalización",
  "```", "")
sec("11.4 ¿Plantilla más un paso extra?", 3)
w("**No se puede combinar** una plantilla con pasos adicionales (`template` + `steps` propios). Las opciones:", "",
  "| Necesito… | Haga esto |", "|---|---|",
  "| Exactamente el formato de la plantilla | Use la plantilla |",
  "| La plantilla **más** una regla propia | En la UI: **Convertir en pasos propios**, agregue el paso y úselo en todas sus tablas. Pierde la garantía de \"todos normalizan igual\": proponga la mejora al administrador |",
  "| Algo distinto | Pasos propios desde cero, o pida una plantilla nueva al administrador |", "",
  "Los pasos propios convertidos desde una plantilla **dan los mismos tokens** que la plantilla mientras no los edite (mismo valor normalizado, mismo dominio y llave).", "")
ex_t = DNI["versions"]["1"]["steps"]
ej(ex_t, ["12345678", "1234567", "0"], note="Los pasos de `dni_pe` v1 copiados como lista propia dan los mismos tokens que `{template: dni_pe, version: 1}`.")
sec("11.5 Qué ocurre al cambiar de plantilla o de versión en una columna ya publicada", 3)
w("Es un cambio de normalización: **cambian los tokens** (ver [2.7](#27-cambiar-la-normalización-de-una-columna-ya-publicada-cambia-sus-tokens)). La UI marca la columna (\"Cambia los tokens de esta columna\"), ofrece \"Restaurar el normalizador desplegado\" y, en *Despliegue*, **exige confirmar** que entiende que debe reprocesar antes de habilitar *Desplegar*. "
  "Esa confirmación es de la interfaz: el CLI no la pide. Después de desplegar, reprocese con `cg3 anon run <nombre> --env <ambiente> --force` (o *Ejecuciones → Forzar*).", "")

# ============================================================================================ 12
sec("12. Catálogo de referencia con ejemplos")
w("Las plantillas de la versión 1 que trae el proyecto. **Revíselas con alguien del país antes de usarlas en producción**: definen los tokens de todos. "
  "No validan dígitos verificadores ni el plan de numeración. Cada equipo puede recortar el catálogo a sus países ([10.4](#104-recortar-el-catálogo-por-país)), así que **su `anon.schema.json` puede tener menos**.", "")
P = {"PE": "Perú", "CL": "Chile", "CO": "Colombia", "EC": "Ecuador", "AR": "Argentina", "MX": "México", "": "Genérico"}
for alias, t in sorted(CAT.items(), key=lambda kv: (kv[1]["pais"] or "zz", kv[1]["tipo"], kv[0])):
    steps = t["versions"]["1"]["steps"]
    exs = [i for i, _ in t["versions"]["1"]["examples"]]
    extra = {
        "dni_pe": ["12345678-9", "DNI 4567"], "ruc_pe": ["12345678"], "rut_cl": ["12345678-K", "1.234.567-8"], "cedula_ec": ["91234567"],
        "telefono_pe": ["051 123456"], "telefono_ar": ["15 1234 5678", "0054 9 11 12345678"], "telefono_co": ["2345678"], "telefono_cl": ["22345678"],
        "telefono_ec": ["099123456"], "telefono_mx": ["5212345678"], "cuit_ar": ["2012345678"],
    }.get(alias, [])
    vals = exs + [v for v in extra if v not in exs]
    sec(f"12.{sorted(CAT.items(), key=lambda kv: (kv[1]['pais'] or 'zz', kv[1]['tipo'], kv[0])).index((alias, t)) + 1} `{alias}` — {P[t['pais']]}, {t['tipo']}", 3)
    w(t["descripcion"], "", f"**Pasos:** `{y(steps)}`", "",
      f'<!-- cg3-plantilla {json.dumps({"alias": alias, "steps": steps, "dominio": "persona_id"}, ensure_ascii=False)} -->',
      "| Valor original | Normalizado | Token (demo) |", "|---|---|---|")
    for v in vals:
        n = norm(v, steps)
        w(f"| {q(v)} | {q(n) if n is not None else 'nulo'} | {short(tok(v, steps))} |")
    w("")

# ============================================================================================ 13
sec("13. Errores de validación y cómo corregirlos")
w("Mensajes **reales** de `cg3 anon validate` y del job para un normalizador mal escrito (`validate` antepone `columns.<columna>.` al mensaje):", "")
errs = [
    ([], "lista vacía"), (["bogus"], "paso inexistente"), (["pad_left"], "paso con argumentos escrito sin ellos"), ([{"pad_left": {"width": 0}}], "ancho fuera de rango"),
    ([{"pad_left": {"width": 8, "char": "00"}}], "relleno de más de un carácter"), ([{"pad_left": {}}], "falta `width`"), ([{"take_last": 0}], "n fuera de rango"),
    ([{"take_first": "3"}], "n no es entero"), ([{"replace": {"pattern": ""}}], "patrón vacío"), ([{"replace": {"pattern": "(?P<x>a)", "with": ""}}], "sintaxis de Python"),
    ([{"replace": {"pattern": "("}}], "regex inválida"), ([{"replace": {"with": "x"}}], "falta `pattern`"), ([{"null_if": {}}], "`null_if` vacío"),
    ([{"null_if": {"values": []}}], "values vacío sin pattern"), ([{"null_if": {"values": ["x" * 65]}}], "valor de más de 64 caracteres", "[{\"null_if\": {\"values\": [\"<texto de 65 caracteres>\"]}}]"),
    ([{"trim": 1}], "paso sin argumentos con argumento"), ([{"digits": {}, "trim": {}}], "objeto con dos claves"), (["trim"] * 13, "más de 12 pasos", "[\"trim\", … (13 veces)]"),
]
w("<!-- cg3-errores -->", "| Normalizador escrito | Mensaje | Qué corregir |", "|---|---|---|")
for item in errs:
    spec, que = item[0], item[1]
    try:
        ref.parse_steps(spec)
        msg = "(sin error)"
    except ValueError as e:
        msg = str(e)
    shown = item[2] if len(item) > 2 else json.dumps(spec, ensure_ascii=False)
    w(f"| `{shown}` | {msg} | {que} |")
w("")
from cg3 import anonconfig as ac  # noqa: E402
w("Errores de **plantilla** (de `cg3 anon validate`). Los de esquema los redacta el validador de JSON Schema (en inglés); el resto son del CLI. Un `…` al final recorta un mensaje largo:", "")
w("<!-- cg3-errores-plantilla -->", "| Escribió | Mensaje | Qué corregir |", "|---|---|---|")
base = yaml.safe_load((ROOT / "examples" / "clientes_360.anon.yaml").read_text(encoding="utf-8"))
TE = [({"template": "no_existe", "version": 1}, "Use uno de los alias que lista el mensaje"),
      ({"template": "dni_pe", "version": 9}, "Use una versión que exista"),
      ({"template": "dni_pe"}, "Agregue `version: 1`"),
      ({"template": "dni_pe", "version": "1"}, "Escriba `1`, no `\"1\"`"),
      ({"template": "dni_pe", "version": 1, "steps": ["trim"]}, "Quite `steps`: lo escribe `deploy`; si alguien los alteró, `validate` lo rechaza")]
for spec, que in TE:
    c = json.loads(json.dumps(base))
    c["columns"][0]["normalizer"] = spec
    errs_, _w = ac.validate(c)
    m = errs_[0].split(": ", 1)[1] if errs_ and errs_[0].startswith("columns.") else errs_[0]
    m = m[:150] + "…" if len(m) > 150 else m
    w(f"| `{json.dumps(spec, ensure_ascii=False)}` | `{m}` | {que} |")
w("| Plantilla con `version` anterior a la vigente | **Aviso** (no error): `… no es la vigente (vN). Pasar a la nueva cambia los tokens de la columna y obliga a reprocesar` | Si quiere la nueva, cambie `version` y reprocese |", "")

sec("14. Preguntas frecuentes")
FAQ = [
    ("¿Tengo que normalizar todas las columnas `hash`?", "Solo las que se **unen** con otras tablas o fuentes. Una columna `hash` que nunca se une también funciona sin normalizar, pero el validador avisa. Si dos formas de escribir lo mismo deben dar el mismo token, normalice."),
    ("¿Cuándo uso un normalizador simple, pasos o una plantilla?", "Un normalizador simple si una regla basta (`email`, `alnum_upper`). Pasos propios si necesita varias reglas y es algo **solo suyo**. **Una plantilla** si es un formato **compartido** (DNI, RUC, teléfono) en el que varios equipos deben dar el mismo token."),
    ("¿Puedo usar dos plantillas en la misma columna?", "No. Una columna tiene **un** normalizador."),
    ("¿Puedo usar una plantilla en una columna `keep`, `drop` o `redact`?", "No: `normalizer` solo existe en columnas `hash`."),
    ("¿Dos tablas de equipos distintos con la misma plantilla se pueden unir?", "Sí, si usan el **mismo `domain`**, la misma `key_version` y aislamiento `project`. La plantilla garantiza el mismo valor normalizado; el dominio y la llave garantizan el mismo token (sección 2.6)."),
    ("¿Y si uso la misma plantilla pero distinto dominio?", "Tokens distintos: no se pueden unir. El dominio es la \"familia\" de tokens; use el mismo dominio para el mismo tipo de identificador (`persona_id` para todos los DNI)."),
    ("Mi tabla usa la v1 y hay una v2. ¿Qué pasa?", "Nada: sigue en la v1. `validate` avisa que existe la v2. Pasar a la v2 es una decisión suya y obliga a reprocesar."),
    ("¿El administrador puede cambiar una plantilla y afectar mis datos ya anonimizados?", "No. Sus tokens ya están calculados y su config desplegada lleva los pasos copiados. Un cambio solo le llega si **usted** cambia la `version` y reprocesa."),
    ("¿Qué pasa si el administrador borra la plantilla que uso?", "Su ejecución en producción no se rompe (los pasos están copiados en S3). La **próxima** validación o despliegue de esa config fallará con \"plantilla desconocida\"."),
    ("¿Cómo sé qué hace exactamente una plantilla?", "En la UI: al elegirla se muestran descripción, pasos y ejemplos. En el catálogo (`anon.schema.json`) y en la [sección 12](#12-catálogo-de-referencia-con-ejemplos). El plan del CLI muestra su alias y versión."),
    ("¿Puedo ver el token real de un valor?", "La UI y `preview` usan una **llave de demostración aleatoria**: los tokens cambian en cada vista previa y no coinciden con los reales (a propósito: quien define las reglas no necesita poder calcular tokens reales). Solo el rol del job lee las llaves."),
    ("¿Por qué la vista previa da un resultado distinto al del job con ciertos datos?", "Casos conocidos: columnas no texto (un `double` se escribe distinto, sección 2.5), expresiones regulares complejas (Python vs Java) y minúsculas/mayúsculas de alfabetos no latinos. Para identificadores `string` y reglas simples coinciden (hay pruebas de paridad)."),
    ("¿Cómo trata los espacios del interior (`Ana  Ruiz`)?", "`trim` solo quita los de los **bordes**. Para unificar los internos use `{replace: {pattern: \"\\\\s+\", with: \" \"}}` (sección 4.13) o quítelos con `alnum`/`digits` si el dato lo permite."),
    ("¿Se distinguen mayúsculas y minúsculas?", "Sí, a menos que normalice (`lower`/`upper`/`alnum_upper`/`email`). `null_if` y `replace` **también** distinguen: use `lower`/`upper` antes o `(?i)` en el patrón."),
    ("¿Qué pasa con las tildes y la `ñ`?", "`strip_accents` las cambia por la letra base (`ñ→n`). `alnum`, `alnum_upper` y `digits` **eliminan** los caracteres no ASCII (una `ñ` desaparece, no se convierte en `n`): si el dato tiene tildes, `strip_accents` va antes."),
    ("¿Puedo normalizar fechas?", "No hay paso para fechas. Declare la columna como `date`/`timestamp` en el origen (o conviértala en la ingesta o la curación) y evite hashear fechas completas: tienen pocos valores posibles y se descubren por diccionario (7.16)."),
    ("¿Puedo poner un paso que no existe (mayúscula inicial, mover caracteres…)?", "No. Los jobs usan solo funciones **nativas** de Spark (sin UDF, pandas ni pyarrow). Combine los pasos existentes; si de verdad falta uno, propóngalo: implica código nuevo con pruebas de paridad."),
    ("¿Cuántos pasos puedo poner?", "Hasta 12 por normalizador y por plantilla. `null_if.values`: hasta 50 textos de 1 a 64 caracteres. Patrones: hasta 200 caracteres. `pad_left.width` y `take_*`: de 1 a 64."),
    ("¿Cuánto cuesta en rendimiento?", "Los pasos son funciones nativas de Spark y se ejecutan por fila dentro del mismo plan: el costo es despreciable frente a leer y escribir. Las regex complejas son las únicas que pueden pesar (7.17). No se ha medido una carga grande en AWS real."),
    ("¿Qué pasa con un valor nulo?", "Sigue nulo y no se hashea, en cualquier normalizador."),
    ("¿Qué pasa con un valor que queda vacío después de normalizar?", "Pasa a nulo (nunca se hashea un texto vacío): sección 2.1."),
    ("¿Cómo pruebo mi secuencia antes de desplegarla?", "UI: *Probar con valores de ejemplo*. CLI: `cg3 anon preview`. Pruebe **valores sucios reales**, no solo los bonitos (7.20)."),
    ("¿Puedo exportar la lista de plantillas?", "Es el contenido de `x-normalizer-templates` en `anon.schema.json`; la UI la lee por la ruta local `/api/anon/templates`."),
    ("¿Cómo propongo una plantilla nueva?", "Reúna 20-50 valores reales sucios, describa la forma canónica deseada y entréguelo al administrador o arquitecto de datos con el método de la [sección 9](#9-cómo-crear-una-plantilla-administrador)."),
    ("¿Y si mi país no está?", "Use pasos propios mientras tanto (recetas de la sección 5) y pida la plantilla. Mientras no exista una plantilla común, los tokens de equipos distintos solo coinciden si escriben exactamente la misma secuencia."),
    ("¿Puedo editar la plantilla desde la UI?", "No. La UI solo permite **elegir** (y copiar a pasos propios). Editar el catálogo es una tarea del administrador sobre `anon.schema.json`."),
    ("¿Por qué una plantilla mía \"convertida a pasos propios\" ya no aparece como plantilla?", "Porque deja de depender del catálogo: es una lista suya. Da los mismos tokens mientras no la edite, pero no recibe avisos de versiones nuevas."),
    ("¿Se guarda algún valor real en la documentación, los ejemplos o los registros?", "No. Los ejemplos de esta guía son inventados y los tokens se calcularon con una llave de demostración. En el job, los registros y el manifiesto **no contienen valores ni llaves**."),
    ("¿Los tokens sirven para recuperar el valor original?", "No: es un HMAC-SHA256 con llave. Sin la llave no se puede calcular ni verificar un token. Con **pocos valores posibles** (7.16) la frecuencia delata el contenido; con identificadores de muchos valores, el diccionario de ataque requiere la llave."),
]
for i, (qn, a) in enumerate(FAQ, 1):
    w(f"**{i}. {qn}**", "", a, "")

# ============================================================================================ 15
sec("15. Listas de verificación")
sec("15.1 Data engineer: antes de usar una normalización", 3)
w("- [ ] Probé con **valores sucios reales** (vacíos, espacios, ceros, basura, acentos, mayúsculas).",
  "- [ ] Usé **la misma plantilla y el mismo dominio** en todas las tablas que se unen por este dato.",
  "- [ ] No usé `digits`/`strip_leading_zeros`/`take_*` donde pueden **mezclar valores distintos** (7.2-7.5).",
  "- [ ] Los identificadores son `string` en el origen (no `double`).",
  "- [ ] `cg3 anon validate` no da errores y entiendo los avisos.",
  "- [ ] Si cambié una normalización **ya publicada**: planifiqué reprocesar con `--force` y avisé a quien usa esa columna.", "")
sec("15.2 Administrador: antes de publicar una plantilla o una versión", 3)
w("- [ ] Reuní valores sucios reales de **cada fuente** y definí la forma canónica.",
  "- [ ] Los pasos siguen el orden recomendado y **no recortan** valores sin necesidad.",
  "- [ ] Anula la basura (`null_if`) y el resultado nulo es el esperado.",
  "- [ ] La **descripción declara los supuestos** y lo que no cubre.",
  "- [ ] Hay al menos 5 ejemplos, incluidos nulos, basura y casos que **no** cubre.",
  "- [ ] Un especialista del formato (país) la revisó.",
  "- [ ] Es una versión **nueva** (no edité una publicada) y `current` apunta a ella.",
  "- [ ] Corrí `python -m unittest tests.test_anon_templates` y la paridad con Spark.",
  "- [ ] Avisé a los equipos: la versión nueva **no** se aplica sola y migrar obliga a reprocesar.", "")

Path(ROOT / "docs" / "17-normalizacion-y-plantillas.md").write_text("\n".join(OUT) + "\n", encoding="utf-8")
print("lineas:", len(OUT), "| parejas con orden importante:", imp, "de 66")
