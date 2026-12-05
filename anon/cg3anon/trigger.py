"""Ciclo del trigger de anonimización: descubre particiones listas, descarta lo ya hecho, agrupa por tags y lanza el job de Glue.

NO lee datos ni toca llaves: solo configs, marcadores y estado. Lo invocan (a) un evento de S3 por marcador creado, (b) el `reconcile`
programado, que es la GARANTÍA (los eventos solo aceleran) y (c) la ejecución manual (`cg3 anon run`).
"""
from __future__ import annotations

import json
import secrets
from collections import defaultdict
from datetime import datetime, timezone

from cg3.buckets import Names
from cg3.tags import anon_job_name, canonical_tags, tag_group_hash

from cg3anon import alerting, discovery, glue_ops, state
from cg3anon.configs import load_configs, load_settings
from cg3anon.plan import parse_plan, target_partition_prefix

DPU_ORDER = ["G.025X", "G.1X", "G.2X", "G.4X", "G.8X"]


def _log(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False, default=str))


def _resources(items: list[dict], settings: dict) -> tuple[str, int, int, bool]:
    """(worker_type, workers máximos, timeout en minutos, flex) del lote: el mayor de cada ítem (hay auto scaling)."""
    d = settings["compute"]
    comps = [i["config"].get("compute", {}) for i in items]
    wt = max((c.get("worker_type", d["worker_type"]) for c in comps), key=lambda w: DPU_ORDER.index(w) if w in DPU_ORDER else 1)
    workers = max(2, max(int(c.get("max_workers", d["max_workers"])) for c in comps))
    timeout = max(int(c.get("timeout_min", d["timeout_min"])) for c in comps)
    flex = all(c.get("execution_class") == "FLEX" for c in comps)
    return wt, workers, timeout, flex


