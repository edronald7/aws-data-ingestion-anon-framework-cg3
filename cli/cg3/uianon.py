"""API de la UI de anonimización (`cg3 ui anon`, docs/13 §9): funciones sin HTTP para poder probarlas directamente.

Reglas: ninguna respuesta contiene material de llave (no existe en el cliente: los secretos los lee solo el rol del job); las muestras
subidas viven en memoria y nunca se guardan ni se envían a AWS; todo lo que escribe en AWS exige `confirm` (y, para las llaves, escribir el
nombre del proyecto).
"""
from __future__ import annotations

import csv
import difflib
import io
import multiprocessing
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from cg3 import anon_aws
from cg3 import anonconfig as ac
from cg3 import anonlocal as L
from cg3 import uiapi
from cg3.anonddl import analytics_ddl
from cg3.anonsuggest import suggest
from cg3.buckets import check_tabla
from cg3.infer import analyze_bytes

CONFIG_PREFIX = anon_aws.CONFIG_PREFIX
MAX_PREVIEW_ROWS = 50
MAX_CONFIG_BYTES = 256 * 1024                   # el mismo tope que aplica el trigger a cada config (anon/cg3anon/configs.py)
MAX_CELL_CHARS = 512                            # valores de una muestra en la vista previa
PREVIEW_TIMEOUT = 10                            # segundos para la vista previa con expresiones regulares (retroceso catastrófico)


def confirmed(req: dict) -> bool:
    """Solo un `true` JSON confirma (la cadena "false" o un 1 no)."""
    return req.get("confirm") is True


def _yaml_obj(text: str, names) -> tuple[dict, list[str]]:
    """Como `uiapi.yaml_to_obj`, pero sin alias de YAML: con ellos 300 bytes se expanden a gigas al serializar la respuesta."""
    if len(text.encode("utf-8", "replace")) > MAX_CONFIG_BYTES:
        raise ValueError(f"la config supera {MAX_CONFIG_BYTES // 1024} KB")
    try:
        if any(isinstance(e, yaml.AliasEvent) for e in yaml.parse(text, Loader=yaml.SafeLoader)):
            raise ValueError("el YAML no puede usar alias (&ancla / *alias)")
    except yaml.YAMLError:
        pass                                            # un YAML ilegible lo informa yaml_to_obj con su mensaje
    return uiapi.yaml_to_obj(text, names)


# ---------------------------------------------------------------- locales (sin AWS)
def parse_yaml(text: str, names) -> dict:
    cfg, notes = _yaml_obj(text, names)
    errs, warns = ac.validate(cfg)
    return {"config": cfg, "errors": errs, "warnings": warns, "notes": notes}


def validate(text: str, names) -> dict:
    r = parse_yaml(text, names)
    return {"errors": r["errors"], "warnings": r["warnings"], "text": "" if r["errors"] else "config válida"}


def suggest_columns(columns: list[dict]) -> dict:
    """Regla sugerida por nombre para cada columna `{name, type}` (marcada como sugerencia: la persona la revisa)."""
    out = []
    for c in columns or []:
        sug = suggest(str(c.get("name", "")), c.get("type"))
        e = {"name": c.get("name"), "type": c.get("type"), "action": (sug or {}).get("action", "keep"), "sugerida": bool(sug)}
        for k in ("domain", "normalizer", "classification"):
            if sug and k in sug:
                e[k] = sug[k]
        out.append(e)
    return {"columns": out}


def columns_from_sample(req: dict) -> dict:
    """Columnas (nombre y tipo) de una muestra subida, para empezar una config. La muestra no se guarda."""
    raw, truncated = uiapi.decode_sample(req.get("data", ""), req.get("filename", ""), bool(req.get("truncated")))
    header = req.get("header") if isinstance(req.get("header"), bool) else None          # None = detectar
    res = analyze_bytes(raw, header=header)
    if header is None and res["format"]["header"] and any(_looks_like_data(n) for n in res["header_names"]):
        # Una muestra sin cabecera cuya primera fila es solo texto se tomaría como cabecera: los valores (datos personales) terminarían
        # como nombres de columna, en la config, el catálogo y el borrador del navegador. Se pide decidir; el mensaje no repite valores.
        return {"error": "La primera fila de la muestra parece contener datos (valores, no nombres de columna). Indique si la muestra "
                         "tiene cabecera.", "code": "cabecera_dudosa"}
    cols = [{"name": c["name"], "type": c["type"]} for c in res["columns"]]
    return {"columns": cols, "warnings": res["warnings"], "truncated": truncated, "header": res["format"]["header"], **suggest_columns(cols)}


