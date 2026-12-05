#!/usr/bin/env python3
"""Compara expected.json (gen_data.py) con lo que realmente quedó en cg3_metrics_<env>.run_tables.

Uso:  python verify.py --env dev --expected smoke_out/expected.json [--project P] [--settings cg3.toml] [--profile P] [--region R]
Requiere boto3 y el paquete cg3 (pip install -e ../cli[aws]). Código de salida 1 si hay diferencias.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _int(v):
    return None if v in (None, "") else int(float(v))


def latest_by_partition(rows: list[dict]) -> dict[tuple[str, str], dict]:
    """Última fila (por created_at) de cada (tabla, particion). `particion` es el partition_key, p. ej. 20250601."""
    out: dict[tuple[str, str], dict] = {}
    for r in sorted(rows, key=lambda r: r.get("created_at") or ""):
        out[(r["tabla"], r["particion"])] = r
    return out


def compare(manifest: dict, rows: list[dict]) -> list[str]:
    got = latest_by_partition(rows)
    problems: list[str] = []
    for e in manifest["expected"]:
        key = (e["tabla"], e["particion"])
        r = got.get(key)
        if r is None:
            problems.append(f"FALTA {key[0]}/{key[1]} ({e['escenario']}): no hay fila en run_tables")
            continue
        if r["estado"] != e["estado"]:
            problems.append(f"{key[0]}/{key[1]} ({e['escenario']}): estado {r['estado']} (esperado {e['estado']}) error={r.get('error')}")
            continue
        for k in ("rows_in", "rows_out", "rows_rejected"):
            if k in e and _int(r.get(k)) != e[k]:
                problems.append(f"{key[0]}/{key[1]} ({e['escenario']}): {k}={r.get(k)} (esperado {e[k]})")
        if "quality_status" in e and r.get("quality_status") != e["quality_status"]:
            problems.append(f"{key[0]}/{key[1]}: quality_status={r.get('quality_status')} (esperado {e['quality_status']})")
    for n in manifest.get("not_expected", []):
        if (n["tabla"], n["particion"]) in got:
            problems.append(f"NO DEBÍA INGESTARSE {n['tabla']}/{n['particion']} ({n['escenario']})")
    return problems


def fetch_rows(names, profile=None, region=None, days: int = 3) -> list[dict]:
    from cg3 import aws
    athena = aws.session(profile, region).client("athena")
    sql = (f"SELECT tabla, particion, estado, rows_in, rows_out, rows_rejected, quality_status, error, "
           f"cast(created_at as varchar) AS created_at FROM run_tables WHERE tabla LIKE 'smoke\\_%' ESCAPE '\\' "
           f"AND fecha >= date_add('day', -{int(days)}, current_date)")
    return aws.athena_rows(athena, sql, names.workgroup, names.metrics_db)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--env", required=True)
    p.add_argument("--expected", required=True)
    p.add_argument("--project")
    p.add_argument("--settings", help="ruta de cg3.toml")
    p.add_argument("--profile")
    p.add_argument("--region")
    p.add_argument("--days", type=int, default=3)
    a = p.parse_args(argv)
    from cg3 import settings
    st = settings.load(a.settings)
    names = settings.names_for(a.env, project=a.project, required=True, settings=st)
    manifest = json.loads(Path(a.expected).read_text())
    problems = compare(manifest, fetch_rows(names, a.profile or st.profile, a.region or st.region, a.days))
    total = len(manifest["expected"]) + len(manifest.get("not_expected", []))
    if problems:
        print(f"{len(problems)} diferencia(s) sobre {total} comprobaciones:")
        for x in problems:
            print("  -", x)
        return 1
    print(f"OK: {total} comprobaciones coinciden con run_tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
