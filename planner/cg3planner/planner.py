"""Ciclo del Planner: descubre, filtra, agrupa por tags, empaqueta y lanza ejecuciones Glue."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone

import yaml
from cg3.buckets import Names, source_bucket, substitute_vars, target_bucket
from cg3.tags import canonical_tags, job_name as tag_job_name, tag_group_hash

from cg3planner import glue_ops, state
from cg3planner.config_check import check_config, find_target_conflicts
from cg3planner.awscron import CronError, is_due
from cg3planner.discovery import discover
from cg3planner.sizing import GB, estimate_bytes, merge_sizing, pack, run_resources

CONFIG_PREFIX = "cg3/config/ingestas/"
PRIO = {"alta": 0, "normal": 1, "baja": 2}


def load_configs(store, bucket: str, env: str, project: str, buckets: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Lee y VALIDA las configs. Una config inválida o que se solape con el destino de otra más antigua se rechaza
    (no se ingesta) y se informa en `errors`; las demás siguen."""
    cfgs, errors, order = [], [], {}
    for obj in store.list(bucket, CONFIG_PREFIX):
        parts = obj["key"].split("/")
        if len(parts) != 5 or parts[-1] != "config.yaml":             # cg3/config/ingestas/<tabla>/config.yaml
            continue
        try:
            cfg = yaml.safe_load(substitute_vars(store.get_text(bucket, obj["key"]), project, env))
            problems = check_config(cfg, parts[3], buckets)
            if problems:
                errors.append(f"{obj['key']}: " + "; ".join(problems))
                continue
            cfgs.append(cfg)
            order[cfg["tabla"]] = obj["last_modified"].timestamp()
        except Exception as e:
            errors.append(f"{obj['key']}: {type(e).__name__}: {e}")
    rejected = find_target_conflicts([(c["tabla"], c["target"]["prefix"], order[c["tabla"]]) for c in cfgs])
    for tabla, why in rejected.items():
        errors.append(f"cg3/config/ingestas/{tabla}/config.yaml: {why}")
    return [c for c in cfgs if c["tabla"] not in rejected], errors


def load_sizing(store, bucket: str, key: str = "cg3/config/sizing.yaml") -> dict:
    text = store.get_text(bucket, key)
    return merge_sizing(yaml.safe_load(text) if text else None)


def _log(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False, default=str))


