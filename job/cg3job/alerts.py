"""Construcción y envío de alertas SNS (el cliente se inyecta; sin SNS no se envía nada)."""
from __future__ import annotations

import json
from typing import Callable


def _msg(sev: str, tipo: str, item: dict, plan, extra: dict) -> dict:
    body = {"severidad": sev, "tipo": tipo, "tabla": item["tabla"], "particion": item["partition_key"],
            "run_id": plan.run_id, "job": plan.job_name, "env": plan.env, "tags": plan.tags, **extra,
            "detalle_athena": f"SELECT * FROM {plan.metrics_db or 'cg3_metrics'}.ingesta_metrics WHERE run_id='{plan.run_id}' "
                              f"AND tabla='{item['tabla']}'"}
    return {"Subject": f"[CG3 {sev}] {tipo}: {item['tabla']} ({plan.env})"[:100], "Message": json.dumps(body, ensure_ascii=False, default=str),
            "MessageAttributes": {k: {"DataType": "String", "StringValue": v} for k, v in
                                  (("severidad", sev), ("tipo", tipo), ("tabla", item["tabla"]), ("env", plan.env))}}


def build_alerts(plan, results: list[dict], configs: dict[str, dict]) -> list[dict]:
    out = []
    for it in results:
        cfg_alerts = configs.get(it["tabla"], {}).get("alerts", {})
        on_fail = cfg_alerts.get("on_failure", True)
        on_rule = cfg_alerts.get("on_rule_violation", True)
        viol = it.get("violations", [])
        if it["estado"] == "FAILED" and on_fail:
            tipo = "quality_rule" if it.get("quality_blocked") else "item_failed"
            out.append(_msg("ERROR", tipo, it, plan, {"error": it.get("error"), "violaciones": viol}))
        elif viol and on_rule:
            out.append(_msg("WARN", "quality_rule", it, plan, {"violaciones": viol}))
        if it["estado"] == "SUCCEEDED" and on_rule and it.get("drift_extra"):
            out.append(_msg("WARN", "schema_drift", it, plan, {"columnas_nuevas": it["drift_extra"]}))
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
