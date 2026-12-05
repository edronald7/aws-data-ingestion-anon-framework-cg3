"""Alerta SNS por configs de anonimización rechazadas por el trigger.

Una config inválida significa que esa anonimización NO corre y sus datos no llegan a `analytics`, sin que nada falle a la vista. El
reconcile se repite cada pocos minutos, así que se avisa solo cuando el CONJUNTO de errores cambia (y se vuelve a avisar si reaparece
tras haberse resuelto). Estado: `cg3/anon/config_errors.json` (solo una huella, nunca el texto).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

STATE_KEY = "cg3/anon/config_errors.json"
MAX_LISTED = 20


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def notify_config_errors(store, logs_bucket: str, errors: list[str], now: datetime, *, project: str, env: str,
                         topic_arn: str | None, publish) -> str:
    """Devuelve 'publicada', 'sin_cambios', 'limpiada', 'sin_destino' o 'error'. No lanza: una alerta nunca tumba al trigger."""
    try:
        current = store.get_text(logs_bucket, STATE_KEY)
        if not errors:
            if current:
                store.delete(logs_bucket, STATE_KEY)
                return "limpiada"
            return "sin_cambios"
        digest = hashlib.sha256("\n".join(sorted(errors)).encode()).hexdigest()
        if current and json.loads(current).get("hash") == digest:
            return "sin_cambios"
        if not topic_arn or publish is None:
            return "sin_destino"
        body = {"severidad": "WARN", "tipo": "config_rechazada", "project": project, "env": env, "cantidad": len(errors),
                "errores": errors[:MAX_LISTED], "mas": max(0, len(errors) - MAX_LISTED),
                "que_hacer": f"cg3 anon validate <config.yaml> --env {env}  /  cg3 anon status --env {env} --check"}
        publish(TopicArn=topic_arn, Subject=f"[CG3-ANON WARN] configs rechazadas ({len(errors)}): {project}/{env}"[:100],
                Message=json.dumps(body, ensure_ascii=False),
                MessageAttributes={k: {"DataType": "String", "StringValue": v} for k, v in
                                   (("severidad", "WARN"), ("tipo", "config_rechazada"), ("env", env))})
        store.put_text(logs_bucket, STATE_KEY, json.dumps({"hash": digest, "at": _iso(now), "count": len(errors)}))
        return "publicada"
    except Exception as e:
        print(json.dumps({"evento": "alerta_config_fallo", "error": type(e).__name__}))
        return "error"