def run_cycle(*, project: str, env: str, store, glue, role_arn: str, alerts_topic_arn: str | None = None,
              bucket_overrides: dict | None = None, enabled_layers=("landing",), now: datetime | None = None,
              only: str | None = None, partition_key: str | None = None, marker_event: tuple[str, str] | None = None,
              force: bool = False, dry_run: bool = False, settings: dict | None = None, publish=None) -> dict:
    now = now or datetime.now(timezone.utc)
    names = Names(project, env, bucket_overrides)
    b = names.buckets
    art, logs = b["artifacts"], b["logs_qa"]
    settings = settings or load_settings(store, art)
    cfgs, cfg_errors = load_configs(store, art, project, env, set(enabled_layers))
    summary = {"project": project, "env": env, "at": now.isoformat(), "config_errors": cfg_errors, "anonimizaciones": {}, "runs": [],
               "blocked": []}
    if not dry_run and not only and not marker_event:         # solo el reconcile completo ve TODAS las configs: avisa de las rechazadas
        summary["alerta_configs"] = alerting.notify_config_errors(store, logs, cfg_errors, now, project=project, env=env,
                                                                 topic_arn=alerts_topic_arn, publish=publish)

    # ---- 1. candidatos ----
    candidates: list[dict] = []
    for entry in cfgs:
        cfg = entry["cfg"]
        nombre = cfg["nombre"]
        if only and nombre != only:
            continue
        layer = cfg["source"]["layer"]
        bucket = b[layer]
        if marker_event and marker_event[0] != bucket:
            continue
        info = summary["anonimizaciones"].setdefault(nombre, {"estado": "ok", "pendientes": 0, "omitidas": defaultdict(int)})
        try:
            if marker_event:
                p = discovery.partition_from_marker_key(cfg, marker_event[1])
                parts = [p] if p else []
            else:
                parts = discovery.list_partitions(store, bucket, cfg)
            inspected = discovery.inspect_all(store, bucket, cfg, parts, now, force)
        except Exception as e:                            # una anonimización con problemas no frena a las demás
            info["estado"] = f"error: {type(e).__name__}"
            continue
        kv = cfg["privacy"]["key_version"]
        for p in inspected:
            pk = p["partition_key"]
            if partition_key and pk != partition_key:
                continue
            if not p["ready"]:
                info["omitidas"]["no_lista"] += 1
                continue
            if not force and state.is_done(state.load_state(store, logs, nombre, pk), p["fingerprint"], entry["version"], kv):
                info["omitidas"]["sin_cambios"] += 1
                if not dry_run:
                    state.clear_attempts(store, logs, nombre, pk)
                continue
            if not force:
                why = state.attempts_block(store, logs, nombre, pk, p["fingerprint"], now, settings["retry"])
                if why:
                    info["omitidas"][why] += 1
                    continue
            candidates.append({"nombre": nombre, "partition_key": pk, "values": p["values"], "layer": layer, "source_bucket": bucket,
                               "source_prefix": p["prefix"], "marker_key": p["marker_key"], "fingerprint": p["fingerprint"],
                               "target_bucket": b["analytics"], "target_prefix": target_partition_prefix(cfg, p["values"]),
                               "config": cfg, "config_version_id": entry["version"], "force": force,
                               "group": tag_group_hash(cfg["tags"]), "timeout": int(cfg.get("compute", {}).get(
                                   "timeout_min", settings["compute"]["timeout_min"]))})
            info["pendientes"] += 1
    for t in summary["anonimizaciones"].values():
        t["omitidas"] = dict(t["omitidas"])

    # ---- 2. ejecuciones por grupo de tags ----
    by_group: dict[str, list[dict]] = defaultdict(list)
    for c in candidates:
        by_group[c["group"]].append(c)
    bt = settings["batching"]
    runs = []
    for g, items in by_group.items():
        items.sort(key=lambda i: (i["nombre"], i["partition_key"]))
        n = int(bt["max_partitions_per_run"])
        for k in range(0, len(items), n):
            runs.append({"group": g, "tags": canonical_tags(items[0]["config"]["tags"]), "items": items[k:k + n]})
    runs.sort(key=lambda r: (r["group"], r["items"][0]["nombre"], r["items"][0]["partition_key"]))

    # ---- 3. lanzar con límites ----
    per_group: dict[str, int] = defaultdict(int)
    blocked_groups: set[str] = set()
    created_jobs: set[str] = set()
    launched = 0
    for n, run in enumerate(runs, 1):
        g = run["group"]
        if launched >= int(bt["max_runs_per_cycle"]) or g in blocked_groups or per_group[g] >= int(bt["max_runs_per_tag_group"]):
            summary["blocked"].append({"group": g, "items": len(run["items"]), "motivo": "limite_de_ciclo_o_grupo"})
            continue
        run_id = f"cga-{now:%Y%m%d%H%M%S}-{g}-{n}-{secrets.token_hex(3)}"      # único: dos disparos en el mismo segundo no comparten plan
        job = anon_job_name(run["tags"], f"{project}/{env}")
        wtype, workers, timeout, flex = _resources(run["items"], settings)
        if dry_run:
            summary["runs"].append({"run_id": run_id, "job": job, "dry_run": True, "worker_type": wtype, "workers": workers,
                                    "particiones": [(i["nombre"], i["partition_key"]) for i in run["items"]]})
            continue
        locked = []
        run_timeout = max(it["timeout"] for it in run["items"])          # el job corre con el MAYOR timeout del lote: el lock, igual
        for it in run["items"]:
            if state.acquire_lock(store, logs, it["nombre"], it["partition_key"], run_id, now, run_timeout,
                                  int(settings["lock"]["stale_margin_minutes"])):
                locked.append(it)
            else:                                           # otro job la procesa (o quedó un lock huérfano)
                om = summary["anonimizaciones"][it["nombre"]]["omitidas"]
                om["lock_vigente"] = om.get("lock_vigente", 0) + 1
        if not locked:
            continue
        try:
            wtype, workers, timeout, flex = _resources(locked, settings)
            if job not in created_jobs:
                glue_ops.ensure_job(glue, job, run["tags"], role_arn=role_arn, artifacts_bucket=art,
                                    max_concurrent=int(bt["max_runs_per_tag_group"]),
                                    owner_tags={"cg3:project": project, "cg3:env": env})
                created_jobs.add(job)
            buckets = {r: b[r] for r in ("landing", "staging") if r in enabled_layers}
            plan = {"version": 1, "kind": "anon", "run_id": run_id, "env": env, "project": project, "job_name": job,
                    "tags": run["tags"], "threads": min(int(bt["threads_per_run"]), len(locked)), "logs_bucket": logs,
                    "alerts_topic_arn": alerts_topic_arn, "worker_type": wtype, "workers": workers,
                    "metrics_db": names.anon_metrics_db, "buckets": {**buckets, "analytics": b["analytics"], "logs_qa": logs},
                    "secret": {"name": names.anon_secret},
                    "items": [{k: it[k] for k in ("nombre", "partition_key", "values", "layer", "source_bucket", "source_prefix",
                                                  "marker_key", "fingerprint", "target_bucket", "target_prefix", "config",
                                                  "config_version_id", "force")} for it in locked]}
            text = json.dumps(plan, ensure_ascii=False, default=str)
            parse_plan(text)                                # el trigger no emite un plan que el job vaya a rechazar
            store.put_text(logs, state.batch_key(run_id, "plan.json"), text)
            job_run_id = glue_ops.start_run(glue, job, plan_uri=f"s3://{logs}/{state.batch_key(run_id, 'plan.json')}", run_id=run_id,
                                            env=env, worker_type=wtype, workers=workers, timeout_min=timeout, flex=flex)
        except glue_ops.LaunchBlocked as e:
            for it in locked:
                state.release_lock(store, logs, it["nombre"], it["partition_key"])
            blocked_groups.add(g)
            summary["blocked"].append({"group": g, "items": len(locked), "motivo": str(e)})
            continue
        except Exception as e:
            for it in locked:
                state.release_lock(store, logs, it["nombre"], it["partition_key"])
            summary["runs"].append({"run_id": run_id, "job": job, "error": f"{type(e).__name__}: {e}"[:500]})
            continue
        store.put_text(logs, state.batch_key(run_id, "launch.json"),
                       json.dumps({"job_run_id": job_run_id, "job": job, "worker_type": wtype, "workers": workers}))
        for it in locked:
            state.record_attempt(store, logs, it["nombre"], it["partition_key"], it["fingerprint"], now)
        per_group[g] += 1
        launched += 1
        summary["runs"].append({"run_id": run_id, "job": job, "job_run_id": job_run_id, "worker_type": wtype, "workers": workers,
                                "particiones": [(i["nombre"], i["partition_key"]) for i in locked]})
    _log(evento="ciclo_anon", project=project, env=env, candidatos=len(candidates), ejecuciones=len(summary["runs"]),
         bloqueadas=len(summary["blocked"]), errores_config=len(cfg_errors))
    return summary