_DATA_LIKE = re.compile(r"@|\d{5,}|\s|^.{41,}$")


def _looks_like_data(name: str) -> bool:
    """Un nombre de columna razonable es corto y sin espacios, arrobas ni números largos."""
    return bool(_DATA_LIKE.search(name.strip()))


def _sample_rows(raw: bytes, n: int) -> list[dict]:
    res = analyze_bytes(raw)
    fmt = res["format"]
    text = raw.lstrip(b"\xef\xbb\xbf").decode(fmt["encoding"], errors="replace")
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=fmt["separator"]) if r]
    data = rows[1:] if fmt["header"] else rows
    clean = [c["name"] for c in res["columns"]]
    src = [c.get("source_name") or c["name"] for c in res["columns"]]
    return [{**dict(zip(src, r)), **dict(zip(clean, r))} for r in data[:n]]


def _has_regex(cfg: dict) -> bool:
    from cg3.anonlib import core
    has = core()[0].has_regex
    return any(has(c.get("normalizer")) for c in cfg.get("columns", []))


def _preview_child(conn, cfg: dict, rows: list[dict]) -> None:
    try:
        conn.send(("ok", L.preview(cfg, rows)))
    except Exception as e:                              # noqa: BLE001 - se informa al proceso padre
        conn.send(("error", f"{type(e).__name__}: {e}"))
    finally:
        conn.close()


