"""Procesa un plan: cada (tabla, partición) en un hilo; aislamiento de fallos por item."""
from __future__ import annotations

import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from cg3job import alerts, metrics, quality, reporting
from cg3job import spark_ops as ops
from cg3job.plan import Item, Plan, is_direct_write, output_prefix
from cg3job.storage import Storage

SUCCESS_MARKER = "_CG3_SUCCESS"
_table_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _table_lock(tabla: str) -> threading.Lock:
    with _locks_guard:
        return _table_locks.setdefault(tabla, threading.Lock())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _state_key(item: Item) -> str:
    return f"cg3/state/{item.tabla}/{item.partition_key}.json"


def _lock_key(item: Item) -> str:
    return f"cg3/locks/{item.tabla}/{item.partition_key}.lock"


def _write_good(good: DataFrame, item: Item, by: list[str], storage: Storage) -> list[dict]:
    """Escribe parquet. Devuelve lista de particiones escritas ([{dir, values}])."""
    cfg = item.config
    t = cfg["target"]
    comp = t.get("compression", "snappy")
    if is_direct_write(cfg):
        prefix = output_prefix(cfg, item.values)
        path = storage.uri(item.target_bucket, prefix)
        # columnas de partición no van dentro del archivo
        pnames = {p["name"] for p in cfg.get("partitions", [])}
        out = good.drop(*[c for c in good.columns if c in pnames])
        out.write.mode("overwrite").option("compression", comp).parquet(path)
        return [{"prefix": prefix, "values": dict(item.values)}]
    # múltiples valores de partición: partitionBy + overwrite dinámico, serializado por tabla
    root = storage.uri(item.target_bucket, t["prefix"].strip("/"))
    vals = [r.asDict() for r in good.select(*by).distinct().collect()]
    with _table_lock(item.tabla):
        good.write.mode("overwrite").partitionBy(*by).option("compression", comp).parquet(root)
    written = []
    for v in vals:
        d = "/".join(f"{n}={v[n]}" for n in by)
        written.append({"prefix": f"{t['prefix'].strip('/')}/{d}", "values": {k: str(x) for k, x in v.items()}})
    return written


class QualityBlocked(Exception):
    """Regla de calidad violada con quality.on_violation = fail: no se publica la partición."""


def _write_rejects(persisted: DataFrame, item: Item, plan: Plan, storage: Storage, colnames: list[str]) -> None:
    rej = persisted.filter(F.size(ops.ERRORS) > 0).select(
        *[F.col(f"{n}__raw").alias(n) for n in colnames], F.col(ops.SRC_FILE).alias("archivo_origen"),
        F.col(ops.CORRUPT).alias("fila_cruda"), F.col(ops.ERRORS).alias("errores"))
    rej_path = storage.uri(plan.logs_bucket, f"cg3/rejected/{item.tabla}/{item.partition_key}/{plan.run_id}")
    rej.write.mode("overwrite").option("compression", "snappy").parquet(rej_path)


