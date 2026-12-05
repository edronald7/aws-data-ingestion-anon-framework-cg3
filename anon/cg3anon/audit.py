"""Auditoría previa a publicar (Write-Audit-Publish). Un solo recorrido de agregados sobre el DataFrame transformado."""
from __future__ import annotations

from pyspark.sql import functions as F

from cg3anon.transform import Transformed

EMAIL = r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,24}"       # repeticiones acotadas: sin recorridos cuadráticos
SCAN_CHARS = 2000                                                          # solo se escanean los primeros 2000 caracteres
PHONE_INTL = r"^\s*\+[0-9][0-9\s().-]{7,18}[0-9]\s*$"
PHONE_GROUPED = r"^\s*\(?[0-9]{2,4}\)?[\s.-][0-9]{3,4}[\s.-][0-9]{3,4}\s*$"
PATTERNS = {"email": EMAIL, "telefono_internacional": PHONE_INTL, "telefono_agrupado": PHONE_GROUPED}
HEX64 = "^[0-9a-f]{64}$"


class AuditFailed(Exception):
    """La auditoría encontró una violación: no se publica nada. `violations` describe QUÉ pasó, nunca valores."""

    def __init__(self, violations: list[str]):
        super().__init__("; ".join(violations))
        self.violations = violations


def _count(cond):
    return F.sum(F.when(cond, 1).otherwise(0))


def aggregate(tr: Transformed) -> dict:
    """Devuelve contadores: filas, nulos por columna de salida, y por cada hash: iguales al original, formato inválido, desajuste de
    nulos y distintos aproximados; y por cada columna keep de texto: coincidencias de cada patrón de fuga."""
    exprs = [F.count(F.lit(1)).alias("rows")]
    for i, o in enumerate(tr.out_cols):
        exprs.append(_count(F.col(f"`{o}`").isNull()).alias(f"nulls_{i}"))
    for i, h in enumerate(tr.hash_cols):
        t, n, o = F.col(f"`{h.out}`"), F.col(h.norm), F.col(h.orig)        # la columna de salida ES el token
        exprs += [_count(t.isNotNull() & (t == o)).alias(f"heq_{i}"),
                  _count(t.isNotNull() & ~t.rlike(HEX64)).alias(f"hfmt_{i}"),
                  _count((t.isNull() & n.isNotNull()) | (t.isNotNull() & n.isNull())).alias(f"hnull_{i}"),
                  F.approx_count_distinct(t).alias(f"hdist_{i}")]
    for j, c in enumerate(tr.scan_cols):
        for k, (_, rx) in enumerate(PATTERNS.items()):
            exprs.append(_count(F.substring(F.col(f"`{c}`"), 1, SCAN_CHARS).rlike(rx)).alias(f"leak_{j}_{k}"))
    r = tr.df.agg(*exprs).collect()[0].asDict()
    return {k: (0 if v is None else v) for k, v in r.items()}


def evaluate(tr: Transformed, stats: dict, leak_mode: str) -> tuple[list[str], list[dict]]:
    """(violaciones que bloquean la publicación, hallazgos del escaneo de fugas). Los hallazgos bloquean solo con leak_scan=fail."""
    violations: list[str] = []
    if stats["rows"] == 0:
        violations.append("la partición de origen no tiene filas")
    for i, h in enumerate(tr.hash_cols):
        if stats[f"heq_{i}"]:
            violations.append(f"columna '{h.out}': {stats[f'heq_{i}']} token(s) iguales al valor original")
        if stats[f"hfmt_{i}"]:
            violations.append(f"columna '{h.out}': {stats[f'hfmt_{i}']} token(s) con formato inválido")
        if stats[f"hnull_{i}"]:
            violations.append(f"columna '{h.out}': los nulos no se conservaron en {stats[f'hnull_{i}']} fila(s)")
    findings = []
    if leak_mode != "off":
        for j, c in enumerate(tr.scan_cols):
            for k, name in enumerate(PATTERNS):
                n = stats.get(f"leak_{j}_{k}", 0)
                if n:
                    findings.append({"columna": c, "patron": name, "filas": int(n)})
    if findings and leak_mode == "fail":
        violations += [f"posible dato personal en columna keep '{f['columna']}' (patrón {f['patron']}, {f['filas']} fila(s))"
                       for f in findings]
    return violations, findings
