"""Fixtures compartidas: config de ejemplo y plan válido."""
import copy
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
BUCKETS = {"staging": "acme-lake-staging-dev", "analytics": "acme-lake-analytics-dev", "logs_qa": "acme-lake-logs-qa-dev"}
ALL_BUCKETS = {**BUCKETS, "landing": "acme-lake-landing-dev"}


def example_config() -> dict:
    return copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))


def item_for(cfg: dict, periodo: str = "2025-06-01") -> dict:
    nombre = cfg["nombre"]
    parts = cfg["source"].get("partitions") or []
    values = {"periodo": periodo} if parts == ["periodo"] else {}
    sp = cfg["source"]["prefix"] + ("/periodo=" + periodo if values else "")
    marker = cfg["source"].get("marker") or "_CG3_SUCCESS"
    layer = cfg["source"]["layer"]
    return {"nombre": nombre, "partition_key": ("periodo=" + periodo) if values else "root", "values": values, "layer": layer,
            "source_bucket": ALL_BUCKETS[layer], "source_prefix": sp, "marker_key": None if marker == "none" else f"{sp}/{marker}",
            "fingerprint": "sha256:abc", "target_bucket": BUCKETS["analytics"],
            "target_prefix": (cfg.get("target", {}).get("prefix") or nombre) + ("/periodo=" + periodo if values else ""),
            "config": cfg, "config_version_id": "v1"}


def plan_dict(items=None, buckets=None) -> dict:
    cfg = example_config()
    return {"version": 1, "kind": "anon", "run_id": "ar_001", "env": "dev", "project": "acme-lake", "job_name": "cg3_anon_abcd1234",
            "tags": cfg["tags"], "logs_bucket": BUCKETS["logs_qa"], "buckets": dict(buckets or BUCKETS),
            "secret": {"name": "cg3/acme-lake/dev/anon-master"}, "items": items if items is not None else [item_for(cfg)]}


def dumps(d: dict) -> str:
    return json.dumps(d)


# ---------------------------------------------------------------- aislamiento para las pruebas con moto (como cli/tests/aws_guard.py)
_ISO = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_SHARED_CREDENTIALS_FILE": "/dev/null", "AWS_CONFIG_FILE": "/dev/null"}
_DROP = ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE")
_SAVED: dict = {}


def isolate_aws() -> None:
    """En `setUpModule`: sin perfiles ni credenciales reales mientras corre el módulo (si el mock fallara, AWS rechazaría las claves)."""
    for k in (*_ISO, *_DROP):
        _SAVED[k] = __import__("os").environ.get(k)
    env = __import__("os").environ
    for k in _DROP:
        env.pop(k, None)
    env.update(_ISO)


def restore_aws() -> None:
    env = __import__("os").environ
    for k, v in _SAVED.items():
        env.pop(k, None) if v is None else env.__setitem__(k, v)


def assert_moto() -> None:
    """En `setUp`: aborta si quien responde no es la cuenta ficticia de moto."""
    import boto3
    account = boto3.client("sts", region_name="us-east-1").get_caller_identity()["Account"]
    assert account == "123456789012", f"las pruebas deben correr contra moto, no contra la cuenta {account}"