def process_item(spark: SparkSession, item: Item, plan: Plan, storage: Storage) -> dict:
    t0 = time.time()
    res = {"tabla": item.tabla, "partition_key": item.partition_key, "estado": "FAILED",
           "files_in": len(item.files), "bytes_in": item.total_bytes, "violations": [], "metrics_rows": [],
           "quality_rows": [], "quality_status": "OK"}
    persisted = None
    try:
        cfg = item.config
        df, extra, from_text, drift = ops.read_raw(spark, item, storage)
        res["drift_extra"] = drift.get("extra", []) if cfg.get("schema_drift", "fail") != "fail" else []
        typed = ops.type_and_validate(df, item, from_text, extra)
        typed, by = ops.add_partition_columns(typed, item)
        typed = ops.partition_errors(typed, by)
        persisted = typed.persist()

        stats = persisted.agg(F.count(F.lit(1)).alias("n"),
                              F.sum(F.when(F.size(ops.ERRORS) > 0, 1).otherwise(0)).alias("bad")).collect()[0]
        rows_in, rows_bad = int(stats["n"]), int(stats["bad"] or 0)
        rows_out = rows_in - rows_bad
        colnames = [c["name"] for c in cfg["schema"]] + extra

        # ---- métricas y calidad (antes de escribir) ----
        q = cfg.get("quality", {})
        rules = q.get("rules", [])
        created = datetime.now(timezone.utc)
        valid = persisted.filter(F.size(ops.ERRORS) == 0)
        m = metrics.compute(valid, cfg, from_text, sorted({r["column"] for r in rules if r["type"] == "unique"}))
        hist_avg, hist_n = None, 0
        deltas = [r for r in rules if r["type"] == "row_count_delta"]
        if deltas:
            hist_avg, hist_n = reporting.history_avg(spark, storage, plan.logs_bucket, item.tabla,
                                                     max(int(r.get("window", 7)) for r in deltas))
        qres = quality.evaluate(rules, quality.Ctx(rows_in, rows_out, rows_bad, m["cols"], m["unique"], hist_avg, hist_n,
                                                   drift, created))
        viol = quality.violations(qres)
        blocking = q.get("on_violation", "warn") == "fail"
        sev = lambda r: ("ERROR" if blocking else "WARN") if r["status"] == quality.VIOLATION else "INFO"  # noqa: E731
        res["metrics_rows"] = metrics.metric_rows(m, run_id=plan.run_id, particion=item.partition_key, tabla=item.tabla,
                                                  created_at=created)
        res["quality_rows"] = [{**r, "severity": sev(r), "run_id": plan.run_id, "particion": item.partition_key,
                                "tabla": item.tabla, "created_at": created, "fecha": created.date()} for r in qres]
        res["violations"] = viol
        res["quality_status"] = "VIOLATION" if viol else "OK"
        res.update(rows_in=rows_in, rows_out=rows_out, rows_rejected=rows_bad)

        if viol and blocking:
            if rows_bad:
                _write_rejects(persisted, item, plan, storage, colnames)
            res["quality_blocked"] = True
            raise QualityBlocked("; ".join(f"{v['rule']}{'(' + v['column'] + ')' if v['column'] else ''}={v['value']} (umbral {v['threshold']})"
                                           for v in viol))

        # ---- escritura ----
        good = valid.select(*colnames, *[b for b in by if b not in colnames])
        if cfg["target"].get("add_ingest_date"):
            good = good.withColumn("cg_ingest_date", F.current_timestamp())
        written = _write_good(good, item, by, storage)
        if rows_bad:
            _write_rejects(persisted, item, plan, storage, colnames)

        manifest = {"tabla": item.tabla, "particion": item.values, "partition_key": item.partition_key,
                    "run_id": plan.run_id, "fingerprint": item.fingerprint,
                    "files": item.files, "rows_in": rows_in, "rows_out": rows_out, "rows_rejected": rows_bad,
                    "quality": {"status": res["quality_status"], "violations": [v["rule"] for v in viol]},
                    "output_prefixes": [w["prefix"] for w in written], "drift": drift, "completed_at": _now()}
        text = json.dumps(manifest, ensure_ascii=False, indent=2)
        for w in written:                       # marcador por partición (contrato con anonimización)
            storage.put_text(item.target_bucket, f"{w['prefix']}/{SUCCESS_MARKER}", text)
        storage.put_text(plan.logs_bucket, _state_key(item), text)

        res.update(estado="SUCCEEDED", output_prefixes=[w["prefix"] for w in written], partitions_written=written)
    except Exception as e:  # aislamiento: un item no tumba al lote
        res.update(estado="FAILED", error=f"{type(e).__name__}: {e}"[:2000])
        if not isinstance(e, QualityBlocked):
            traceback.print_exc()
    finally:
        if persisted is not None:
            persisted.unpersist()
        try:
            storage.delete(plan.logs_bucket, _lock_key(item))
        except Exception:
            pass
        res["duration_s"] = round(time.time() - t0, 2)
    return res


def emit_event(item: Item, plan: Plan, res: dict, put_events) -> None:
    for w in res.get("partitions_written", []):
        put_events([{
            "Source": "cg3", "DetailType": "cg3.ingesta.completada",
            "Detail": json.dumps({"tabla": item.tabla, "particion": w["values"], "output_bucket": item.target_bucket,
                                  "output_prefix": w["prefix"], "rows_out": res["rows_out"], "run_id": plan.run_id}),
        }])