def _isolated(child_fn, *args) -> dict:
    """Ejecuta `child_fn(conn, *args)` en un proceso aparte con tiempo máximo (ver `_preview_isolated`)."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=child_fn, args=(child, *args), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(PREVIEW_TIMEOUT):
            raise ValueError(f"La vista previa tardó más de {PREVIEW_TIMEOUT} s: una expresión regular de un normalizador tiene retroceso "
                             "excesivo (p. ej. grupos con cuantificadores anidados). Simplifíquela.")
        kind, payload = parent.recv()
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join(5)
        parent.close()
    if kind == "error":
        raise ValueError(payload)
    return payload


def _preview_isolated(cfg: dict, rows: list[dict]) -> dict:
    """Las expresiones regulares de los normalizadores se evalúan con `re` de Python: una con retroceso catastrófico (`(a+)+$`) bloquearía
    todo el servidor local (retiene el GIL). Se ejecutan en un proceso aparte con tiempo máximo."""
    return _isolated(_preview_child, cfg, rows)


def _try_child(conn, specs: list, values: list) -> None:
    try:
        from cg3.anonlib import core
        ref = core()[0]
        conn.send(("ok", [[ref.normalize(v, sp) for sp in specs] for v in values]))
    except Exception as e:                              # noqa: BLE001 - se informa al proceso padre
        conn.send(("error", f"{type(e).__name__}: {e}"))
    finally:
        conn.close()


MAX_TRY_VALUES = 20
MAX_TRY_SPECS = 2


def try_normalizers(req: dict) -> dict:
    """Prueba hasta 2 normalizadores (p. ej. el desplegado y el editado) con valores escritos a mano: devuelve el valor normalizado de cada uno
    (nulo = no se hashea). No calcula tokens ni lee datos: solo el texto que la persona escribe, en memoria."""
    from cg3.anonlib import core
    ref = core()[0]
    specs, values = req.get("normalizers"), req.get("values")
    if not isinstance(specs, list) or not 1 <= len(specs) <= MAX_TRY_SPECS or not isinstance(values, list) or not 1 <= len(values) <= MAX_TRY_VALUES:
        raise ValueError(f"indique de 1 a {MAX_TRY_SPECS} normalizadores y de 1 a {MAX_TRY_VALUES} valores")
    values = [v[:MAX_CELL_CHARS] if isinstance(v, str) else None for v in values]
    from cg3 import anontemplates
    try:
        specs = [anontemplates.resolve_spec(sp) for sp in specs]            # {template, version} → sus pasos
    except ValueError as e:
        return {"errors": [str(e)]}
    for i, sp in enumerate(specs):
        try:
            if isinstance(sp, list):
                ref.parse_steps(sp)
            else:
                ref.spec_type(sp)
        except ValueError as e:
            return {"errors": [f"normalizador {i + 1}: {e}"]}
    rows = _isolated(_try_child, specs, values) if any(ref.has_regex(sp) for sp in specs) else [[ref.normalize(v, sp) for sp in specs] for v in values]
    return {"errors": [], "valores": values, "resultados": rows}


def preview(text: str, names, req: dict) -> dict:
    """Aplica las reglas con una llave de DEMOSTRACIÓN (aleatoria, solo en memoria). Datos sintéticos, o una muestra subida (en memoria)."""
    parsed = parse_yaml(text, names)
    if parsed["errors"]:
        return {"errors": parsed["errors"], "warnings": parsed["warnings"]}
    from cg3 import anontemplates
    cfg = anontemplates.expand(parsed["config"])
    n = max(1, min(int(req.get("rows") or 6), MAX_PREVIEW_ROWS))
    if req.get("data"):
        raw, _ = uiapi.decode_sample(req["data"], req.get("filename", ""), bool(req.get("truncated")))
        rows, origen = _sample_rows(raw, n), "muestra"
    else:
        rows, origen = L.synthetic_rows(cfg, n), "sintetico"
    rows = [{k: (v[:MAX_CELL_CHARS] if isinstance(v, str) else v) for k, v in r.items()} for r in rows]
    res = _preview_isolated(cfg, rows) if _has_regex(cfg) else L.preview(cfg, rows)
    parts = set(cfg["source"].get("partitions") or [])
    cols = [c for c in cfg["columns"] if c["name"] not in parts]
    return {"errors": [], "warnings": parsed["warnings"], "origen": origen, "demo_key": True,
            "entrada": [{c["name"]: r.get(c["name"]) for c in cols} for r in rows],
            "salida": res["rows"], "columnas_salida": [c.get("as") or c["name"] for c in cols if c["action"] != "drop"],
            "descartadas": [c["name"] for c in cols if c["action"] == "drop"], "tokens_unidos": res["joined_tokens"]}


def templates() -> dict:
    """Catálogo de plantillas para el selector de la UI (solo lectura)."""
    from cg3 import anontemplates
    return {"plantillas": anontemplates.listing()}


def plan(text: str, names) -> dict:
    parsed = parse_yaml(text, names)
    if parsed["errors"]:
        return {"errors": parsed["errors"], "warnings": parsed["warnings"]}
    cfg = parsed["config"]
    try:
        ddl = analytics_ddl(cfg, names)
        ddl_error = None
    except ValueError as e:
        ddl, ddl_error = None, str(e)
    return {"errors": [], "warnings": parsed["warnings"], "text": L.plan_text(cfg, names), "ddl": ddl, "ddl_error": ddl_error}


# ---------------------------------------------------------------- con AWS (la puerta de instalación ya se comprobó)
def _get_text(s3, bucket: str, key: str) -> str | None:
    from botocore.exceptions import ClientError
    try:
        r = s3.get_object(Bucket=bucket, Key=key)
        if r.get("ContentLength", 0) > MAX_CONFIG_BYTES:
            raise ValueError(f"s3://{bucket}/{key} supera {MAX_CONFIG_BYTES // 1024} KB: no es una config válida")
        return r["Body"].read(MAX_CONFIG_BYTES + 1).decode("utf-8")
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise


def _strs(v, limit: int = 20) -> list[str]:
    return [str(x)[:80] for x in v[:limit]] if isinstance(v, list) else []


def _summary(cfg: dict) -> dict:
    """Resumen para la lista. Los tipos se fuerzan: la config viene de S3 y no está validada."""
    cols = [c for c in (cfg.get("columns") if isinstance(cfg.get("columns"), list) else []) if isinstance(c, dict)]
    for k in ("source", "target", "privacy", "tags"):
        if not isinstance(cfg.get(k), dict):
            cfg[k] = {}
    if not isinstance(cfg["target"].get("catalog"), dict):
        cfg["target"]["catalog"] = {}
    acts: dict[str, int] = {}
    for c in cols:
        a = str(c.get("action", "?"))[:20]
        acts[a] = acts.get(a, 0) + 1
    return {"layer": str((cfg.get("source") or {}).get("layer") or "")[:20], "prefix": str((cfg.get("source") or {}).get("prefix") or "")[:200],
            "partitions": _strs((cfg.get("source") or {}).get("partitions")), "key_version": (cfg.get("privacy") or {}).get("key_version") if isinstance((cfg.get("privacy") or {}).get("key_version"), int) else None,
            "require_classification": bool((cfg.get("privacy") or {}).get("require_classification")), "columnas": len(cols), "acciones": acts,
            "tags": {str(k)[:40]: str(v)[:80] for k, v in list(cfg["tags"].items())[:12]}, "enabled": cfg.get("enabled", True) is not False,
            "tabla": str(cfg["target"]["catalog"].get("table") or "")[:80] or None}


def list_anon(s3, names, detail_limit: int = 300, workers: int = 8) -> dict:
    """Anonimizaciones con config en S3 y su estado (hechas, reintentando, detenidas, en curso)."""
    bucket = names.bucket("artifacts")
    items: dict[str, dict] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=CONFIG_PREFIX):
        for o in page.get("Contents", []):
            parts = o["Key"].split("/")
            if len(parts) == 5 and parts[-1] == "config.yaml":
                try:
                    items[check_tabla(parts[3])] = {"nombre": parts[3], "modificado": o["LastModified"].isoformat(), "bytes": o["Size"]}
                except ValueError:
                    continue

    def read(nombre: str):
        try:
            cfg, _ = _yaml_obj(_get_text(s3, bucket, anon_aws.config_key(nombre)) or "", names)
            return nombre, _summary(cfg)
        except Exception:                                            # noqa: BLE001 - una config ilegible no rompe la lista
            return nombre, {"ilegible": True}
    detail = len(items) <= detail_limit
    if detail and items:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for nombre, info in pool.map(read, sorted(items)):
                items[nombre].update(info)
    for st in anon_aws.status_data(s3, names):
        if st["nombre"] in items:
            items[st["nombre"]].update(particiones=st["particiones"], ultimo=st["ultimo"], en_curso=len(st["en_curso"]),
                                       reintentando=len(st["reintentando"]), detenidas=len(st["detenidas"]))
    return {"anonimizaciones": [items[k] for k in sorted(items)], "detalle": detail}


def load(s3, names, nombre: str) -> dict:
    nombre = check_tabla(nombre)
    body = _get_text(s3, names.bucket("artifacts"), anon_aws.config_key(nombre))
    if body is None:
        return {"error": f"No hay una anonimización desplegada con el nombre «{nombre}».", "code": "no_existe"}
    parsed = parse_yaml(body, names)
    return {"yaml": body, **parsed, "text": f"cargada s3://{names.bucket('artifacts')}/{anon_aws.config_key(nombre)}"}


def from_ingesta(s3, names, tabla: str) -> dict:
    """Columnas, carpeta y particiones de una INGESTA desplegada (solo para empezar: la anonimización no depende de ella en ejecución)."""
    from cg3 import aws
    body = _get_text(s3, names.bucket("artifacts"), aws.config_key(tabla))
    if body is None:
        return {"error": f"No hay una ingesta desplegada para «{tabla}».", "code": "no_existe"}
    cfg, _ = uiapi.yaml_to_obj(body, names)          # una ingesta (su propio formato); solo se leen sus columnas
    info = L.columns_from_ingesta_cfg(cfg)
    return {**info, **suggest_columns(info["columns"])}


def from_catalog(glue, database: str, table: str) -> dict:
    info = L.columns_from_glue(glue, database, table)
    return {**info, **suggest_columns([c for c in info["columns"] if c["type"]])}


def diff(s3, names, text: str, nombre: str) -> dict:
    """Cambios entre lo desplegado y el texto del editor (diff unificado)."""
    deployed = _get_text(s3, names.bucket("artifacts"), anon_aws.config_key(nombre))
    if deployed is None:
        return {"nuevo": True, "diff": "", "lineas": len(text.splitlines())}
    lines = list(difflib.unified_diff(deployed.splitlines(), text.splitlines(), "desplegada", "editor", lineterm="", n=2))
    return {"nuevo": False, "diff": "\n".join(lines), "sin_cambios": not lines}


def deploy(sess, names, text: str, req: dict, profile, region) -> dict:
    parsed = parse_yaml(text, names)
    if parsed["errors"]:
        return {"errors": parsed["errors"], "warnings": parsed["warnings"]}
    real = confirmed(req)
    if real and req.get("nuevo") is True and req.get("overwrite") is not True:
        if _get_text(sess.client("s3"), names.bucket("artifacts"), anon_aws.config_key(parsed["config"]["nombre"])) is not None:
            return {"errors": [f"Ya existe una anonimización llamada «{parsed['config']['nombre']}»: guardarla la sobrescribe (queda la versión "
                               "anterior en el historial). Confirme que quiere sobrescribirla."], "warnings": parsed["warnings"], "code": "ya_existe"}
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write(text)                                          # se sube el texto original (con ${env})
    try:
        res = anon_aws.deploy_config(Path(f.name), parsed["config"], names, profile=profile, region=region, with_ddl=not req.get("no_ddl"),
                                     dry_run=not real, session_obj=sess if real else None)
    except ValueError as e:                                    # tags pendientes, destino solapado, key_version inexistente, tipos…
        return {"errors": [str(e)], "warnings": parsed["warnings"]}
    finally:
        Path(f.name).unlink(missing_ok=True)
    msg = f"{'Desplegado' if real else 'Simulación'}: s3://{res['bucket']}/{res['key']}" + (f" (versión {res['version_id']})" if res.get("version_id") else "")
    if res.get("ddl_estado"):
        msg += f"\nTabla de analytics: {res['ddl_estado']}"
    return {"errors": [], "warnings": parsed["warnings"], "text": msg + ("\n\n" + res["ddl"] if res.get("ddl") and not real else ""),
            "desplegado": real, "version_id": res.get("version_id"), "versiones_de_llave": res.get("versiones_de_llave")}


def run(names, sess, req: dict) -> dict:
    nombre = check_tabla(req.get("nombre", ""))
    dry = req.get("dry_run") is True
    if not dry and not confirmed(req):
        return {"error": "Confirme para lanzar la ejecución (o use la simulación).", "code": "sin_confirmar"}
    payload = {"nombre": nombre, "dry_run": dry}
    if req.get("partition_key"):
        payload.update(partition_key=str(req["partition_key"]), force=bool(req.get("force")))
    elif req.get("force"):
        payload["force"] = True
    return anon_aws.invoke_trigger(names, payload, session_obj=sess)


def status(s3, names, sess, nombre: str | None, check: bool, runs: int = 0) -> dict:
    rows = anon_aws.status_data(s3, names, nombre or None)
    out: dict = {"estado": rows}
    if check:
        try:
            res = anon_aws.invoke_trigger(names, {"source": "cg3.anon.reconcile", "dry_run": True}, session_obj=sess)
            out["configs_rechazadas"] = res.get("config_errors", [])
            out["pendientes"] = {n: {"pendientes": i["pendientes"], "omitidas": i["omitidas"], "estado": i["estado"]}
                                 for n, i in res.get("anonimizaciones", {}).items() if not nombre or n == nombre}
        except Exception as e:                                    # noqa: BLE001 - sin permiso para invocar: el resto sigue sirviendo
            out["check_error"] = f"{type(e).__name__}: {e}"[:300]
    if nombre and runs:
        try:
            out["ejecuciones"] = anon_aws.recent_runs(sess.client("athena"), names, nombre, int(runs))
        except Exception as e:                                    # noqa: BLE001
            out["runs_error"] = f"{type(e).__name__}: {e}"[:300]
    return out


def history(s3, names, nombre: str, limit: int = 20) -> dict:
    return {"versiones": anon_aws.config_history(s3, names, nombre, limit)}


def rollback(s3, names, nombre: str, version: str, confirm: bool) -> dict:
    try:
        r = anon_aws.rollback_config(s3, names, nombre, version, dry_run=not confirm)
    except ValueError as e:
        return {"error": str(e), "code": "version_invalida"}
    return {**r, "text": ("Restaurada" if confirm else "Simulación: se restauraría") + f" la versión {version}"}


def keys_status(sess, s3, names) -> dict:
    """Versiones de llave (nombres, fechas, política de lectura) y qué versión usa cada anonimización. NUNCA valores."""
    sm = sess.client("secretsmanager")
    vs = anon_aws.key_versions(sm, names)
    versions = [{"version": v["version"], "creada": v["created"], "lectura_restringida": anon_aws.key_policy_ok(sm, names, v["name"])}
                for v in vs]
    have = {v["version"] for v in vs}
    usos = []
    for nombre, info in ((x["nombre"], x) for x in list_anon(s3, names)["anonimizaciones"]):
        kv = info.get("key_version")
        if kv is not None:
            usos.append({"nombre": nombre, "key_version": kv, "existe": kv in have, "hay_mas_nueva": bool(have) and kv < max(have)})
    return {"versiones": versions, "usos": usos, "prefijo": names.anon_secret + "/"}


def keys_create(sess, names, req: dict, rotate: bool) -> dict:
    """Crea la versión siguiente (o la 1). Con `confirm` y el nombre del proyecto escrito; sin ellos, solo informa qué haría."""
    version, existing = anon_aws.keys_plan(sess, names, rotate)
    info = {"version": version, "secreto": names.anon_secret_version(version), "existentes": [e["version"] for e in existing]}
    if not confirmed(req):
        return {**info, "creada": False, "text": f"Simulación: se crearía la versión {version} (32 bytes aleatorios, cifrada con {names.anon_key_alias}; el valor no se muestra)."}
    if req.get("typed_project") != names.project:
        return {"error": f"Para crear una llave escriba el nombre del proyecto ({names.project}).", "code": "sin_confirmar"}
    res = anon_aws.create_key_version(sess, names, version)
    return {**info, "creada": True, "text": f"Creada la versión {res['version']} ({res['secreto']}). El valor no se muestra: solo el rol del job puede leerlo."}
