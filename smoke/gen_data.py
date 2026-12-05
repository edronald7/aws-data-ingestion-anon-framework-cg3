#!/usr/bin/env python3
"""Genera datos y configs sintéticos para la prueba de humo (docs/08-plan-prueba-humo.md).

Crea en --out:  configs/<tabla>.yaml, data/<tabla>/<AAAAMMDD>/part-000N.csv.gz (+ _SUCCESS) y expected.json
con el resultado esperado de cada partición. Determinista (--seed). No toca AWS.
"""
from __future__ import annotations

import argparse
import gzip
import json
import random
from pathlib import Path

import yaml

HEADER = ["id", "cod", "monto", "fecha", "canal"]
CENTROS = ["cc-smoke-a", "cc-smoke-b", "cc-smoke-c"]


def base_cfg(tabla: str, centro: str) -> dict:
    return {
        "version": 1, "tabla": tabla, "descripcion": "Prueba de humo",
        "tags": {"centro_costo": centro, "owner": "equipo-smoke", "unidad": "smoke", "tipo": "prueba",
                 "proyecto_global": "cg3", "proyecto": "smoke"},
        "source": {"prefix": f"{tabla}/", "layout": "{periodo:YYYYMMDD}/", "formats": ["csv"],
                   "include_glob": "*.csv.gz", "ready_marker": "_SUCCESS", "quiet_minutes": 15},
        "format": {"separator": "|", "encoding": "UTF-8", "header": True, "compression": "auto",
                   "null_values": ["", "NULL"], "date_format": "yyyy-MM-dd"},
        "schema": [{"name": "id", "type": "bigint", "nullable": False}, {"name": "cod", "type": "string"},
                   {"name": "monto", "type": "decimal(18,2)"}, {"name": "fecha", "type": "date"},
                   {"name": "canal", "type": "string"}],
        "schema_drift": "fail",
        "partitions": [{"name": "periodo", "type": "date", "from": "path"}],
        "target": {"prefix": f"{tabla}/", "format": "parquet", "compression": "snappy", "mode": "overwrite_partition",
                   "add_ingest_date": True,
                   "catalog": {"table": tabla}},
        "quality": {"profile": "full", "on_violation": "warn",
                    "rules": [{"type": "row_count", "min": 1}, {"type": "rejected_pct", "max": 5},
                              {"type": "unique", "column": "id"}, {"type": "null_pct", "column": "cod", "max": 20}]},
        "alerts": {"on_failure": True, "on_rule_violation": True},
        # cron diario a las 00:00 UTC: siempre hay un disparo reciente -> la tabla está elegible desde el primer ciclo
        "schedule": {"cron": "cron(0 0 * * ? *)", "timezone": "UTC", "enabled": True},
        "compute": {"min_workers": 2, "max_workers": 10, "timeout_min": 60},
    }


def rows(rng: random.Random, n: int, day: str, start_id: int = 1, dup_every: int = 0, bad: int = 0):
    out = []
    for i in range(n):
        rid = start_id + i
        if dup_every and i and i % dup_every == 0:
            rid = start_id + i - 1                                   # id repetido (viola unique)
        out.append([str(rid), f"C{rng.randint(1, 999):03d}" if rng.random() > 0.05 else "NULL",
                    f"{rng.uniform(1, 5000):.2f}", f"{day[:4]}-{day[4:6]}-{day[6:]}", rng.choice(["web", "tienda", "app"])])
    for k in range(bad):                                              # filas inválidas: monto no numérico
        out[k][2] = "no_es_numero"
    return out


