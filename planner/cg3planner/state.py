"""Estado en logs-qa: manifiestos (los escribe el job), locks, intentos y última ejecución por tabla."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _load(store, bucket, key):
    t = store.get_text(bucket, key)
    return json.loads(t) if t else None


def manifest(store, bucket, tabla, pk):
    return _load(store, bucket, f"cg3/state/{tabla}/{pk}.json")


def get_last_launch(store, bucket, tabla) -> datetime | None:
    d = _load(store, bucket, f"cg3/state/{tabla}/_last_launch.json")
    return _parse(d["at"]) if d else None


def set_last_launch(store, bucket, tabla, now) -> None:
    store.put_text(bucket, f"cg3/state/{tabla}/_last_launch.json", json.dumps({"at": _iso(now)}))


# ---- bandera de reintento: mantiene abierta la tabla fuera de su ventana mientras haya algo por reintentar ----
def _retry_key(tabla):
    return f"cg3/state/{tabla}/_retry.json"


def retry_flag_exists(store, bucket, tabla) -> bool:
    return store.get_text(bucket, _retry_key(tabla)) is not None


def set_retry_flag(store, bucket, tabla, now) -> None:
    store.put_text(bucket, _retry_key(tabla), json.dumps({"at": _iso(now)}))


def clear_retry_flag(store, bucket, tabla) -> None:
    store.delete(bucket, _retry_key(tabla))


# ---- intentos / backoff ----
def _att_key(tabla, pk):
    return f"cg3/state/{tabla}/_attempts/{pk}.json"


def attempts_block(store, bucket, tabla, pk, fp, now, retry: dict) -> str | None:
    """Devuelve un motivo si la partición no debe reintentarse todavía."""
    d = _load(store, bucket, _att_key(tabla, pk))
    if not d or d.get("fingerprint") != fp:
        return None                                   # sin intentos previos o archivos cambiados
    if d["attempts"] >= int(retry["max_attempts"]):
        return "max_intentos"
    if now - _parse(d["last_attempt"]) < timedelta(minutes=int(retry["backoff_minutes"])):
        return "espera_reintento"
    return None


def record_attempt(store, bucket, tabla, pk, fp, now) -> int:
    d = _load(store, bucket, _att_key(tabla, pk))
    n = d["attempts"] + 1 if d and d.get("fingerprint") == fp else 1
    store.put_text(bucket, _att_key(tabla, pk), json.dumps({"fingerprint": fp, "attempts": n, "last_attempt": _iso(now)}))
    return n


def clear_attempts(store, bucket, tabla, pk) -> None:
    store.delete(bucket, _att_key(tabla, pk))


# ---- locks ----
def _lock_key(tabla, pk):
    return f"cg3/locks/{tabla}/{pk}.lock"


def acquire_lock(store, bucket, tabla, pk, run_id, now, timeout_min: int, margin_min: int) -> bool:
    key = _lock_key(tabla, pk)
    body = json.dumps({"run_id": run_id, "created_at": _iso(now)})
    if store.put_if_absent(bucket, key, body):
        return True
    cur = _load(store, bucket, key)
    if cur and now - _parse(cur["created_at"]) <= timedelta(minutes=timeout_min + margin_min):
        return False                                  # lock vigente
    store.delete(bucket, key)                         # lock vencido (job caído)
    return store.put_if_absent(bucket, key, body)


def release_lock(store, bucket, tabla, pk) -> None:
    store.delete(bucket, _lock_key(tabla, pk))
