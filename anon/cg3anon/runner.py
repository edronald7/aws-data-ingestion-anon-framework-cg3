"""Procesa un plan de anonimización: cada (anonimización, partición) en un hilo, con aislamiento de fallos por item.

Write-Audit-Publish por partición:
  1. WRITE   escribe la salida en analytics/_cg3_work/<run_id>/... (nada visible para los consumidores);
  2. AUDIT   filas, columnas y tipos de lo escrito, tokens bien formados y distintos del original, nulos conservados, escaneo de fugas;
  3. PUBLISH borra la partición final, copia los archivos auditados y escribe el marcador `_CG3_SUCCESS` AL FINAL (manifiesto).
Si algo falla antes del paso 3 no se toca la partición publicada. Entre el borrado y el marcador la partición está incompleta
(S3 no tiene renombrado atómico): el marcador es la señal de partición completa (docs/13 §3).
"""
from __future__ import annotations

import json
import re
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from cg3anon import alerts, audit, reporting, state
from cg3anon import keys as K
from cg3anon.discovery import marker_fingerprint
from cg3anon import transform as X
from cg3anon.manifest import assert_no_secrets, build_manifest, column_report
from cg3anon.plan import Item, Plan
from cg3anon.storage import Storage

SUCCESS_MARKER = "_CG3_SUCCESS"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_key(item: Item) -> str:
    return state.state_key(item.nombre, item.partition_key)


def lock_key(item: Item) -> str:
    return state.lock_key(item.nombre, item.partition_key)


def work_prefix(plan: Plan, item: Item) -> str:
    return f"_cg3_work/{plan.run_id}/{item.nombre}/{item.partition_key}"


def already_done(storage: Storage, plan: Plan, item: Item) -> bool:
    """La partición ya se anonimizó con ESTA huella de origen, esta versión de config y esta versión de llave."""
    if item.force or not storage.exists(plan.logs_bucket, state_key(item)):
        return False
    try:
        st = json.loads(storage.get_text(plan.logs_bucket, state_key(item)))
    except ValueError:
        return False
    return state.is_done(st, item.fingerprint, item.config_version_id, item.config["privacy"]["key_version"])


def _source_unchanged(storage: Storage, item: Item) -> bool:
    """El marcador sigue siendo el que el trigger vio: si el productor reescribió la partición, lo que se lea ya no es lo que se
    anunció (puede ser una mezcla) y se deja para el siguiente ciclo, que verá la huella nueva."""
    if not item.marker_key:
        return True
    meta = storage.head(item.source_bucket, item.marker_key)
    return bool(meta) and marker_fingerprint(meta) == item.fingerprint


def _check_destination(storage: Storage, plan: Plan, item: Item) -> None:
    """Solo se publica sobre un destino VACÍO o que ya es de esta anonimización (marcador con el mismo nombre, o estado propio)."""
    marker = f"{item.target_prefix}/{SUCCESS_MARKER}"
    if storage.exists(item.target_bucket, marker):
        try:
            owner = json.loads(storage.get_text(item.target_bucket, marker)).get("nombre")
        except ValueError:
            owner = None
        if owner != item.nombre:
            raise audit.AuditFailed([f"el destino pertenece a otra anonimización ({owner!r}): no se sobrescribe"])
        return
    if storage.list_keys(item.target_bucket, item.target_prefix) and not item.force \
            and not storage.exists(plan.logs_bucket, state_key(item)):
        raise audit.AuditFailed([f"el destino '{item.target_prefix}' tiene archivos y no es de esta anonimización (sin marcador ni estado): "
                                 "no se borra; si son restos de una publicación interrumpida, reprocese con --force"])


def _release_lock(storage: Storage, plan: Plan, item: Item) -> None:
    """Borra el lock SOLO si lo tomó esta ejecución (si venció y otra lo retomó, no se le quita)."""
    try:
        owner = json.loads(storage.get_text(plan.logs_bucket, lock_key(item))).get("run_id")
    except Exception:
        return
    if owner == plan.run_id:
        storage.delete(plan.logs_bucket, lock_key(item))


