"""Implementación de REFERENCIA (Python puro) de los normalizadores y del token.

El job usa las expresiones nativas de Spark de `exprs.py`; esta versión sirve de oráculo en las pruebas (paridad sobre un corpus)
y para `cg3 anon preview` sin Spark. Los textos se tratan como lo hace Spark: sin normalización Unicode (NFKC) y con
`lower`/`upper` de la plataforma (se garantiza el alfabeto latino). La excepción es `regex`: Java y Python difieren en sintaxis
y en la forma de la sustitución (`$1` en Java); aquí `$n` se traduce a `\\g<n>` y solo se garantizan patrones simples.
"""
from __future__ import annotations

import re

from cg3anon import keys as K

# Espacios en blanco Unicode (propiedad White_Space). Lista explícita para que Spark (regexp_replace, Java) y Python coincidan.
WS_CHARS = "\u0009\u000a\u000b\u000c\u000d\u0020\u0085\u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B)) + \
           "\u2028\u2029\u202f\u205f\u3000"
SIMPLE = ("none", "trim", "lower", "upper", "digits", "alnum_upper", "email")
TYPED = ("phone", "regex")
NORMALIZERS = SIMPLE + TYPED + ("steps", "template")

# ---- normalizador por PASOS: una lista que se aplica en orden (nulo y vacío siguen siendo nulo en cada paso) ----
PLAIN_STEPS = ("trim", "lower", "upper", "digits", "alnum", "strip_leading_zeros", "strip_accents")
ARG_STEPS = ("pad_left", "take_last", "take_first", "replace", "null_if")
MAX_STEPS = 12
ACCENTS_FROM = "ÁÀÂÄÃÅáàâäãåÉÈÊËéèêëÍÌÎÏíìîïÓÒÔÖÕóòôöõÚÙÛÜúùûüÝýÿÇçÑñ"
ACCENTS_TO = "AAAAAAaaaaaaEEEEeeeeIIIIiiiiOOOOOoooooUUUUuuuuYyyCcNn"
assert len(ACCENTS_FROM) == len(ACCENTS_TO)
_ACCENT_TABLE = str.maketrans(ACCENTS_FROM, ACCENTS_TO)


def spec_type(spec) -> str:
    if spec is None:
        return "none"
    if isinstance(spec, list):
        return "steps"
    if isinstance(spec, dict) and "template" in spec:
        return "template"                                   # {template, version, steps}: plantilla ya expandida por `deploy`
    t = spec if isinstance(spec, str) else (spec.get("type") if isinstance(spec, dict) else None)
    if t not in NORMALIZERS:
        raise ValueError(f"normalizador desconocido {spec!r}")
    return t


def _check_regex(pat, what: str) -> str:
    if not isinstance(pat, str) or not pat or len(pat) > 200:
        raise ValueError(f"{what}: pattern debe ser un texto de 1 a 200 caracteres")
    if "(?P" in pat:
        raise ValueError(f"{what}: '(?P<…>' es sintaxis de Python; Spark usa la de Java ('(?<nombre>…)')")
    try:
        re.compile(pat)
    except re.error as e:
        raise ValueError(f"{what}: expresión inválida ({e})") from None
    return pat


def template_steps(spec) -> list:
    """Pasos de una plantilla ya expandida `{template, version, steps}`. El job NO lee el catálogo: los pasos viajan en la config."""
    if not isinstance(spec, dict) or not isinstance(spec.get("template"), str) or isinstance(spec.get("version"), bool) \
            or not isinstance(spec.get("version"), int) or set(spec) - {"template", "version", "steps"}:
        raise ValueError("normalizer: plantilla inválida (template, version y steps)")
    if not isinstance(spec.get("steps"), list):
        raise ValueError(f"normalizer: la plantilla {spec['template']!r} v{spec['version']} no está expandida (la expande `cg3 anon deploy`)")
    return spec["steps"]


def parse_steps(spec) -> list[tuple[str, dict]]:
    """Valida una lista de pasos y la devuelve normalizada: [(nombre, argumentos)]. Única fuente de las reglas (CLI, job y referencia)."""
    if not isinstance(spec, list) or not spec:
        raise ValueError("normalizer: lista de pasos no vacía")
    if len(spec) > MAX_STEPS:
        raise ValueError(f"normalizer: hasta {MAX_STEPS} pasos")
    out: list[tuple[str, dict]] = []
    for i, st in enumerate(spec):
        w = f"normalizer[{i}]"
        if isinstance(st, str):
            if st not in PLAIN_STEPS:
                hint = " (este paso lleva argumentos: escríbalo como {%s: …})" % st if st in ARG_STEPS else ""
                raise ValueError(f"{w}: paso desconocido {st!r}{hint}; sin argumentos: {', '.join(PLAIN_STEPS)}")
            out.append((st, {}))
            continue
        if not isinstance(st, dict) or len(st) != 1:
            raise ValueError(f"{w}: cada paso es un texto o un objeto con una sola clave")
        (name, arg), = st.items()
        w = f"normalizer[{i}].{name}"
        if name == "pad_left":
            if not isinstance(arg, dict) or set(arg) - {"width", "char"}:
                raise ValueError(f"{w}: objeto con width (y char opcional)")
            width, ch = arg.get("width"), arg.get("char", "0")
            if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= 64:
                raise ValueError(f"{w}.width: entero entre 1 y 64")
            if not isinstance(ch, str) or not re.fullmatch(r"[0-9A-Za-z]", ch):
                raise ValueError(f"{w}.char: un solo carácter (letra o dígito)")
            out.append((name, {"width": width, "char": ch}))
        elif name in ("take_last", "take_first"):
            if isinstance(arg, bool) or not isinstance(arg, int) or not 1 <= arg <= 64:
                raise ValueError(f"{w}: entero entre 1 y 64")
            out.append((name, {"n": arg}))
        elif name == "replace":
            if not isinstance(arg, dict) or set(arg) - {"pattern", "with"} or "pattern" not in arg or not isinstance(arg.get("with", ""), str):
                raise ValueError(f"{w}: objeto con pattern y, opcional, with (texto)")
            out.append((name, {"pattern": _check_regex(arg["pattern"], w), "with": arg.get("with", "")}))
        elif name == "null_if":
            d = arg if isinstance(arg, dict) else {"values": arg}
            if set(d) - {"values", "pattern"} or not ({"values", "pattern"} & set(d)):
                raise ValueError(f"{w}: lista de valores, u objeto con values y/o pattern")
            vals = d.get("values", [])
            if not isinstance(vals, list) or len(vals) > 50 or not all(isinstance(x, str) and 1 <= len(x) <= 64 for x in vals):
                raise ValueError(f"{w}.values: hasta 50 textos de 1 a 64 caracteres")
            pat = _check_regex(d["pattern"], w) if "pattern" in d else None
            if not vals and pat is None:
                raise ValueError(f"{w}: indique values o pattern")
            out.append((name, {"values": tuple(vals), "pattern": pat}))
        else:
            raise ValueError(f"{w}: paso desconocido (con argumentos: {', '.join(ARG_STEPS)}; sin ellos: {', '.join(PLAIN_STEPS)})")
    return out


