"""Inferencia de formato y tipos desde una muestra local (para `cg3 init`)."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter

from cg3.sample import read_bytes
from cg3.types import check_value

_SEPS = ["|", ";", "\t", ",", "~"]
_DATE_FMTS = ["yyyy-MM-dd", "yyyyMMdd", "dd/MM/yyyy"]
_TS_FMTS = ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm:ss.SSS"]


def detect_encoding(raw: bytes) -> str:
    try:
        raw.decode("utf-8")
        return "UTF-8"
    except UnicodeDecodeError:
        return "ISO-8859-1"


def detect_separator(text: str) -> str:
    lines = [l for l in text.splitlines()[:50] if l.strip()]
    best, best_score = ",", -1
    for s in _SEPS:
        counts = [l.count(s) for l in lines]
        if not counts or counts[0] == 0:
            continue
        mode, freq = Counter(counts).most_common(1)[0]
        score = freq * (1 if mode > 0 else 0) + mode * 0.01
        if score > best_score:
            best, best_score = s, score
    return best


def _looks_numeric(v: str) -> bool:
    return bool(re.fullmatch(r"-?\d+([.,]\d+)?", v.strip()))


def detect_header(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return True
    first, rest = rows[0], rows[1:]
    first_numeric = sum(_looks_numeric(c) for c in first)
    rest_numeric = max(sum(_looks_numeric(c) for c in r) for r in rest)
    return first_numeric == 0 or first_numeric < rest_numeric


def _col_type(values: list[str], date_fmts: list[str] | None = None, ts_fmts: list[str] | None = None) -> tuple[str, dict]:
    vals = [v for v in values if v.strip() != ""]
    if not vals:
        return "string", {}
    if all(check_value("boolean", v) and v.lower() in ("true", "false") for v in vals):
        return "boolean", {}
    if all(check_value("int", v) for v in vals) and not any(v.lstrip("-").startswith("0") and len(v.lstrip("-")) > 1 for v in vals):
        return "int", {}
    if all(check_value("bigint", v) for v in vals) and not any(v.lstrip("-").startswith("0") and len(v.lstrip("-")) > 1 for v in vals):
        return "bigint", {}
    for f in (date_fmts or _DATE_FMTS):
        if all(check_value("date", v, date_fmt=f) for v in vals):
            return "date", {"date_format": f}
    for f in (ts_fmts or _TS_FMTS):
        if all(check_value("timestamp", v, ts_fmt=f) for v in vals):
            return "timestamp", {"timestamp_format": f}
    if any(re.fullmatch(r"-?0\d+", v.strip()) for v in vals):       # códigos como 007: un decimal perdería los ceros
        return "string", {}
    if all(check_value("double", v) and not v.lower().lstrip("-+") in ("nan", "inf", "infinity") for v in vals):
        return "double", {}
    return "string", {}


def infer_format(path: str, max_rows: int = 2000) -> dict:
    raw = read_bytes(path, limit=4_000_000)
    enc = detect_encoding(raw)
    text = raw.decode(enc, errors="replace")
    sep = detect_separator(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=sep))[: max_rows + 1]
    rows = [r for r in rows if r]
    header = detect_header(rows)
    names = rows[0] if header else [f"col_{i+1}" for i in range(len(rows[0]))]
    data = rows[1:] if header else rows
    fmt = {"separator": sep, "encoding": enc, "header": header, "compression": "auto",
           "null_values": ["", "NULL", "\\N"]}
    columns, extra = [], {}
    for i, name in enumerate(names):
        col = [r[i] for r in data if i < len(r)]
        t, ex = _col_type(col)
        extra.update(ex)
        clean = re.sub(r"\W+", "_", name.strip().lower()).strip("_") or f"col_{i+1}"
        c = {"name": clean, "type": t}
        if clean != name:
            c["source_name"] = name
        if not any(v.strip() == "" for v in col):
            c["nullable"] = False
        columns.append(c)
    fmt.update({k: v for k, v in extra.items() if k == "date_format" or k == "timestamp_format"})
    return {"format": fmt, "schema": columns, "rows_sampled": len(data)}


# ------------------------------------------------------------------ análisis para la UI (muestra en memoria)
BASIC_TYPES = ["string", "int", "bigint", "double", "boolean", "date", "timestamp"]
DATE_FORMATS = _DATE_FMTS
TIMESTAMP_FORMATS = _TS_FMTS
_DEC = re.compile(r"^-?(\d+)\.(\d+)$")


def decimal_hint(values: list[str]) -> str | None:
    """`decimal(p,s)` sugerido si todos los valores son decimales con punto; None si no aplica."""
    ints, scales = [], []
    for v in values:
        m = _DEC.match(v.strip())
        if not m:
            return None
        ints.append(len(m.group(1).lstrip("0")) or 1)
        scales.append(len(m.group(2)))
    if not ints:
        return None
    scale, digits = max(scales), max(ints) + max(scales)
    return f"decimal({18 if digits <= 18 else 38},{scale})" if digits <= 38 else None


MAX_COLUMNS = 2000


def analyze_bytes(raw: bytes, *, separator: str | None = None, encoding: str | None = None, header: bool | None = None,
                  date_format: str | None = None, timestamp_format: str | None = None, max_rows: int = 2000) -> dict:
    """Como `infer_format`, pero sobre bytes y con más detalle por columna: ejemplos, tipos compatibles y sugerencia
    de decimal. Los parámetros fuerzan lo que la detección automática no acertó."""
    warnings: list[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
        warnings.append("El archivo empieza con BOM UTF-8: Spark lo incluye en el nombre de la primera columna. "
                        "Guárdelo sin BOM si es posible.")
    enc = encoding or detect_encoding(raw)
    try:
        text = raw.decode(enc, errors="replace")
    except LookupError as e:
        raise ValueError(f"codificación desconocida: {enc}") from e
    sep = separator or detect_separator(text)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=sep)][: max_rows + 1]
    rows = [r for r in rows if r]
    if not rows:
        raise ValueError("la muestra no tiene filas")
    hdr = detect_header(rows) if header is None else header
    names = rows[0] if hdr else [f"col_{i + 1}" for i in range(len(rows[0]))]
    data = rows[1:] if hdr else rows
    width = len(names)
    bad_width = sum(1 for r in data if len(r) != width)
    if bad_width:
        warnings.append(f"{bad_width} de {len(data)} filas no tienen {width} columnas: revise el separador.")
    if width == 1 and sep != "\t":
        warnings.append("Se detectó una sola columna: puede que el separador no sea el correcto.")

    nulls = {"", "NULL", "\\N"}
    date_fmts = [date_format] if date_format else None
    ts_fmts = [timestamp_format] if timestamp_format else None
    if len(names) > MAX_COLUMNS:
        raise ValueError(f"la muestra tiene {len(names)} columnas (máximo {MAX_COLUMNS}): revise el separador")
    columns, extra, used, seen = [], {}, set(), {}
    for i, name in enumerate(names):
        col = [r[i] for r in data if i < len(r)]
        vals = [v for v in col if v.strip() != "" and v not in nulls]
        t, ex = _col_type(vals, date_fmts, ts_fmts)
        extra.update(ex)
        d_f, t_f = date_format or extra.get("date_format", "yyyy-MM-dd"), timestamp_format or extra.get("timestamp_format", "yyyy-MM-dd HH:mm:ss")
        clean = re.sub(r"\W+", "_", name.strip().lower()).strip("_") or f"col_{i + 1}"
        base = clean
        n = seen.get(base, 1)
        while clean in used:                                   # contador por nombre base: lineal aunque haya miles de repetidos
            n += 1
            clean = f"{base}_{n}"
        seen[base] = n
        used.add(clean)
        c = {"name": clean, "type": t, "nullable": any(v.strip() == "" or v in nulls for v in col),
             "nulls": sum(1 for v in col if v.strip() == "" or v in nulls),
             "examples": list(dict.fromkeys(v[:40] for v in vals))[:3],
             "compatible": [b for b in BASIC_TYPES if all(check_value(b, v, d_f, t_f) for v in vals)] or ["string"],
             "decimal": decimal_hint(vals)}
        if hdr and clean != name:
            c["source_name"] = name
        columns.append(c)
    fmt = {"separator": sep, "encoding": enc, "header": hdr, "compression": "auto", "null_values": ["", "NULL", "\\N"]}
    fmt.update({k: v for k, v in extra.items() if k in ("date_format", "timestamp_format")})
    if date_format:
        fmt["date_format"] = date_format
    if timestamp_format:
        fmt["timestamp_format"] = timestamp_format
    return {"format": fmt, "columns": columns, "rows_sampled": len(data), "preview": [r[:width] for r in data[:5]],
            "header_names": names if hdr else [], "warnings": warnings}