def _report(spark, plan: Plan, storage: Storage, results: list[dict], started: datetime, finished: datetime,
            duration: float, estado: str, ok: int) -> None:
    """Escribe runs, run_tables, ingesta_metrics y quality_results (una vez, desde el hilo principal)."""
    bq = plan.logs_bucket
    total_bytes = sum(r["bytes_in"] for r in results) or 0
    dpu = reporting.dpu_seconds(duration, plan.worker_type, plan.workers)
    rt = []
    for r in results:
        share = (r["bytes_in"] / total_bytes) if total_bytes else 1 / len(results)
        rin = r.get("rows_in")
        rt.append({"run_id": plan.run_id, "particion": r["partition_key"], "tags": plan.tags, "estado": r["estado"],
                   "rows_in": rin, "rows_out": r.get("rows_out"), "rows_rejected": r.get("rows_rejected"),
                   "rejected_pct": (r["rows_rejected"] / rin * 100) if rin else None, "files_in": r["files_in"],
                   "bytes_in": r["bytes_in"], "duration_s": r["duration_s"],
                   "dpu_seconds_prorrata": None if dpu is None else round(dpu * share, 1),
                   "cost_share_pct": round(share * 100, 2), "quality_status": r["quality_status"],
                   "error": r.get("error"), "created_at": finished, "tabla": r["tabla"], "fecha": finished.date()})
    runs = [{"run_id": plan.run_id, "job_name": plan.job_name, "tags": plan.tags, "env": plan.env,
             "modo": plan.mode or ("dedicada" if len(results) == 1 else "lote"), "tables_total": len(results),
             "tables_ok": ok, "tables_failed": len(results) - ok, "estado": estado, "bytes_in_total": total_bytes,
             "worker_type": plan.worker_type, "workers_max": plan.workers, "threads": min(plan.threads, len(results)),
             "duration_s": duration, "dpu_seconds": dpu, "started_at": started, "finished_at": finished,
             "error": "; ".join(f"{r['tabla']}: {r['error']}" for r in results if r.get("error"))[:1000] or None,
             "fecha": finished.date()}]
    mrows = [x for r in results for x in r["metrics_rows"]]
    qrows = [x for r in results for x in r["quality_rows"]]
    R = reporting
    R.write_table(spark, storage, bq, "ingesta_metrics", mrows, R.METRICS_SCHEMA, ["fecha"])
    R.write_table(spark, storage, bq, "quality_results", qrows, R.QUALITY_SCHEMA, ["fecha"])
    R.write_table(spark, storage, bq, "run_tables", rt, R.RUN_TABLES_SCHEMA, ["fecha"])
    R.write_table(spark, storage, bq, "runs", runs, R.RUNS_SCHEMA, ["fecha"])


def run_plan(spark: SparkSession, plan: Plan, storage: Storage, put_events=None, publish=None) -> dict:
    ops.configure(spark)
    t0 = time.time()
    started = datetime.now(timezone.utc)
    pool = max(1, min(plan.threads, len(plan.items)))

    def work(item: Item) -> dict:
        spark.sparkContext.setLocalProperty("spark.scheduler.pool", f"{item.tabla}")
        r = process_item(spark, item, plan, storage)
        if put_events and r["estado"] == "SUCCEEDED":
            try:
                emit_event(item, plan, r, put_events)
            except Exception as e:
                r["event_error"] = str(e)[:500]
        return r

    with ThreadPoolExecutor(max_workers=pool) as ex:
        results = list(ex.map(work, plan.items))

    ok = sum(r["estado"] == "SUCCEEDED" for r in results)
    estado = "SUCCEEDED" if ok == len(results) else ("FAILED" if ok == 0 else "PARTIAL")
    duration = round(time.time() - t0, 2)
    finished = datetime.now(timezone.utc)
    summary = {"run_id": plan.run_id, "job_name": plan.job_name, "tags": plan.tags, "estado": estado,
               "tables_total": len(results), "tables_ok": ok, "tables_failed": len(results) - ok,
               "threads": pool, "duration_s": duration}
    # métricas y alertas no deben tumbar el resultado de la ingesta
    try:
        _report(spark, plan, storage, results, started, finished, duration, estado, ok)
    except Exception as e:
        summary["report_error"] = f"{type(e).__name__}: {e}"[:500]
        traceback.print_exc()
    configs = {i.tabla: i.config for i in plan.items}
    summary["alert_errors"] = alerts.publish_all(alerts.build_alerts(plan, results, configs), plan.alerts_topic_arn, publish)
    for r in results:
        r.pop("metrics_rows", None)
        r.pop("quality_rows", None)
    summary["items"] = results
    storage.put_text(plan.logs_bucket, f"cg3/batches/{plan.run_id}/result.json",
                     json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return summary
