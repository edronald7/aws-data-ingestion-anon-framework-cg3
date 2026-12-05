"""Descubre particiones en el bucket input: agrupa archivos por carpeta de partición y calcula huella."""
from __future__ import annotations

import fnmatch
import hashlib
import re
from collections import defaultdict
from datetime import datetime, timedelta

from cg3.layout import layout_to_regex, parse_partition_values

from cg3planner.sizing import file_category

_FORMAT_CATS = {"csv": {"csv", "csv.gz"}, "txt": {"txt", "txt.gz"}, "parquet": {"parquet"}, "json": {"json", "json.gz"}}


def fingerprint(files: list[dict]) -> str:
    raw = "\n".join(f"{f['key']}|{f['size']}|{f['etag']}" for f in sorted(files, key=lambda f: f["key"]))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def partition_key_from_folder(folder: str) -> str:
    return re.sub(r"[^\w=.\-]+", "_", folder.strip("/")) or "root"


def _wanted(name: str, key: str, source: dict) -> bool:
    if name.startswith(("_", ".")):
        return False
    if source.get("include_glob") or source.get("exclude_glob"):
        inc = source.get("include_glob")
        if inc and not fnmatch.fnmatch(name, inc):
            return False
        exc = source.get("exclude_glob")
        return not (exc and fnmatch.fnmatch(name, exc))
    cats = set().union(*[_FORMAT_CATS.get(f, set()) for f in source.get("formats", [])])
    return file_category(key) in cats


def discover(store, bucket: str, cfg: dict, now: datetime) -> tuple[list[dict], dict]:
    """Devuelve (particiones, estadísticas). Cada partición: partition_key, values, files, ready, last_modified."""
    source = cfg["source"]
    prefix = source.get("prefix", "")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    rx = layout_to_regex(source["layout"])
    marker = source.get("ready_marker")
    quiet = timedelta(minutes=int(source.get("quiet_minutes", 15)))

    groups: dict[str, dict] = {}
    stats = defaultdict(int)
    for obj in store.list(bucket, prefix):
        key = obj["key"]
        if key.endswith("/"):
            continue
        rel = key[len(prefix):]
        m = rx.match(rel)
        if not m or m.end() >= len(rel):
            stats["fuera_de_layout"] += 1
            continue
        folder = m.group(0)
        name = key.rsplit("/", 1)[-1]
        g = groups.setdefault(folder, {"folder": folder, "rel": rel, "files": [], "marker": False, "last": None})
        if marker and name == marker:
            g["marker"] = True
            continue
        if not _wanted(name, key, source):
            stats["ignorados"] += 1
            continue
        g["files"].append({"key": key, "size": obj["size"], "etag": obj["etag"]})
        g["last"] = max(g["last"], obj["last_modified"]) if g["last"] else obj["last_modified"]

    parts = []
    for folder, g in groups.items():
        if not g["files"]:
            continue
        try:
            values = parse_partition_values(source["layout"], cfg.get("partitions", []), g["rel"])
        except ValueError:
            stats["valores_invalidos"] += 1
            continue
        ready = g["marker"] if marker else (now - g["last"] >= quiet)
        parts.append({"partition_key": partition_key_from_folder(folder), "values": values, "files": g["files"],
                      "ready": ready, "fingerprint": fingerprint(g["files"])})
    return parts, dict(stats)
