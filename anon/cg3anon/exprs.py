"""Expresiones NATIVAS de Spark para normalizar y calcular el token (sin UDF, sin pandas, sin pyarrow).

HMAC-SHA256 (RFC 2104) con funciones nativas: HMAC(K, m) = sha2(opad ‖ unhex(sha2(ipad ‖ m, 256)), 256).

La subllave NUNCA debe viajar como literal: un literal aparece en el texto del plan (UI de Spark, registros de eventos). Por eso
`tokenize` la entrega como columnas de un DataFrame de una fila unido por `broadcast`.
"""
from __future__ import annotations

from pyspark.sql import Column, DataFrame, SparkSession, functions as F

from cg3anon import keys as K
from cg3anon import ref

_WS_CLASS = "".join(f"\\u{ord(c):04X}" for c in ref.WS_CHARS)       # \u0009\u000A... (lo interpreta el motor de regex de Java)
_TRIM = f"^[{_WS_CLASS}]+|[{_WS_CLASS}]+$"


def _null_if_empty(c: Column) -> Column:
    return F.when(c.isNull() | (F.length(c) == 0), F.lit(None).cast("string")).otherwise(c)


def _step(c: Column, name: str, a: dict) -> Column:
    """Un paso del normalizador por pasos (mismas reglas que `ref._apply_step`; todo con funciones nativas, sin UDF)."""
    if name == "trim":
        return F.regexp_replace(c, _TRIM, "")
    if name == "lower":
        return F.lower(c)
    if name == "upper":
        return F.upper(c)
    if name == "digits":
        return F.regexp_replace(c, "[^0-9]", "")
    if name == "alnum":
        return F.regexp_replace(c, "[^0-9A-Za-z]", "")
    if name == "strip_leading_zeros":
        return F.regexp_replace(c, "(?s)^0+(?=.)", "")
    if name == "strip_accents":
        return F.translate(c, ref.ACCENTS_FROM, ref.ACCENTS_TO)
    if name == "pad_left":
        return F.when(F.length(c) < a["width"], F.lpad(c, a["width"], a["char"])).otherwise(c)
    if name == "take_last":
        return F.when(F.length(c) > a["n"], F.substring(c, -a["n"], a["n"])).otherwise(c)
    if name == "take_first":
        return F.substring(c, 1, a["n"])
    if name == "replace":
        return F.regexp_replace(c, a["pattern"], a["with"])
    if name == "null_if":
        conds = []
        if a["values"]:
            conds.append(c.isin(*a["values"]))
        if a["pattern"]:
            conds.append(c.rlike(a["pattern"]))
        hit = conds[0] if len(conds) == 1 else (conds[0] | conds[1])
        return F.when(hit, F.lit(None).cast("string")).otherwise(c)
    raise ValueError(f"paso desconocido {name!r}")


def normalize_col(col: Column, spec=None) -> Column:
    """Normalizador nativo. Nulo -> nulo y vacío -> nulo (igual que `ref.normalize`)."""
    t = ref.spec_type(spec)
    c = col.cast("string")
    if t == "template":
        spec, t = ref.template_steps(spec), "steps"
    if t == "steps":
        c = _null_if_empty(c)
        for name, a in ref.parse_steps(spec):
            c = _null_if_empty(_step(c, name, a))                       # un vacío en cualquier paso vuelve a ser nulo: no se rellena ni se prefija
        return c
    if t == "none":
        n = c
    elif t == "trim":
        n = F.regexp_replace(c, _TRIM, "")
    elif t == "lower":
        n = F.lower(c)
    elif t == "upper":
        n = F.upper(c)
    elif t == "digits":
        n = F.regexp_replace(c, "[^0-9]", "")
    elif t == "alnum_upper":
        n = F.upper(F.regexp_replace(c, "[^0-9A-Za-z]", ""))
    elif t == "email":
        n = F.lower(F.regexp_replace(c, _TRIM, ""))
    elif t == "phone":
        n = F.regexp_replace(F.regexp_replace(c, "[^0-9]", ""), "^00", "")
        cc, nl = spec.get("default_country_code"), spec.get("national_length")
        if cc and nl:
            n = F.when(F.length(n) == nl, F.concat(F.lit(cc), n)).otherwise(n)
    else:                                                              # regex (sintaxis de Java; `$1` en el reemplazo)
        n = F.regexp_replace(c, spec["pattern"], spec.get("replace", ""))
    return F.when(n.isNull() | (F.length(n) == 0), F.lit(None).cast("string")).otherwise(n)


def token_col(normalized: Column, ipad: Column, opad: Column) -> Column:
    """hex(HMAC-SHA256(subllave, utf8(normalized))); nulo si `normalized` es nulo. `ipad` y `opad` son columnas binarias."""
    inner = F.unhex(F.sha2(F.concat(ipad, normalized.cast("binary")), 256))
    return F.when(normalized.isNull(), F.lit(None).cast("string")).otherwise(F.sha2(F.concat(opad, inner), 256))


def key_frame(spark: SparkSession, subkeys: list[bytes]) -> tuple[DataFrame, list[tuple[str, str]]]:
    """DataFrame de UNA fila con (ipad, opad) por subllave. Devuelve también los nombres de columna de cada par."""
    row: list[bytearray] = []
    pairs: list[tuple[str, str]] = []
    for i, k in enumerate(subkeys):
        ip, op = K.hmac_pads(k)
        row += [bytearray(ip), bytearray(op)]
        pairs.append((f"_cg3_ki{i}", f"_cg3_ko{i}"))
    schema = ", ".join(f"{n} binary" for p in pairs for n in p)
    return spark.createDataFrame([tuple(row)], schema), pairs


def tokenize(df: DataFrame, jobs: list[tuple[str, str, object, int]], subkeys: list[bytes]) -> DataFrame:
    """Agrega, por cada (salida, entrada, normalizador, índice_de_subllave), la columna `salida` con el token de `entrada`.
    La subllave viaja como datos (broadcast de una fila), no como literal de la consulta."""
    kf, pairs = key_frame(df.sparkSession, subkeys)
    out = df.crossJoin(F.broadcast(kf))
    for out_name, in_name, spec, idx in jobs:
        ki, ko = pairs[idx]
        out = out.withColumn(out_name, token_col(normalize_col(F.col(in_name), spec), F.col(ki), F.col(ko)))
    return out.drop(*[n for p in pairs for n in p])
