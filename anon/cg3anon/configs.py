"""Lee y VALIDA las configs de anonimización de `artifacts` (`cg3/config/anonimizaciones/<nombre>/config.yaml`).

Una config inválida, de otra capa no habilitada, con tags pendientes o con destino solapado con otra MÁS ANTIGUA se rechaza (no se
ejecuta) y se informa en `errors`; las demás siguen. La validación estructural es la del job (`plan.check_config`): el trigger no
puede emitir un plan que el job vaya a rechazar.
"""
from __future__ import annotations

import yaml
from cg3.buckets import substitute_vars
from cg3.tags import PLACEHOLDER, REQUIRED_TAGS

from cg3anon.plan import PlanError, check_config, prefixes_overlap, target_root

CONFIG_PREFIX = "cg3/config/anonimizaciones/"
MAX_CONFIG_BYTES = 256 * 1024         # una config legítima pesa unos KB: más es un error o un intento de agotar la memoria de la Lambda
SETTINGS_KEY = CONFIG_PREFIX + "_settings.yaml"
DEFAULT_SETTINGS = {
    "retry": {"max_attempts": 3, "backoff_minutes": 30},
    "batching": {"max_partitions_per_run": 25, "max_runs_per_cycle": 20, "max_runs_per_tag_group": 3, "threads_per_run": 4},
    "lock": {"stale_margin_minutes": 10},
    "compute": {"worker_type": "G.1X", "max_workers": 4, "timeout_min": 120},
}


def load_settings(store, bucket: str) -> dict:
    """Valores por defecto + (opcional) `cg3/config/anonimizaciones/_settings.yaml`, mezclados por sección."""
    out = {k: dict(v) for k, v in DEFAULT_SETTINGS.items()}
    text = store.get_text(bucket, SETTINGS_KEY)
    if text:
        user = yaml.safe_load(text) or {}
        for sec, vals in user.items():
            if sec in out and isinstance(vals, dict):
                out[sec].update(vals)
    return out


def _tag_problems(tags) -> list[str]:
    if not isinstance(tags, dict) or not all(isinstance(v, str) and v for v in tags.values()):
        return ["tags: objeto con valores de texto no vacíos"]
    out = []
    missing = [k for k in REQUIRED_TAGS if k not in tags]
    if missing:
        out.append(f"tags: faltan {missing}")
    pending = [k for k, v in tags.items() if v == PLACEHOLDER]
    if pending:
        out.append(f"tags: valores pendientes ({PLACEHOLDER}) en {pending}")
    return out


def load_configs(store, bucket: str, project: str, env: str, enabled_layers) -> tuple[list[dict], list[str]]:
    """Devuelve ([{cfg, version, modified}], errores)."""
    found, errors = [], []
    for obj in store.list(bucket, CONFIG_PREFIX):
        parts = obj["key"].split("/")
        if len(parts) != 5 or parts[-1] != "config.yaml":             # cg3/config/anonimizaciones/<nombre>/config.yaml
            continue
        if obj.get("size", 0) > MAX_CONFIG_BYTES:
            errors.append(f"{obj['key']}: la config pesa {obj['size']} bytes (máximo {MAX_CONFIG_BYTES})")
            continue
        try:
            got = store.get_text_versioned(bucket, obj["key"])
            cfg = yaml.safe_load(substitute_vars(got[0], project, env))
            check_config(cfg)
            problems = _tag_problems(cfg.get("tags"))
            if cfg["nombre"] != parts[3]:
                problems.append(f"nombre '{cfg['nombre']}' distinto de la carpeta '{parts[3]}'")
            if cfg["source"]["layer"] not in enabled_layers:
                problems.append(f"la capa '{cfg['source']['layer']}' no está habilitada en esta instalación ({sorted(enabled_layers)})")
            if problems:
                errors.append(f"{obj['key']}: " + "; ".join(problems))
                continue
            if cfg.get("enabled", True) is False:
                continue
            found.append({"cfg": cfg, "version": got[1], "modified": obj["last_modified"].timestamp()})
        except PlanError as e:
            errors.append(f"{obj['key']}: {e}")
        except Exception as e:
            errors.append(f"{obj['key']}: {type(e).__name__}")        # sin texto del error: podría citar contenido de la config
    claimed: list[tuple[str, str]] = []
    tables: dict[str, str] = {}
    keep = []
    for e in sorted(found, key=lambda e: (e["modified"], e["cfg"]["nombre"])):          # gana la más antigua
        n, tp = e["cfg"]["nombre"], target_root(e["cfg"])
        table = e["cfg"]["target"]["catalog"]["table"]
        owner = next((t for t, q in claimed if prefixes_overlap(tp, q)), None)
        if owner:
            errors.append(f"{CONFIG_PREFIX}{n}/config.yaml: target.prefix '{tp}' se solapa con el de '{owner}' (más antigua)")
        elif table in tables:         # dos configs con la misma tabla compartirían subllave (isolation=table) y la tabla de Athena
            errors.append(f"{CONFIG_PREFIX}{n}/config.yaml: la tabla '{table}' ya la usa '{tables[table]}' (más antigua)")
        else:
            claimed.append((n, tp))
            tables[table] = n
            keep.append(e)
    return keep, errors