def _safe_error(e: Exception, secrets: list[bytes]) -> str:
    """Mensaje de error para SNS, result.json y métricas: sin material de llave y sin cadenas hexadecimales largas."""
    text = f"{type(e).__name__}: {e}"
    try:
        assert_no_secrets(text, secrets)
    except Exception:
        return f"{type(e).__name__}: (detalle omitido: contenía material de llave)"
    return re.sub(r"[0-9a-fA-F]{32,}", "…", text)[:1500]


def _secrets(tr: X.Transformed) -> list[bytes]:
    out = []
    for k in tr.subkeys:
        out += [k, *K.hmac_pads(k)]
    return out


def process_item(spark: SparkSession, item: Item, plan: Plan, storage: Storage, keys) -> dict:
    t0 = time.time()
    cfg = item.config
    res = {"nombre": item.nombre, "partition_key": item.partition_key, "estado": "FAILED", "rows_in": None, "rows_out": None,
           "error": None, "violations": [], "findings": [], "unlisted": [], "columns_rows": [], "audit": "NA",
           "layer": item.layer, "partitions_written": []}
    secrets_seen: list[bytes] = []
    try:
        if already_done(storage, plan, item):
            res.update(estado="SKIPPED", audit="NA")
            return res
        if not _source_unchanged(storage, item):
            res.update(estado="SKIPPED", audit="NA", motivo="el marcador de origen cambió o desapareció: se reprocesa en el siguiente ciclo")
            return res
        _check_destination(storage, plan, item)
        src = spark.read.parquet(storage.uri(item.source_bucket, item.source_prefix))
        tr = X.build(spark, src, item, keys)
        secrets_seen = _secrets(tr)
        X.check_plan_clean(tr.df, tr.subkeys)
        # Sin `persist`: los valores originales (columnas auxiliares de la auditoría) no se guardan en memoria/disco de los workers.
        # El costo es leer la partición dos veces (auditar y escribir); el resultado es el mismo porque la transformación es determinista.
        stats = audit.aggregate(tr)
        res.update(rows_in=int(stats["rows"]), unlisted=tr.unlisted)
        violations, findings = audit.evaluate(tr, stats, cfg.get("quality", {}).get("leak_scan", "warn"))
        res.update(findings=findings, violations=violations)
        if violations:
            raise audit.AuditFailed(violations)

        # 1. WRITE (área de trabajo)
        work = work_prefix(plan, item)
        storage.delete_prefix(item.target_bucket, work)
        out = tr.df.select(*[F.col(f"`{c}`") for c in tr.out_cols])
        out.write.mode("overwrite").option("compression", cfg["target"].get("compression", "snappy")).parquet(
            storage.uri(item.target_bucket, work))

        # 2. AUDIT (lo escrito, leído de vuelta)
        back = spark.read.parquet(storage.uri(item.target_bucket, work))
        rows_out = back.count()
        viol = []
        if rows_out != res["rows_in"]:
            viol.append(f"filas de salida {rows_out} distintas de las de entrada {res['rows_in']}")
        if back.columns != tr.out_cols:
            viol.append("las columnas escritas no son exactamente las esperadas")
        elif dict(back.dtypes) != tr.out_types:
            viol.append("los tipos escritos no son los esperados")
        if viol:
            res["violations"] = viol
            raise audit.AuditFailed(viol)
        res["rows_out"] = int(rows_out)

        # 3. PUBLISH (antes, se confirma que el productor no reescribió la partición mientras se auditaba)
        if not _source_unchanged(storage, item):
            res.update(estado="SKIPPED", audit="NA", rows_out=None, motivo="el marcador cambió durante la auditoría: no se publica")
            return res
        _check_destination(storage, plan, item)
        storage.delete_prefix(item.target_bucket, item.target_prefix)
        copied = storage.copy_prefix(item.target_bucket, work, item.target_prefix)
        if not copied:
            raise audit.AuditFailed(["la salida no tiene archivos de datos"])
        started = _now_iso(t0)
        manifest = build_manifest(item, run_id=plan.run_id, rows_in=res["rows_in"], rows_out=res["rows_out"], started_at=started,
                                  finished_at=_now(), unlisted_dropped=tr.unlisted,
                                  leak_findings=findings)
        manifest["archivos"] = len(copied)
        assert_no_secrets(manifest, _secrets(tr))
        storage.put_text(item.target_bucket, f"{item.target_prefix}/{SUCCESS_MARKER}", json.dumps(manifest, ensure_ascii=False, indent=2))
        state = {"estado": "SUCCEEDED", "nombre": item.nombre, "partition_key": item.partition_key, "fingerprint": item.fingerprint,
                 "config_version_id": item.config_version_id, "key_version": cfg["privacy"]["key_version"], "run_id": plan.run_id,
                 "finished_at": _now(), "rows_in": res["rows_in"], "rows_out": res["rows_out"], "output_prefix": item.target_prefix}
        assert_no_secrets(state, _secrets(tr))
        storage.put_text(plan.logs_bucket, state_key(item), json.dumps(state, ensure_ascii=False))

        # métricas por columna (sin valores)
        cols = {c["name"]: c for c in cfg["columns"]}
        hash_idx = {h.out: i for i, h in enumerate(tr.hash_cols)}
        for i, o in enumerate(tr.out_cols):
            src_name = next((n for n, c in cols.items() if (c.get("as") or n) == o and c["action"] != "drop"), o)
            c = cols[src_name]
            rep = next(r for r in column_report(cfg) if r["name"] == src_name)
            res["columns_rows"].append({
                "columna": src_name, "salida": o, "accion": c["action"], "dominio": rep.get("domain"),
                "normalizador": (json.dumps(rep["normalizer"], sort_keys=True) if isinstance(rep.get("normalizer"), (dict, list))
                                 else rep.get("normalizer")),
                "clasificacion": c.get("classification"), "filas": res["rows_in"], "nulos": int(stats[f"nulls_{i}"]),
                "distintos": int(stats[f"hdist_{hash_idx[o]}"]) if o in hash_idx else None})
        res.update(estado="SUCCEEDED", audit="OK",
                   partitions_written=[{"prefix": item.target_prefix, "values": dict(item.values)}])
    except audit.AuditFailed as e:
        res.update(estado="FAILED", audit="FAILED", error=_safe_error(RuntimeError(f"auditoría: {e}"), secrets_seen), violations=e.violations)
    except Exception as e:
        res.update(estado="FAILED", error=_safe_error(e, secrets_seen))
        print(f"cg3-anon: {item.nombre}/{item.partition_key} falló: {type(e).__name__}")    # sin traza: podría citar datos
    finally:
        try:
            storage.delete_prefix(item.target_bucket, work_prefix(plan, item))
        except Exception:
            pass
        try:
            _release_lock(storage, plan, item)
        except Exception:
            pass
        res["duration_s"] = round(time.time() - t0, 2)
    return res


