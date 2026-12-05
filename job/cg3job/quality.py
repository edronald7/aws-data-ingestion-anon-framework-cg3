"""Reglas de calidad (puras, sin Spark). Porcentajes en escala 0-100."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

OK, VIOLATION, SKIPPED = "OK", "VIOLATION", "SKIPPED"


@dataclass
class Ctx:
    rows_in: int
    rows_out: int
    rows_rejected: int
    cols: dict[str, dict]            # métricas por columna (valores tipados): nn, min, max, null_pct, ...
    unique: dict[str, tuple[int, int]]  # columna -> (no nulos, distintos exactos)
    history_avg: float | None        # media de rows_out en las últimas N ingestas
    history_n: int
    drift: dict                      # {"missing": [...], "extra": [...]}
    now: datetime


def _res(rule: dict, status: str, value: Any = None, threshold: Any = None, detail: str = "") -> dict:
    return {"rule": rule["type"], "column": rule.get("column"), "status": status,
            "value": None if value is None else float(value) if isinstance(value, (int, float)) else str(value),
            "threshold": None if threshold is None else str(threshold), "detail": detail}


def _to_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return None


def evaluate(rules: list[dict], ctx: Ctx) -> list[dict]:
    out = []
    for r in rules:
        t = r["type"]
        c = r.get("column")
        if t == "row_count":
            v = ctx.rows_out
            bad = ("min" in r and v < r["min"]) or ("max" in r and v > r["max"])
            out.append(_res(r, VIOLATION if bad else OK, v, f"min={r.get('min')} max={r.get('max')}"))
        elif t == "row_count_delta":
            if ctx.history_avg is None or ctx.history_n < 3 or ctx.history_avg == 0:
                out.append(_res(r, SKIPPED, None, r["max_pct"], f"historial insuficiente ({ctx.history_n} ingestas)"))
                continue
            pct = abs(ctx.rows_out - ctx.history_avg) / ctx.history_avg * 100
            out.append(_res(r, VIOLATION if pct > r["max_pct"] else OK, pct, r["max_pct"],
                            f"filas={ctx.rows_out} media_hist={ctx.history_avg:.1f}"))
        elif t == "rejected_pct":
            pct = (ctx.rows_rejected / ctx.rows_in * 100) if ctx.rows_in else 0.0
            out.append(_res(r, VIOLATION if pct > r["max"] else OK, pct, r["max"]))
        elif t == "null_pct":
            m = ctx.cols.get(c)
            if m is None:
                out.append(_res(r, SKIPPED, None, r["max"], "columna no perfilada"))
            else:
                out.append(_res(r, VIOLATION if m["null_pct"] > r["max"] else OK, m["null_pct"], r["max"]))
        elif t == "range":
            m = ctx.cols.get(c)
            if m is None or m.get("min") is None:
                out.append(_res(r, SKIPPED, None, f"[{r.get('min')}, {r.get('max')}]", "sin datos"))
                continue
            lo, hi = m["min"], m["max"]
            bad = ("min" in r and lo < r["min"]) or ("max" in r and hi > r["max"])
            out.append(_res(r, VIOLATION if bad else OK, f"[{lo}, {hi}]", f"[{r.get('min')}, {r.get('max')}]"))
        elif t == "unique":
            nn, dist = ctx.unique.get(c, (None, None))
            if nn is None:
                out.append(_res(r, SKIPPED, None, 0, "no calculada"))
            else:
                out.append(_res(r, VIOLATION if dist < nn else OK, nn - dist, 0, "duplicados"))
        elif t == "freshness":
            m = ctx.cols.get(c)
            mx = _to_date(m.get("max")) if m else None
            if mx is None:
                out.append(_res(r, SKIPPED, None, r["max_age_days"], "sin datos"))
                continue
            age = (ctx.now.date() - mx).days
            out.append(_res(r, VIOLATION if age > r["max_age_days"] else OK, age, r["max_age_days"], f"max={mx}"))
        elif t == "schema_match":
            diff = list(ctx.drift.get("missing", [])) + list(ctx.drift.get("extra", []))
            out.append(_res(r, VIOLATION if diff else OK, len(diff), 0, ",".join(diff)))
    return out


def violations(results: list[dict]) -> list[dict]:
    return [r for r in results if r["status"] == VIOLATION]
