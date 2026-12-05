"""Valida una muestra local contra format + schema de la config."""
from __future__ import annotations

from cg3.sample import iter_rows
from cg3.types import DEFAULT_DATE, DEFAULT_TS, check_value


def validate_sample(cfg: dict, path: str, max_rows: int = 200_000, max_examples: int = 3) -> dict:
    fmt = cfg.get("format", {})
    sep = fmt.get("separator", ",")
    enc = fmt.get("encoding", "UTF-8")
    header = fmt.get("header", True)
    nulls = set(fmt.get("null_values", [""]))
    date_f = fmt.get("date_format", DEFAULT_DATE)
    ts_f = fmt.get("timestamp_format", DEFAULT_TS)
    cols = cfg["schema"]
    drift = cfg.get("schema_drift", "fail")

    errors: list[str] = []
    warns: list[str] = []
    stats = {c["name"]: {"nulls": 0, "bad": 0, "examples": []} for c in cols}
    rows_read = 0
    bad_width = 0

    it = iter_rows(path, enc, sep, fmt.get("quote", '"'), max_rows=max_rows + 1)

    positions = list(range(len(cols)))
    if header:
        head = next(it, None)
        if head is None:
            return {"rows": 0, "errors": ["archivo vacío"], "warnings": [], "columns": stats}
        expected = [c.get("source_name", c["name"]) for c in cols]
        missing = [n for n in expected if n not in head]
        extra = [n for n in head if n not in expected]
        if missing:
            errors.append(f"cabecera: faltan columnas {missing}")
        if extra:
            (errors if drift == "fail" else warns).append(f"cabecera: columnas no esperadas {extra} (schema_drift={drift})")
        if not missing:
            positions = [head.index(n) for n in expected]

    for row in it:
        rows_read += 1
        if not header and len(row) != len(cols):
            bad_width += 1
            continue
        for c, pos in zip(cols, positions):
            s = stats[c["name"]]
            v = row[pos] if pos < len(row) else None
            if v is None:
                bad_width += 1
                break
            if v in nulls:
                s["nulls"] += 1
                if c.get("nullable", True) is False:
                    s["bad"] += 1
                    if len(s["examples"]) < max_examples:
                        s["examples"].append(f"fila {rows_read}: nulo en columna no nullable")
                continue
            if not check_value(c["type"], v, date_f, ts_f):
                s["bad"] += 1
                if len(s["examples"]) < max_examples:
                    s["examples"].append(f"fila {rows_read}: '{v[:40]}' no es {c['type']}")

    if bad_width:
        errors.append(f"{bad_width} filas con número de columnas distinto al esperado")
    for name, s in stats.items():
        if s["bad"]:
            errors.append(f"columna {name}: {s['bad']} valores inválidos (ej. {'; '.join(s['examples'])})")
    if rows_read == 0:
        warns.append("la muestra no tiene filas de datos")
    return {"rows": rows_read, "errors": errors, "warnings": warns, "columns": stats}