def run_cycle(*, env: str, project: str, store, glue, role_arn: str, alerts_topic_arn: str | None = None,
              bucket_overrides: dict | None = None, sizing: dict | None = None,
              now: datetime | None = None,
              only_tables: set[str] | None = None, ignore_gate: bool = False,
              force_partitions: set[tuple[str, str]] | None = None, dry_run: bool = False) -> dict:
    now = now or datetime.now(timezone.utc)
    names = Names(project, env, bucket_overrides)
    b = names.buckets
    art, logs = b["artifacts"], b["logs_qa"]
    sizing = sizing or load_sizing(store, art)
    cfgs, cfg_errors = load_configs(store, art, env, project, b)
    force_partitions = force_partitions or set()
    summary = {"project": project, "env": env, "at": now.isoformat(), "config_errors": cfg_errors, "tables": {}, "runs": [],
               "blocked": []}

    # ---- 1. candidatos ----
    candidates: list[dict] = []
    for cfg in cfgs:
        tabla = cfg["tabla"]
        if only_tables is not None and tabla not in only_tables:
            continue
        info = summary["tables"].setdefault(tabla, {"estado": "ok", "pendientes": 0, "omitidas": defaultdict(int)})
        retry_open = False
        try:
            if not ignore_gate:
                last = state.get_last_launch(store, logs, tabla)
                if not is_due(cfg.get("schedule", {"enabled": False}), last, now):
                    # Fuera de ventana, pero con reintentos pendientes la tabla sigue evaluándose
                    # (si no, una falla esperaría al siguiente disparo del cron).
                    if not cfg.get("schedule", {}).get("enabled", True) or not state.retry_flag_exists(store, logs, tabla):
                        info["estado"] = "fuera_de_ventana"
                        continue
                    retry_open = True
            parts, stats = discover(store, source_bucket(cfg, b), cfg, now)
            info["descubrimiento"] = stats
        except (CronError, Exception) as e:  # una tabla con problemas no frena a las demás
            info["estado"] = f"error: {type(e).__name__}: {e}"
            continue
        comp = cfg.get("compute", {})
        timeout = int(comp.get("timeout_min", 120))
        for p in parts:
            pk, fp = p["partition_key"], p["fingerprint"]
            forced = (tabla, pk) in force_partitions
            if not p["ready"] and not forced:
                info["omitidas"]["no_lista"] += 1
                continue
            mf = state.manifest(store, logs, tabla, pk)
            if mf and mf.get("fingerprint") == fp and not forced:
                info["omitidas"]["sin_cambios"] += 1
                if not dry_run:                       # limpiar intentos obsoletos es una escritura: no en dry-run
                    state.clear_attempts(store, logs, tabla, pk)
                continue
            if not forced:
                why = state.attempts_block(store, logs, tabla, pk, fp, now, sizing["retry"])
                if why:
                    info["omitidas"][why] += 1
                    continue
            est = estimate_bytes(p["files"], sizing)
            candidates.append({
                "tabla": tabla, "partition_key": pk, "values": p["values"], "files": p["files"], "fingerprint": fp,
                "force": forced, "source_bucket": source_bucket(cfg, b), "target_bucket": target_bucket(cfg, b),
                "config": cfg, "est_bytes": est, "prio": PRIO.get(comp.get("priority", "normal"), 1),
                "group": tag_group_hash(cfg["tags"]), "timeout": timeout,
                "dedicated": bool(comp.get("dedicated_run")) or est > float(sizing["batching"]["dedicated_above_gb"]) * GB,
            })
            info["pendientes"] += 1
        # Reintento resuelto: nada por lanzar ni en espera de backoff -> se cierra la bandera
        if retry_open and not info["pendientes"] and not info["omitidas"].get("espera_reintento"):
            state.clear_retry_flag(store, logs, tabla)
    for t in summary["tables"].values():
        t["omitidas"] = dict(t["omitidas"])

    # ---- 2. ejecuciones por grupo de tags ----
    by_group: dict[str, list[dict]] = defaultdict(list)
    for c in candidates:
        by_group[c["group"]].append(c)
    runs: list[dict] = []
    for g, items in by_group.items():
        tags = canonical_tags(items[0]["config"]["tags"])
        ded = [i for i in items if i["dedicated"]]
        batch = [i for i in items if not i["dedicated"]]
        for i in ded:
            runs.append({"group": g, "tags": tags, "mode": "dedicada", "items": [i]})
        for bn in pack(batch, sizing):
            runs.append({"group": g, "tags": tags, "mode": "lote", "items": bn})
    runs.sort(key=lambda r: (min(i["prio"] for i in r["items"]), r["group"], r["items"][0]["tabla"]))

    # ---- 3. lanzar con límites ----
    bt = sizing["batching"]
    per_group: dict[str, int] = defaultdict(int)
    blocked_groups: set[str] = set()
    created_jobs: set[str] = set()
    launched = 0
    for n, run in enumerate(runs, 1):
        g = run["group"]
        if launched >= int(bt["max_runs_per_cycle"]) or g in blocked_groups or per_group[g] >= int(bt["max_runs_per_tag_group"]):
            summary["blocked"].append({"group": g, "items": len(run["items"]), "motivo": "limite_de_ciclo_o_grupo"})
            continue
        run_id = f"cg3-{now:%Y%m%d%H%M%S}-{g}-{n}"
        job = tag_job_name(run["tags"], f"{project}/{env}")
        if dry_run:
            wt, wk = run_resources(sum(i["est_bytes"] for i in run["items"]), sum(len(i["files"]) for i in run["items"]),
                                   run["items"][0]["config"].get("compute", {}) if run["mode"] == "dedicada" else None, sizing)
            summary["runs"].append({"run_id": run_id, "job": job, "mode": run["mode"], "dry_run": True,
                                    "worker_type": wt, "workers": wk,
                                    "est_gb": round(sum(i["est_bytes"] for i in run["items"]) / GB, 3),
                                    "tables": [(i["tabla"], i["partition_key"]) for i in run["items"]]})
            continue
        locked = []
        for it in run["items"]:
            if state.acquire_lock(store, logs, it["tabla"], it["partition_key"], run_id, now, it["timeout"],
                                  int(sizing["lock"]["stale_margin_minutes"])):
                locked.append(it)
            else:                                           # otro job la procesa (o quedó un lock huérfano): se informa
                om = summary["tables"][it["tabla"]]["omitidas"]
                om["lock_vigente"] = om.get("lock_vigente", 0) + 1
        if not locked:
            continue
        try:
            wtype, workers = run_resources(sum(i["est_bytes"] for i in locked), sum(len(i["files"]) for i in locked),
                                           locked[0]["config"].get("compute", {}) if run["mode"] == "dedicada" else None, sizing)
            if job not in created_jobs:
                glue_ops.ensure_job(glue, job, run["tags"], role_arn=role_arn, artifacts_bucket=art, logs_bucket=logs,
                                    max_concurrent=int(bt["max_runs_per_tag_group"]),
                                    owner_tags={"cg3:project": project, "cg3:env": env})
                created_jobs.add(job)
            plan = {"version": 1, "run_id": run_id, "env": env, "job_name": job, "tags": run["tags"],
                    "threads": min(int(bt["threads_per_run"]), len(locked)), "logs_bucket": logs,
                    "alerts_topic_arn": alerts_topic_arn, "mode": run["mode"], "worker_type": wtype, "workers": workers,
                    "metrics_db": names.metrics_db,
                    "buckets": {k: b[k] for k in ("input", "landing", "logs_qa")},
                    "tables": [{k: it[k] for k in ("tabla", "partition_key", "values", "files", "fingerprint", "force",
                                                   "source_bucket", "target_bucket", "config")} for it in locked]}
            store.put_text(logs, f"cg3/batches/{run_id}/plan.json", json.dumps(plan, ensure_ascii=False, default=str))
            flex = all(i["config"].get("compute", {}).get("execution_class") == "FLEX" for i in locked)
            job_run_id = glue_ops.start_run(glue, job, plan_uri=f"s3://{logs}/cg3/batches/{run_id}/plan.json", run_id=run_id,
                                            env=env, worker_type=wtype, workers=workers,
                                            timeout_min=max(i["timeout"] for i in locked), flex=flex)
        except glue_ops.LaunchBlocked as e:
            for it in locked:
                state.release_lock(store, logs, it["tabla"], it["partition_key"])
            blocked_groups.add(g)
            summary["blocked"].append({"group": g, "items": len(locked), "motivo": str(e)})
            continue
        except Exception as e:
            for it in locked:
                state.release_lock(store, logs, it["tabla"], it["partition_key"])
            summary["runs"].append({"run_id": run_id, "job": job, "error": f"{type(e).__name__}: {e}"})
            continue
        store.put_text(logs, f"cg3/batches/{run_id}/launch.json",
                       json.dumps({"job_run_id": job_run_id, "job": job, "worker_type": wtype, "workers": workers}))
        for it in locked:
            state.record_attempt(store, logs, it["tabla"], it["partition_key"], it["fingerprint"], now)
        for tabla in {i["tabla"] for i in locked}:
            state.set_last_launch(store, logs, tabla, now)
            state.set_retry_flag(store, logs, tabla, now)
        per_group[g] += 1
        launched += 1
        summary["runs"].append({"run_id": run_id, "job": job, "job_run_id": job_run_id, "mode": run["mode"],
                                "worker_type": wtype, "workers": workers,
                                "tables": [(i["tabla"], i["partition_key"]) for i in locked]})
    _log(evento="ciclo", project=project, env=env, candidatos=len(candidates), ejecuciones=len(summary["runs"]),
         bloqueadas=len(summary["blocked"]), errores_config=len(cfg_errors))
    return summary
