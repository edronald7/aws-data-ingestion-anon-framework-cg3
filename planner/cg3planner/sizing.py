"""Parámetros de dimensionamiento y lotes (sizing.yaml) con valores por defecto."""
from __future__ import annotations

import math
from copy import deepcopy

DEFAULTS = {
    "planner_cycle_minutes": 15,
    "expansion_factor": {"csv": 1, "txt": 1, "csv.gz": 6, "txt.gz": 6, "parquet": 3, "json": 2, "json.gz": 8},
    "tiers": [
        {"up_to_gb": 2, "worker_type": "G.1X", "workers": 2},
        {"up_to_gb": 30, "worker_type": "G.1X", "workers": 20},
        {"up_to_gb": 300, "worker_type": "G.2X", "workers": 60},
        {"up_to_gb": None, "worker_type": "G.4X", "workers": 100},
    ],
    "batching": {"dedicated_above_gb": 10, "max_tables": 25, "max_gb": 20, "threads_per_run": 6,
                 "max_workers_per_run": 60, "max_runs_per_tag_group": 5, "max_runs_per_cycle": 20},
    "retry": {"max_attempts": 3, "backoff_minutes": 60},
    "lock": {"stale_margin_minutes": 15},
}
GB = 1024 ** 3


def merge_sizing(user: dict | None) -> dict:
    out = deepcopy(DEFAULTS)
    for k, v in (user or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def file_category(key: str) -> str:
    k = key.lower()
    gz = k.endswith((".gz", ".bz2"))
    base = k.rsplit(".", 1)[0] if gz else k
    ext = base.rsplit(".", 1)[-1] if "." in base else ""
    ext = {"jsonl": "json", "ndjson": "json"}.get(ext, ext)
    return f"{ext}.gz" if gz else ext


def estimate_bytes(files: list[dict], sizing: dict) -> int:
    ef = sizing["expansion_factor"]
    return int(sum(f["size"] * ef.get(file_category(f["key"]), 1) for f in files))


def pick_tier(est_bytes: int, sizing: dict) -> tuple[str, int]:
    gb = est_bytes / GB
    for t in sizing["tiers"]:
        if t["up_to_gb"] is None or gb <= t["up_to_gb"]:
            return t["worker_type"], int(t["workers"])
    last = sizing["tiers"][-1]
    return last["worker_type"], int(last["workers"])


def run_resources(items_est: int, n_files: int, dedicated_cfg: dict | None, sizing: dict) -> tuple[str, int]:
    """WorkerType y nº de workers (máximo con auto scaling) de una ejecución."""
    wtype, workers = pick_tier(items_est, sizing)
    if dedicated_cfg is None:                                   # lote
        workers = min(workers, int(sizing["batching"]["max_workers_per_run"]))
    else:                                                       # dedicada: manda la config de la ingesta
        if dedicated_cfg.get("worker_type"):
            wtype = dedicated_cfg["worker_type"]
        if dedicated_cfg.get("max_workers"):
            workers = min(workers, int(dedicated_cfg["max_workers"]))
        if dedicated_cfg.get("min_workers"):
            workers = max(workers, int(dedicated_cfg["min_workers"]))
    workers = min(workers, max(2, math.ceil(n_files / 4)))     # csv.gz no se divide: no más workers que archivos/4
    return wtype, max(2, workers)


def pack(items: list[dict], sizing: dict) -> list[list[dict]]:
    """First-fit decreasing por bytes estimados, respetando max_tables y max_gb.

    `items` ya vienen ordenados por prioridad; dentro de la misma prioridad se ordena por tamaño desc.
    """
    b = sizing["batching"]
    max_bytes = float(b["max_gb"]) * GB
    bins: list[dict] = []
    ordered = sorted(items, key=lambda i: (i["prio"], -i["est_bytes"], i["tabla"], i["partition_key"]))
    for it in ordered:
        for bn in bins:
            if len(bn["items"]) < int(b["max_tables"]) and bn["bytes"] + it["est_bytes"] <= max_bytes:
                bn["items"].append(it)
                bn["bytes"] += it["est_bytes"]
                break
        else:
            bins.append({"items": [it], "bytes": it["est_bytes"]})
    return [bn["items"] for bn in bins]