def write_partition(root: Path, tabla: str, day: str, header: list[str], data: list[list[str]], files: int, marker: bool):
    d = root / "data" / tabla / day
    d.mkdir(parents=True, exist_ok=True)
    chunk = max(1, -(-len(data) // files))
    for f in range(files):
        part = data[f * chunk:(f + 1) * chunk]
        if not part and f:
            continue
        text = "\n".join("|".join(r) for r in [header] + part) + "\n"
        (d / f"part-{f + 1:04d}.csv.gz").write_bytes(gzip.compress(text.encode(), mtime=0))
    if marker:
        (d / "_SUCCESS").write_bytes(b"")


def generate(out: Path, tables: int = 30, days: int = 1, n_rows: int = 2000, files: int = 3, seed: int = 7,
             base_day: str = "20250601") -> dict:
    rng = random.Random(seed)
    (out / "configs").mkdir(parents=True, exist_ok=True)
    expected: list[dict] = []
    not_expected: list[dict] = []
    day_list = [f"{base_day[:6]}{int(base_day[6:]) + d:02d}" for d in range(days)]

    def save(cfg: dict) -> None:
        (out / "configs" / f"{cfg['tabla']}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))

    # --- caso normal: N tablas repartidas en 3 centros de costo (3 jobs Glue)
    for t in range(tables):
        tabla = f"smoke_t{t + 1:03d}"
        save(base_cfg(tabla, CENTROS[t % 3]))
        for day in day_list:
            data = rows(rng, n_rows, day)
            write_partition(out, tabla, day, HEADER, data, files, True)
            expected.append({"tabla": tabla, "particion": day, "estado": "SUCCEEDED", "rows_in": n_rows,
                             "rows_out": n_rows, "rows_rejected": 0, "escenario": "normal"})

    day = day_list[0]
    # --- escenarios especiales (un centro de costo propio para no mezclar con los lotes normales)
    # 1) filas inválidas bajo el umbral -> SUCCEEDED con rechazos
    cfg = base_cfg("smoke_rejects", "cc-smoke-d")
    cfg["quality"]["rules"] = [{"type": "rejected_pct", "max": 50}]
    save(cfg)
    write_partition(out, "smoke_rejects", day, HEADER, rows(rng, 1000, day, bad=100), files, True)
    expected.append({"tabla": "smoke_rejects", "particion": day, "estado": "SUCCEEDED", "rows_in": 1000,
                     "rows_out": 900, "rows_rejected": 100, "escenario": "rechazos"})
    # 2) ids duplicados con on_violation=warn -> SUCCEEDED + alerta WARN quality_rule
    cfg = base_cfg("smoke_quality_warn", "cc-smoke-d")
    save(cfg)
    write_partition(out, "smoke_quality_warn", day, HEADER, rows(rng, 1000, day, dup_every=10), files, True)
    expected.append({"tabla": "smoke_quality_warn", "particion": day, "estado": "SUCCEEDED", "rows_in": 1000,
                     "rows_out": 1000, "rows_rejected": 0, "escenario": "calidad_warn", "quality_status": "VIOLATION"})
    # 3) regla bloqueante -> FAILED, no se publica en landing
    cfg = base_cfg("smoke_quality_fail", "cc-smoke-d")
    cfg["quality"] = {"profile": "full", "on_violation": "fail", "rules": [{"type": "row_count", "min": 1000000}]}
    save(cfg)
    write_partition(out, "smoke_quality_fail", day, HEADER, rows(rng, 500, day), files, True)
    expected.append({"tabla": "smoke_quality_fail", "particion": day, "estado": "FAILED", "escenario": "calidad_fail"})
    # 4) cabecera con una columna menos -> FAILED (item_failed)
    save(base_cfg("smoke_bad_header", "cc-smoke-d"))
    write_partition(out, "smoke_bad_header", day, HEADER[:-1], [r[:-1] for r in rows(rng, 200, day)], 1, True)
    expected.append({"tabla": "smoke_bad_header", "particion": day, "estado": "FAILED", "escenario": "cabecera"})
    # 5) ejecución dedicada forzada
    cfg = base_cfg("smoke_dedicated", "cc-smoke-d")
    cfg["compute"]["dedicated_run"] = True
    save(cfg)
    write_partition(out, "smoke_dedicated", day, HEADER, rows(rng, 3000, day), files, True)
    expected.append({"tabla": "smoke_dedicated", "particion": day, "estado": "SUCCEEDED", "rows_in": 3000,
                     "rows_out": 3000, "rows_rejected": 0, "escenario": "dedicada"})
    # 6) prioridad alta: sirve para la regla de marcador _SUCCESS (se entrega aparte con --solo-alta)
    cfg = base_cfg("smoke_alta", "cc-smoke-d")
    cfg["compute"]["priority"] = "alta"
    save(cfg)
    write_partition(out, "smoke_alta", day, HEADER, rows(rng, 500, day), files, True)
    expected.append({"tabla": "smoke_alta", "particion": day, "estado": "SUCCEEDED", "rows_in": 500, "rows_out": 500,
                     "rows_rejected": 0, "escenario": "prioridad_alta"})
    # 7) control negativo: sin _SUCCESS no debe ingestarse
    save(base_cfg("smoke_sin_marcador", "cc-smoke-d"))
    write_partition(out, "smoke_sin_marcador", day, HEADER, rows(rng, 100, day), 1, False)
    not_expected.append({"tabla": "smoke_sin_marcador", "particion": day, "escenario": "sin_marcador"})

    manifest = {"seed": seed, "tables_normales": tables, "days": day_list, "expected": expected,
                "not_expected": not_expected}
    (out / "expected.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    return manifest


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default="smoke_out")
    p.add_argument("--tables", type=int, default=30, help="tablas normales (repartidas en 3 centros de costo)")
    p.add_argument("--days", type=int, default=1, help="particiones por tabla normal")
    p.add_argument("--rows", type=int, default=2000)
    p.add_argument("--files", type=int, default=3, help="archivos por partición")
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args(argv)
    m = generate(Path(a.out), a.tables, a.days, a.rows, a.files, a.seed)
    print(f"Generado en {a.out}: {a.tables} tablas normales x {a.days} día(s) + 7 escenarios; "
          f"{len(m['expected'])} particiones esperadas, {len(m['not_expected'])} que no deben ingestarse")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
