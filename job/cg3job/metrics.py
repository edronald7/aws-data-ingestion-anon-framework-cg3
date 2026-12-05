"""Métricas por columna en una sola agregación sobre las filas válidas."""
from __future__ import annotations

import re
from datetime import datetime

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

_DEC = re.compile(r"^decimal\(\d+,\d+\)$")
NUMERIC = ("int", "bigint", "double")


def _is_numeric(t: str) -> bool:
    return t in NUMERIC or bool(_DEC.match(t))


def _num(v):
    return None if v is None else float(v)


def compute(valid: DataFrame, cfg: dict, from_text: bool, unique_cols: list[str]) -> dict:
    """Devuelve {"total": n, "cols": {col: {...}}, "unique": {col: (nn, distintos)}}."""
    q = cfg.get("quality", {})
    profile = q.get("profile", "full")
    schema = cfg["schema"]
    wanted = set(q.get("profile_columns") or [c["name"] for c in schema])
    cols = [c for c in schema if c["name"] in wanted] if profile != "off" else []
    exprs = [F.count(F.lit(1)).alias("_n")]
    for c in cols:
        n, t, col = c["name"], c["type"], F.col(c["name"])
        exprs.append(F.count(col).alias(f"{n}|nn"))
        if from_text and t == "string":
            exprs.append(F.sum(F.when(F.trim(F.col(f"{n}__raw")) == "", 1).otherwise(0)).alias(f"{n}|empty"))
        if profile == "full":
            exprs.append(F.approx_count_distinct(col).alias(f"{n}|ad"))
        if _is_numeric(t):
            exprs += [F.min(col).alias(f"{n}|min"), F.max(col).alias(f"{n}|max")]
            if profile == "full":
                exprs += [F.avg(col).alias(f"{n}|mean"), F.stddev(col).alias(f"{n}|std"),
                          F.percentile_approx(col, 0.5).alias(f"{n}|p50"),
                          F.percentile_approx(col, 0.95).alias(f"{n}|p95"),
                          F.sum(F.when(col == 0, 1).otherwise(0)).alias(f"{n}|zero"),
                          F.sum(F.when(col < 0, 1).otherwise(0)).alias(f"{n}|neg")]
        elif t in ("date", "timestamp"):
            now = F.current_date() if t == "date" else F.current_timestamp()
            exprs += [F.min(col).alias(f"{n}|min"), F.max(col).alias(f"{n}|max")]
            if profile == "full":
                exprs.append(F.sum(F.when(col > now, 1).otherwise(0)).alias(f"{n}|future"))
        elif t == "string":
            ln = F.length(col)
            exprs += [F.min(ln).alias(f"{n}|minlen"), F.max(ln).alias(f"{n}|maxlen")]
            if profile == "full":
                exprs.append(F.avg(ln).alias(f"{n}|avglen"))
        elif t == "boolean":
            exprs += [F.sum(F.when(col, 1).otherwise(0)).alias(f"{n}|true"),
                      F.sum(F.when(~col, 1).otherwise(0)).alias(f"{n}|false")]
    for n in unique_cols:                                   # unicidad: siempre exacta (el aproximado da falsos positivos)
        exprs += [F.count(F.col(n)).alias(f"{n}|unn"), F.countDistinct(F.col(n)).alias(f"{n}|udist")]

    row = valid.agg(*exprs).collect()[0].asDict()
    total = int(row["_n"])
    out_cols: dict[str, dict] = {}
    for c in cols:
        n = c["name"]
        nn = int(row[f"{n}|nn"] or 0)
        g = lambda k: row.get(f"{n}|{k}")  # noqa: E731
        out_cols[n] = {
            "tipo": c["type"], "total_rows": total, "null_count": total - nn,
            "null_pct": round((total - nn) / total * 100, 4) if total else 0.0,
            "empty_count": int(g("empty") or 0) if g("empty") is not None else (0 if from_text and c["type"] == "string" else None),
            "approx_distinct": g("ad"), "min": g("min"), "max": g("max"),
            "mean": _num(g("mean")), "stddev": _num(g("std")), "p50": _num(g("p50")), "p95": _num(g("p95")),
            "zero_count": g("zero"), "negative_count": g("neg"), "future_count": g("future"),
            "min_len": g("minlen"), "max_len": g("maxlen"), "avg_len": _num(g("avglen")),
            "true_count": g("true"), "false_count": g("false"),
        }
    uniq = {n: (int(row[f"{n}|unn"] or 0), int(row[f"{n}|udist"] or 0)) for n in unique_cols}
    return {"total": total, "cols": out_cols, "unique": uniq}


def metric_rows(m: dict, *, run_id: str, particion: str, tabla: str, created_at: datetime) -> list[dict]:
    rows = []
    for col, v in m["cols"].items():
        rows.append({"run_id": run_id, "particion": particion, "columna": col, "tipo": v["tipo"],
                     "total_rows": v["total_rows"], "null_count": v["null_count"], "null_pct": v["null_pct"],
                     "empty_count": v["empty_count"], "approx_distinct": v["approx_distinct"],
                     "min_val": None if v["min"] is None else str(v["min"]),
                     "max_val": None if v["max"] is None else str(v["max"]),
                     "mean": v["mean"], "stddev": v["stddev"], "p50": v["p50"], "p95": v["p95"],
                     "min_len": v["min_len"], "max_len": v["max_len"], "avg_len": v["avg_len"],
                     "zero_count": v["zero_count"], "negative_count": v["negative_count"],
                     "future_count": v["future_count"], "true_count": v["true_count"], "false_count": v["false_count"],
                     "created_at": created_at, "tabla": tabla, "fecha": created_at.date()})
    return rows
