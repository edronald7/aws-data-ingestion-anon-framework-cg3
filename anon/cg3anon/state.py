"""Estado de la anonimización en logs-qa (`cg3/anon/…`): claves, huella de lo ya hecho, intentos con backoff y locks.

Solo biblioteca estándar. Lo escribe el job (estado de éxito) y la Lambda de trigger (intentos y locks); es un contrato propio, no
se mezcla con el de la ingesta (`cg3/state`, `cg3/locks`). Misma semántica que el Planner de la ingesta.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def state_key(nombre: str, pk: str) -> str:
    return f"cg3/anon/state/{nombre}/{pk}.json"


def lock_key(nombre: str, pk: str) -> str:
    return f"cg3/anon/locks/{nombre}/{pk}.lock"


def attempts_key(nombre: str, pk: str) -> str:
    return f"cg3/anon/attempts/{nombre}/{pk}.json"


def batch_key(run_id: str, name: str) -> str:
    return f"cg3/anon/batches/{run_id}/{name}"


def _load(store, bucket, key):
    t = store.get_text(bucket, key)
    if not t:
        return None
    try:
        return json.loads(t)
    except ValueError:
        return None


def load_state(store, bucket: str, nombre: str, pk: str) -> dict | None:
    return _load(store, bucket, state_key(nombre, pk))


def is_done(st: dict | None, fingerprint: str, config_version_id: str, key_version: int) -> bool:
    """La partición ya se anonimizó con ESTA huella de origen, esta versión de config y esta versión de llave."""
    return bool(st) and (st.get("estado") == "SUCCEEDED" and st.get("fingerprint") == fingerprint
                         and st.get("config_version_id") == config_version_id and st.get("key_version") == key_version)


# ---- intentos / backoff ----
def attempts_block(store, bucket, nombre, pk, fp, now, retry: dict) -> str | None:
    """Motivo por el que la partición no debe reintentarse todavía (o None)."""
    d = _load(store, bucket, attempts_key(nombre, pk))
    if not d or d.get("fingerprint") != fp:
        return None                                   # sin intentos previos o el origen cambió
    if d["attempts"] >= int(retry["max_attempts"]):
        return "max_intentos"
    if now - _parse(d["last_attempt"]) < timedelta(minutes=int(retry["backoff_minutes"])):
        return "espera_reintento"
    return None


def record_attempt(store, bucket, nombre, pk, fp, now) -> int:
    d = _load(store, bucket, attempts_key(nombre, pk))
    n = d["attempts"] + 1 if d and d.get("fingerprint") == fp else 1
    store.put_text(bucket, attempts_key(nombre, pk), json.dumps({"fingerprint": fp, "attempts": n, "last_attempt": _iso(now)}))
    return n


def clear_attempts(store, bucket, nombre, pk) -> None:
    store.delete(bucket, attempts_key(nombre, pk))


# ---- locks ----
def acquire_lock(store, bucket, nombre, pk, run_id, now, timeout_min: int, margin_min: int) -> bool:
    key = lock_key(nombre, pk)
    body = json.dumps({"run_id": run_id, "created_at": _iso(now)})
    if store.put_if_absent(bucket, key, body):
        return True
    cur = _load(store, bucket, key)
    if cur and now - _parse(cur["created_at"]) <= timedelta(minutes=timeout_min + margin_min):
        return False                                  # lock vigente
    store.delete(bucket, key)                         # lock vencido (job caído)
    return store.put_if_absent(bucket, key, body)


def release_lock(store, bucket, nombre, pk) -> None:
    store.delete(bucket, lock_key(nombre, pk))