def describe(spec) -> str:
    """Texto corto para planes e informes: `digits → pad_left → null_if` o el tipo del normalizador."""
    if isinstance(spec, dict) and "template" in spec:
        return f"plantilla {spec['template']} v{spec.get('version')}"
    if isinstance(spec, list):
        return " → ".join(st if isinstance(st, str) else next(iter(st)) for st in spec if isinstance(st, (str, dict)) and (isinstance(st, str) or st))
    return spec_type(spec)


def has_regex(spec) -> bool:
    """¿Alguna parte usa expresiones regulares? (se evalúan con `re` de Python en la vista previa)"""
    if isinstance(spec, dict) and "template" in spec:
        return isinstance(spec.get("steps"), list) and has_regex(spec["steps"])
    if isinstance(spec, list):
        return any(isinstance(st, dict) and ("replace" in st or (isinstance(st.get("null_if"), dict) and st["null_if"].get("pattern"))) for st in spec)
    return isinstance(spec, dict) and spec.get("type") == "regex"


def _apply_step(v: str, name: str, a: dict) -> str | None:
    if name == "trim":
        return v.strip(WS_CHARS)
    if name == "lower":
        return v.lower()
    if name == "upper":
        return v.upper()
    if name == "digits":
        return re.sub(r"[^0-9]", "", v)
    if name == "alnum":
        return re.sub(r"[^0-9A-Za-z]", "", v)
    if name == "strip_leading_zeros":
        return re.sub(r"(?s)^0+(?=.)", "", v)                            # «000» queda «0»: nunca vacía un valor formado solo por ceros
    if name == "strip_accents":
        return v.translate(_ACCENT_TABLE)
    if name == "pad_left":
        return v.rjust(a["width"], a["char"])                            # solo rellena: nunca recorta un valor más largo
    if name == "take_last":
        return v[-a["n"]:] if len(v) > a["n"] else v
    if name == "take_first":
        return v[:a["n"]]
    if name == "replace":
        return re.sub(a["pattern"], java_replacement_to_python(a["with"]), v)
    if name == "null_if":
        if v in a["values"] or (a["pattern"] and re.search(a["pattern"], v)):
            return None
        return v
    raise ValueError(f"paso desconocido {name!r}")


def java_replacement_to_python(replace: str) -> str:
    return re.sub(r"\$(\d+)", r"\\g<\1>", replace)


def normalize(value, spec=None):
    """Aplica el normalizador. Nulo -> nulo; lo que queda vacío -> nulo (nunca se hashea un vacío)."""
    if value is None:
        return None
    v = str(value)
    t = spec_type(spec)
    if t == "template":
        spec, t = template_steps(spec), "steps"
    if t == "steps":
        for name, a in parse_steps(spec):
            if v == "":
                return None                                              # un vacío no se rellena ni se prefija: sigue siendo nulo
            r = _apply_step(v, name, a)
            if r is None:
                return None
            v = r
        return v if v != "" else None
    if t == "trim":
        v = v.strip(WS_CHARS)
    elif t == "lower":
        v = v.lower()
    elif t == "upper":
        v = v.upper()
    elif t == "digits":
        v = re.sub(r"[^0-9]", "", v)
    elif t == "alnum_upper":
        v = re.sub(r"[^0-9A-Za-z]", "", v).upper()
    elif t == "email":
        v = v.strip(WS_CHARS).lower()
    elif t == "phone":
        v = re.sub(r"^00", "", re.sub(r"[^0-9]", "", v))
        cc, nl = spec.get("default_country_code"), spec.get("national_length")
        if cc and nl and len(v) == nl:
            v = cc + v
    elif t == "regex":
        v = re.sub(spec["pattern"], java_replacement_to_python(spec.get("replace", "")), v)
    return v if v != "" else None


def token(subkey: bytes, value, spec=None):
    """hex(HMAC-SHA256(subkey, utf8(normalize(value)))) o None."""
    n = normalize(value, spec)
    return None if n is None else K.hmac_hex(subkey, n.encode("utf-8"))
