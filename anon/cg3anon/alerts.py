"""Alertas SNS de la anonimización. Describen QUÉ ocurrió (tabla, partición, columna, conteos), nunca valores ni llaves."""
from __future__ import annotations

import json
from typing import Callable


def _msg(sev: str, tipo: str, item: dict, plan, extra: dict) -> dict:
    body = {"severidad": sev, "tipo": tipo, "nombre": item["nombre"], "particion": item["partition_key"], "run_id": plan.run_id,
            "job": plan.job_name, "env": plan.env, "tags": plan.tags, **extra,
            "detalle_athena": f"SELECT * FROM {plan.metrics_db or 'cg3_anon_metrics'}.anon_partitions WHERE run_id='{plan.run_id}' "
                              f"AND nombre='{item['nombre']}'"}
    return {"Subject": f"[CG3-ANON {sev}] {tipo}: {item['nombre']} ({plan.env})"[:100],
            "Message": json.dumps(body, ensure_ascii=False, default=str),
            "MessageAttributes": {k: {"DataType": "String", "StringValue": v} for k, v in
                                  (("severidad", sev), ("tipo", tipo), ("nombre", item["nombre"]), ("env", plan.env))}}


def build_alerts(plan, results: list[dict], configs: dict[str, dict]) -> list[dict]:
    out = []
    for it in results:
        cfg_alerts = configs.get(it["nombre"], {}).get("alerts", {})
        on_fail, on_rule = cfg_alerts.get("on_failure", True), cfg_alerts.get("on_rule_violation", True)
        if it["estado"] == "FAILED" and on_fail:
            out.append(_msg("ERROR", "item_failed", it, plan, {"error": it.get("error"), "violaciones": it.get("violations", [])}))
        if it["estado"] == "SUCCEEDED" and on_rule:
            if it.get("unlisted"):
                out.append(_msg("WARN", "unlisted_columns", it, plan, {"columnas_descartadas": it["unlisted"]}))
            if it.get("findings"):
                out.append(_msg("WARN", "leak_scan", it, plan, {"hallazgos": it["findings"]}))
    return out


def publish_all(alerts: list[dict], topic_arn: str | None, publish: Callable | None) -> list[str]:
    """Envía las alertas; devuelve errores (un fallo de SNS no debe tumbar el job)."""
    errors = []
    if not topic_arn or publish is None:
        return errors
    for a in alerts:
        try:
            publish(TopicArn=topic_arn, **a)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}"[:300])
    return errors