def _now_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def emit_event(item: Item, plan: Plan, res: dict, put_events: Callable) -> None:
    put_events([{"Source": "cg3", "DetailType": "cg3.anon.completada",
                 "Detail": json.dumps({"nombre": item.nombre, "particion": item.values, "output_bucket": item.target_bucket,
                                       "output_prefix": item.target_prefix, "rows_out": res["rows_out"], "run_id": plan.run_id,
                                       "key_version": item.config["privacy"]["key_version"]})}])


def _report(spark, plan: Plan, storage: Storage, results: list[dict], items: dict[str, Item], started: datetime,
            finished: datetime, duration: float, estado: str) -> None:
    bq = plan.logs_bucket
    parts, cols = [], []
    for r in results:
        it = items[(r["nombre"], r["partition_key"])]
        parts.append({"run_id": plan.run_id, "nombre": r["nombre"], "particion": r["partition_key"], "layer": r["layer"],
                      "fingerprint": it.fingerprint, "config_version_id": it.config_version_id,
                      "key_version": it.config["privacy"]["key_version"], "estado": r["estado"], "rows_in": r["rows_in"],
                      "rows_out": r["rows_out"], "unlisted_dropped": len(r["unlisted"]), "leak_findings": len(r["findings"]),
                      "audit": r["audit"], "duration_s": r["duration_s"], "error": r["error"], "created_at": finished,
                      "fecha": finished.date()})
        cols += [{"run_id": plan.run_id, "nombre": r["nombre"], "particion": r["partition_key"], "created_at": finished,
                  "fecha": finished.date(), **c} for c in r["columns_rows"]]
    ok = sum(r["estado"] == "SUCCEEDED" for r in results)
    sk = sum(r["estado"] == "SKIPPED" for r in results)
    runs = [{"run_id": plan.run_id, "job_name": plan.job_name, "tags": plan.tags, "env": plan.env, "project": plan.project,
             "estado": estado, "items_total": len(results), "items_ok": ok, "items_skipped": sk,
             "items_failed": len(results) - ok - sk, "duration_s": duration,
             "dpu_seconds": reporting.dpu_seconds(duration, plan.worker_type, plan.workers), "started_at": started,
             "finished_at": finished, "error": "; ".join(f"{r['nombre']}: {r['error']}" for r in results if r.get("error"))[:1000] or None,
             "fecha": finished.date()}]
    R = reporting
    R.write_table(spark, storage, bq, "anon_columns", cols, R.ANON_COLUMNS_SCHEMA)
    R.write_table(spark, storage, bq, "anon_partitions", parts, R.ANON_PARTITIONS_SCHEMA)
    R.write_table(spark, storage, bq, "anon_runs", runs, R.ANON_RUNS_SCHEMA)


