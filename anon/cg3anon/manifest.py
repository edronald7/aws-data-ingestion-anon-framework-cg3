"""Manifiesto por partición publicada (`_CG3_SUCCESS` en analytics). Describe QUÉ se hizo, nunca valores ni llaves."""
from __future__ import annotations

import base64
import json
from typing import Iterable

from cg3anon import TOOL
from cg3anon.plan import Item

MANIFEST_VERSION = 1


class SecretLeak(RuntimeError):
    """Material de llave encontrado en algo que iba a escribirse o registrarse. El mensaje no lo cita."""


def column_report(cfg: dict) -> list[dict]:
    """Una entrada por columna configurada: acción, salida y clasificación (sin valores)."""
    out = []
    for c in cfg["columns"]:
        e = {"name": c["name"], "action": c["action"], "classification": c.get("classification")}
        if c["action"] != "drop":
            e["output"] = c.get("as") or c["name"]
        if c["action"] == "hash":
            n = c.get("normalizer")
            e.update(domain=c["domain"], isolation=c.get("isolation", "project"),
                     normalizer=n if isinstance(n, (str, list)) else ("none" if n is None else (n["type"] if "type" in n else n)))
        out.append(e)
    return out


def build_manifest(item: Item, *, run_id: str, rows_in: int, rows_out: int, started_at: str, finished_at: str,
                   unlisted_dropped: list[str] | None = None, leak_findings: list[dict] | None = None) -> dict:
    cfg = item.config
    return {
        "manifest_version": MANIFEST_VERSION, "tool": TOOL, "nombre": item.nombre, "run_id": run_id,
        "particion": dict(item.values), "partition_key": item.partition_key,
        "origen": {"layer": item.layer, "prefix": item.source_prefix, "fingerprint": item.fingerprint},
        "config_version_id": item.config_version_id, "key_version": cfg["privacy"]["key_version"],
        "filas_entrada": rows_in, "filas_salida": rows_out, "inicio": started_at, "fin": finished_at,
        "columnas": column_report(cfg), "columnas_descartadas_no_listadas": sorted(unlisted_dropped or []),
        "leak_scan": {"modo": cfg.get("quality", {}).get("leak_scan", "warn"), "hallazgos": list(leak_findings or [])},
    }


def assert_no_secrets(obj, secrets: Iterable[bytes]) -> None:
    """Falla si el texto JSON de `obj` contiene alguna de las llaves (hex en minúsculas o mayúsculas, base64 estándar o URL).
    Se usa antes de escribir manifiestos, métricas y mensajes; el error no cita la llave."""
    text = json.dumps(obj, default=str, sort_keys=True)
    for s in secrets:
        s = bytes(s)
        forms = {s.hex(), s.hex().upper(), base64.b64encode(s).decode().rstrip("="), base64.urlsafe_b64encode(s).decode().rstrip("=")}
        if any(f and f in text for f in forms):
            raise SecretLeak("se detectó material de llave en datos que iban a escribirse o registrarse")
