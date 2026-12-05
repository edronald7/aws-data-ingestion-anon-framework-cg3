"""Descubrimiento de particiones listas en `landing` o `staging`, SIN leer datos: lista carpetas Hive (`k=v`) y mira el marcador.

La huella de origen es la del marcador (clave, tamaño, ETag y fecha): si el productor reescribe el marcador al reprocesar, la huella
cambia y la anonimización se repite. Sin marcador (`marker: none`) se usa la huella de los archivos y `quiet_minutes` sin cambios.
"""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from cg3anon.plan import _VALUE_RE, marker_name, partition_dir, partition_key_from_folder, source_root

_FILE_IGNORED = ("_", ".")


def _sha(raw: str) -> str:
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def marker_fingerprint(meta: dict) -> str:
    return _sha(f"{meta['key']}|{meta['size']}|{meta['etag']}|{meta['last_modified'].isoformat()}")


def files_fingerprint(files: list[dict]) -> str:
    return _sha("\n".join(f"{f['key']}|{f['size']}|{f['etag']}" for f in sorted(files, key=lambda f: f["key"])))


def list_partitions(store, bucket: str, cfg: dict) -> list[dict]:
    """[{values, prefix}] con una consulta de carpetas por nivel de partición (sin listar archivos de datos)."""
    root = source_root(cfg)
    names = list(cfg["source"].get("partitions") or [])
    level = [({}, root + "/")]
    for name in names:
        nxt = []
        for values, pref in level:
            for cp in store.list_prefixes(bucket, pref):
                seg = cp[len(pref):].strip("/")
                k, _, v = seg.partition("=")
                if k == name and _VALUE_RE.fullmatch(v):
                    nxt.append(({**values, name: v}, cp))
        level = nxt
    return [{"values": v, "prefix": p.strip("/")} for v, p in level]


def partition_from_marker_key(cfg: dict, key: str) -> dict | None:
    """Partición a la que corresponde la clave de un marcador (evento de S3), o None si no es de esta anonimización."""
    mk = marker_name(cfg)
    root = source_root(cfg)
    if mk is None or not key.startswith(root + "/") or key.rsplit("/", 1)[-1] != mk:
        return None
    segs = key[len(root) + 1:].split("/")[:-1]
    names = list(cfg["source"].get("partitions") or [])
    if len(segs) != len(names):
        return None
    values = {}
    for name, seg in zip(names, segs):
        k, _, v = seg.partition("=")
        if k != name or not _VALUE_RE.fullmatch(v):
            return None
        values[name] = v
    return {"values": values, "prefix": "/".join([root, *segs])}


def inspect(store, bucket: str, cfg: dict, part: dict, now: datetime, force: bool = False) -> dict:
    """Completa la partición: pk, clave del marcador, huella y si está lista."""
    prefix, values = part["prefix"], part["values"]
    mk = marker_name(cfg)
    out = {"values": values, "prefix": prefix, "partition_key": partition_key_from_folder(
        partition_dir(list(cfg["source"].get("partitions") or []), values)), "marker_key": None, "fingerprint": "", "ready": False}
    if mk:
        meta = store.head(bucket, f"{prefix}/{mk}")
        if meta:
            out.update(marker_key=meta["key"], fingerprint=marker_fingerprint(meta), ready=True)
        return out
    files = [f for f in store.list(bucket, prefix + "/") if not f["key"].rsplit("/", 1)[-1].startswith(_FILE_IGNORED)]
    if not files:
        return out
    quiet = int(cfg["source"].get("quiet_minutes", 15))
    quiet_ok = now - max(f["last_modified"] for f in files) >= timedelta(minutes=quiet)
    out.update(fingerprint=files_fingerprint(files), ready=quiet_ok or force)
    return out


def inspect_all(store, bucket: str, cfg: dict, parts: list[dict], now: datetime, force: bool = False, workers: int = 16) -> list[dict]:
    if not parts:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(parts)))) as ex:
        return list(ex.map(lambda p: inspect(store, bucket, cfg, p, now, force), parts))