def run_plan(spark: SparkSession, plan: Plan, storage: Storage, keys,
             put_events: Callable | None = None, publish: Callable | None = None) -> dict:
    """`keys`: objeto con `subkey(version, domain, table=, isolation=)` (`MasterKeys` o `LazyKeys`). Con `LazyKeys` el secreto solo se
    lee cuando una columna `hash` lo usa."""
    X.configure(spark)
    t0 = time.time()
    started = datetime.now(timezone.utc)
    def work(item: Item) -> dict:
        spark.sparkContext.setLocalProperty("spark.scheduler.pool", item.nombre)
        r = process_item(spark, item, plan, storage, keys)
        if put_events and r["estado"] == "SUCCEEDED":
            try:
                emit_event(item, plan, r, put_events)
            except Exception as e:
                r["event_error"] = f"{type(e).__name__}"[:200]
        return r

    with ThreadPoolExecutor(max_workers=max(1, min(plan.threads, len(plan.items)))) as ex:
        results = list(ex.map(work, plan.items))

    ok = sum(r["estado"] == "SUCCEEDED" for r in results)
    sk = sum(r["estado"] == "SKIPPED" for r in results)
    failed = len(results) - ok - sk
    estado = "SUCCEEDED" if failed == 0 else ("FAILED" if ok + sk == 0 else "PARTIAL")
    duration = round(time.time() - t0, 2)
    finished = datetime.now(timezone.utc)
    summary = {"run_id": plan.run_id, "job_name": plan.job_name, "tags": plan.tags, "estado": estado, "items_total": len(results),
               "items_ok": ok, "items_skipped": sk, "items_failed": failed, "duration_s": duration}
    items = {(i.nombre, i.partition_key): i for i in plan.items}
    try:                                              # métricas y alertas no deben tumbar el resultado
        _report(spark, plan, storage, results, items, started, finished, duration, estado)
    except Exception as e:
        summary["report_error"] = f"{type(e).__name__}: {e}"[:500]
        traceback.print_exc()
    configs = {i.nombre: i.config for i in plan.items}
    summary["alert_errors"] = alerts.publish_all(alerts.build_alerts(plan, results, configs), plan.alerts_topic_arn, publish)
    for r in results:
        r.pop("columns_rows", None)
    summary["items"] = results
    storage.put_text(plan.logs_bucket, f"cg3/anon/batches/{plan.run_id}/result.json",
                     json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return summary
