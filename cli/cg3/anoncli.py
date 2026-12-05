"""`cg3 anon …`: comandos de la anonimización (docs/13). Se registran desde `cg3.cli.main`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from cg3 import settings as cfgmod

EJEMPLOS = {
    "init": ("cg3 anon init clientes_360 --from-ingesta ingestas/clientes.yaml --out anonimizaciones/        # camino 1: desde landing\n"
             "cg3 anon init clientes_360 --layer staging --prefix clientes_360 --partitions periodo \\\n"
             "     --from-sample muestra.csv --out anonimizaciones/                                           # camino 2: desde staging\n"
             "cg3 anon init clientes_360 --layer staging --from-catalog db_curado.clientes --env dev --out anonimizaciones/"),
    "validate": "cg3 anon validate anonimizaciones/clientes_360.yaml --env dev\ncg3 anon validate anonimizaciones/clientes_360.yaml --sample muestra.csv",
    "plan": "cg3 anon plan anonimizaciones/clientes_360.yaml --env dev\ncg3 anon plan anonimizaciones/clientes_360.yaml --env dev --ddl-only",
    "preview": ("cg3 anon preview anonimizaciones/clientes_360.yaml                 # datos sintéticos (no hace falta leer datos reales)\n"
                "cg3 anon preview anonimizaciones/clientes_360.yaml --sample muestra.csv --rows 5"),
    "bootstrap": ("cg3 anon bootstrap --env dev --layers landing                  # simula\n"
                  "cg3 anon bootstrap --env dev --layers landing,staging --yes     # crea el stack (y staging/analytics si faltan)"),
    "deploy": "cg3 anon deploy anonimizaciones/clientes_360.yaml --env dev          # simula\ncg3 anon deploy anonimizaciones/clientes_360.yaml --env dev --yes",
    "run": "cg3 anon run clientes_360 --env dev --dry-run\ncg3 anon run clientes_360 --env dev --partition periodo=2025-06-01 --force",
    "status": "cg3 anon status --env dev\ncg3 anon status clientes_360 --env dev --runs 3 --check",
    "history": "cg3 anon history clientes_360 --env dev",
    "rollback": "cg3 anon rollback clientes_360 --env dev --version <version_id> --yes",
    "keys": ("cg3 anon keys init --env dev --yes        # crea la versión 1 (32 bytes aleatorios que nadie ve)\n"
             "cg3 anon keys status --env dev            # versiones y política de lectura (nunca valores)\n"
             "cg3 anon keys rotate --env dev --yes      # crea la versión siguiente; luego suba privacy.key_version y reprocese"),
}


def _C():
    from cg3 import cli
    return cli


def _L():
    from cg3 import anonlocal
    return anonlocal


def _epilogo(cmd: str) -> str:
    return "Ejemplos:\n" + "".join(f"  {l}\n" for l in EJEMPLOS[cmd].splitlines())


def _load(a, names, what="el YAML de la anonimización", cmd="validate"):
    from cg3 import anonconfig as ac
    from cg3.config import load_config
    path = _file(a.config, what, cmd)
    cfg = load_config(path, names.env, names.project)
    errs, warns = ac.validate(cfg)
    return path, cfg, errs, warns


def _file(path, what: str, cmd: str) -> str:
    p = Path(str(path)).expanduser()
    if p.is_file():
        return str(p)
    cwd = Path.cwd()
    problema = f"'{path}' es una carpeta; se esperaba un archivo" if p.is_dir() else f"no se encontró {what}: '{path}'" + (
        f" (se buscó en {cwd / p})" if not p.is_absolute() else "")
    raise FileNotFoundError(problema + f"\n  Directorio actual: {cwd}\n  Ejemplos de uso:\n"
                            + "".join(f"    {l}\n" for l in EJEMPLOS[cmd].splitlines()).rstrip("\n"))


# ---------------------------------------------------------------- comandos locales
def cmd_init(a) -> int:
    from cg3.buckets import check_prefix, check_tabla
    C, L = _C(), _L()
    nombre = check_tabla(a.nombre)
    out = Path(a.out) / f"{nombre}.yaml"
    if out.exists() and not a.force:
        print(f"{out} ya existe (usa --force)", file=sys.stderr)
        return 1
    given = [x for x in (a.from_ingesta, a.from_sample, a.from_catalog, a.columns) if x]
    if len(given) != 1:
        raise ValueError("indique exactamente una fuente de columnas: --from-ingesta, --from-sample, --from-catalog o --columns")
    names = C._names(a) if (a.project or a.settings_file or getattr(a, "env", None)) else None
    info: dict = {}
    if a.from_ingesta:
        info = L.columns_from_ingesta(_file(a.from_ingesta, "la config de la ingesta", "init"), getattr(a, "env", None),
                                      a.project or (names.project if names else None))
    elif a.from_sample:
        info = L.columns_from_sample(_file(a.from_sample, "el archivo de muestra", "init"))
    elif a.from_catalog:
        if "." not in a.from_catalog:
            raise ValueError("--from-catalog espera base.tabla (p. ej. db_curado.clientes)")
        from cg3 import aws
        names = C._names(a, required=True)
        sess = aws.session(a.profile, a.region)
        db, _, tbl = a.from_catalog.partition(".")
        info = L.columns_from_glue(sess.client("glue"), db, tbl)
    else:
        info = {"columns": [{"name": c.strip(), "type": None} for c in a.columns.split(",") if c.strip()]}
    layer = a.layer or info.get("layer")
    if layer not in ("landing", "staging"):
        raise ValueError("indique --layer landing|staging")
    parts = [p.strip() for p in a.partitions.split(",") if p.strip()] if a.partitions is not None else list(info.get("partitions", []))
    marker = a.marker or ("_SUCCESS" if layer == "staging" else None)
    prefix = check_prefix(a.prefix or info.get("prefix") or nombre, "--prefix")
    cfg, notes = L.build_config(nombre, layer=layer, prefix=prefix, partitions=parts, part_types=info.get("part_types", {}),
                                columns=info["columns"], marker=marker, owner=a.owner, tags=info.get("tags"), table=None)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(L.render_yaml(cfg, notes), encoding="utf-8")
    acts = {}
    for c in cfg["columns"]:
        acts[c["action"]] = acts.get(c["action"], 0) + 1
    print(f"Creado {out} ({len(cfg['columns'])} columnas: " + ", ".join(f"{n} {k}" for k, n in sorted(acts.items())) + ")")
    print("Las acciones son SUGERENCIAS por el nombre: revise cada columna, complete los tags (CAMBIAR) y la versión de llave.")
    print("Siguiente: `cg3 anon validate` → `cg3 anon preview` → `cg3 anon deploy`.")
    return 0


def cmd_validate(a) -> int:
    C, L = _C(), _L()
    names = C._names(a)
    path, cfg, errs, warns = _load(a, names)
    print(f"Config {path}: {'OK' if not errs else 'CON ERRORES'}")
    C._print_issues(errs, warns)
    if errs:
        return 1
    if a.sample:
        rep = L.check_sample(cfg, _file(a.sample, "el archivo de muestra (--sample)", "validate"))
        print(f"Muestra: {rep['columns']} columnas, {rep['rows']} filas leídas")
        for n in rep["missing"]:
            print(f"  ERROR  la columna '{n}' tiene regla y no está en la muestra (el job fallaría)")
        for n in rep["unlisted"]:
            print(f"  AVISO  la columna '{n}' de la muestra no tiene regla: NO llegará a analytics ({cfg['privacy'].get('on_unlisted_column', 'drop')})")
        for h in rep["type_hints"]:
            print(f"  AVISO  {h}")
        errs += rep["missing"]
    print("Resultado:", "VÁLIDO" if not errs else "INVÁLIDO")
    return 1 if errs else 0


def cmd_plan(a) -> int:
    C, L = _C(), _L()
    names = C._names(a)
    _, cfg, errs, warns = _load(a, names, cmd="plan")
    if errs:
        print("La config tiene errores; ejecute `cg3 anon validate`:")
        C._print_issues(errs, warns)
        return 1
    if a.ddl_only:
        from cg3.anonddl import analytics_ddl
        print(analytics_ddl(cfg, names))
    else:
        print(L.plan_text(cfg, names))
    return 0


def _short(v):
    s = "" if v is None else str(v)
    return s if len(s) <= 18 else s[:16] + "…"


def cmd_preview(a) -> int:
    C, L = _C(), _L()
    names = C._names(a)
    _, cfg, errs, warns = _load(a, names, cmd="preview")
    if errs:
        C._print_issues(errs, warns)
        return 1
    if a.sample:
        rows = L.sample_rows(cfg, _file(a.sample, "el archivo de muestra (--sample)", "preview"), a.rows)
        origen = f"muestra local {a.sample} (se imprimen SUS valores en esta terminal)"
    else:
        rows = L.synthetic_rows(cfg, a.rows)
        origen = "datos SINTÉTICOS (no son de nadie)"
    res = L.preview(cfg, rows)
    parts = set(cfg["source"].get("partitions") or [])
    cols = [c for c in cfg["columns"] if c["name"] not in parts]
    print(f"Vista previa de '{cfg['nombre']}' con {origen}.")
    print("La llave es de DEMOSTRACIÓN (aleatoria y solo en memoria): los tokens cambian en cada ejecución y NO coinciden con los reales.\n")
    shown = [c["name"] for c in cols]
    print("Entrada (columnas con regla):")
    print(C._table([{n: _short(r.get(n)) for n in shown} for r in rows], shown))
    outs = [c.get("as") or c["name"] for c in cols if c["action"] != "drop"]
    print("\nSalida (lo que llegaría a analytics):")
    print(C._table([{n: _short(r.get(n)) for n in outs} for r in res["rows"]], outs))
    dropped = [c["name"] for c in cols if c["action"] == "drop"]
    if dropped:
        print(f"\nNo llegan a analytics (drop): {', '.join(dropped)}")
    if res["joined_tokens"]:
        print(f"{res['joined_tokens']} token(s) producidos por valores escritos de forma distinta: el normalizador permite el join entre tablas.")
    return 0


# ---------------------------------------------------------------- comandos con AWS
def cmd_bootstrap(a) -> int:
    from cg3 import anon_aws, aws, build
    C = _C()
    names = C._names(a, required=True)
    st = cfgmod.load(getattr(a, "settings_file", None))
    layers = tuple(x.strip() for x in a.layers.split(",") if x.strip())
    dist = build.anon_artifact_paths(aws.REPO)
    if a.yes:
        build.ensure_anon_artifacts(aws.REPO, progress=print)
    email = a.alert_email if a.alert_email is not None else (st.alert_email or "")
    plan = anon_aws.bootstrap(names, profile=a.profile, region=a.region, dist=dist, layers=layers, alert_email=email,
                              reconcile_minutes=a.reconcile_minutes, dry_run=True)
    print(f"Bootstrap de la anonimización de '{names.project}' en el ambiente '{names.env}':")
    for s in plan["steps"]:
        print(f"  - {s}")
    if not a.yes:
        print("(simulación; use --yes para ejecutar)")
        return 0
    res = anon_aws.bootstrap(names, profile=a.profile, region=a.region, dist=dist, layers=layers, alert_email=email,
                             reconcile_minutes=a.reconcile_minutes, dry_run=False, progress=print, artifacts_admins=st.artifacts_admins)
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str))
    return 0


def cmd_deploy(a) -> int:
    from cg3 import anon_aws
    C = _C()
    names = C._names(a, required=True)
    path, cfg, errs, warns = _load(a, names, cmd="deploy")
    C._print_issues(errs, warns)
    if errs:
        return 1
    res = anon_aws.deploy_config(Path(path), cfg, names, profile=a.profile, region=a.region, with_ddl=not a.no_ddl, dry_run=not a.yes)
    print(f"{'Simulación' if res['dry_run'] else 'Desplegado'}: s3://{res['bucket']}/{res['key']}"
          + (f" (versión {res['version_id']})" if res.get("version_id") else ""))
    if res.get("versiones_de_llave") is not None and not res["dry_run"]:
        print(f"Versiones de llave existentes: {res['versiones_de_llave'] or 'ninguna (ejecute `cg3 anon keys init`)'}")
    if res.get("ddl_estado"):
        print(f"DDL Athena: {res['ddl_estado']}")
    if res["dry_run"]:
        print("(use --yes para subir la config y crear la tabla)")
    return 0


def cmd_run(a) -> int:
    from cg3 import anon_aws
    names = _C()._names(a, required=True)
    payload = {"nombre": a.nombre, "dry_run": a.dry_run}
    if a.partition:
        payload.update(partition_key=a.partition, force=a.force)
    elif a.force:
        payload["force"] = True
    print(json.dumps(anon_aws.invoke_trigger(names, payload, profile=a.profile, region=a.region), indent=2, ensure_ascii=False, default=str))
    return 0


def cmd_status(a) -> int:
    from cg3 import anon_aws, aws
    C = _C()
    names = C._names(a, required=True)
    sess = aws.session(a.profile, a.region)
    rows = anon_aws.status_data(sess.client("s3"), names, a.nombre)
    if not rows:
        print("Sin anonimizaciones desplegadas" + (f" para '{a.nombre}'" if a.nombre else ""))
        return 1 if a.nombre else 0
    summary = [{"nombre": r["nombre"], "particiones": r["particiones"], "ultimo_estado": r["ultimo"], "en_curso": len(r["en_curso"]),
                "reintentando": len(r["reintentando"]), "detenidas": len(r["detenidas"])} for r in rows]
    print(C._table(summary, list(summary[0])))
    for r in rows:
        for key, label in (("detenidas", "DETENIDA (máx. intentos)"), ("reintentando", "reintentando"), ("en_curso", "en curso")):
            for x in r[key]:
                hint = ""
                if key == "en_curso" and (x.get("minutos") or 0) > anon_aws.ORPHAN_LOCK_MIN:
                    hint = (f"  <- posible lock HUÉRFANO (>{anon_aws.ORPHAN_LOCK_MIN} min). Si ningún job de Glue la procesa: borre "
                            f"cg3/anon/locks/{r['nombre']}/{x['partition_key']}.lock y use `cg3 anon run {r['nombre']} --partition "
                            f"{x['partition_key']} --force`")
                print(f"  {r['nombre']}: {label} -> {x}{hint}")
    if a.check:
        res = anon_aws.invoke_trigger(names, {"source": "cg3.anon.reconcile", "dry_run": True}, session_obj=sess)
        print("\nConfigs rechazadas por el trigger:" + ("" if res.get("config_errors") else " ninguna"))
        for e in res.get("config_errors", []):
            print(f"  ERROR  {e}")
        for n, info in res.get("anonimizaciones", {}).items():
            if not a.nombre or n == a.nombre:
                print(f"  {n}: pendientes={info['pendientes']} omitidas={info['omitidas']} estado={info['estado']}")
    if a.nombre and a.runs:
        print("\nEjecuciones recientes:")
        print(C._table(anon_aws.recent_runs(sess.client("athena"), names, a.nombre, a.runs),
                       ["created_at", "particion", "estado", "rows_in", "rows_out", "audit", "unlisted_dropped", "leak_findings", "error"]))
    return 0


def cmd_history(a) -> int:
    from cg3 import anon_aws, aws
    C = _C()
    names = C._names(a, required=True)
    rows = anon_aws.config_history(aws.session(a.profile, a.region).client("s3"), names, a.nombre, a.limit)
    print(f"Versiones de la config de {a.nombre} ({names.project}/{names.env}):")
    print(C._table(rows, ["version_id", "last_modified", "size", "is_latest"]))
    return 0


def cmd_rollback(a) -> int:
    from cg3 import anon_aws, aws
    names = _C()._names(a, required=True)
    r = anon_aws.rollback_config(aws.session(a.profile, a.region).client("s3"), names, a.nombre, a.version, dry_run=not a.yes)
    print(f"{'Restaurada' if not r['dry_run'] else 'Simulación: se restauraría'} la versión {a.version} en s3://{r['bucket']}/{r['key']}")
    if r.get("version_nueva"):
        print(f"Nueva versión: {r['version_nueva']} (el historial se conserva)")
    if r["dry_run"]:
        print("(use --yes para restaurar)")
    return 0


def cmd_keys(a) -> int:
    from cg3 import anon_aws, aws
    C = _C()
    names = C._names(a, required=True)
    sess = aws.session(a.profile, a.region)
    sm = sess.client("secretsmanager")
    if a.action == "status":
        vs = anon_aws.key_versions(sm, names)
        print(f"Versiones de llave de {names.project}/{names.env} (prefijo {names.anon_secret}/; los valores NUNCA se muestran):")
        rows = [{"version": v["version"], "creada": v["created"], "kms": (v["kms"] or "")[-40:],
                 "lectura_restringida": {True: "sí", False: "NO", None: "?"}[anon_aws.key_policy_ok(sm, names, v["name"])]} for v in vs]
        print(C._table(rows, ["version", "creada", "kms", "lectura_restringida"]))
        if any(r["lectura_restringida"] == "NO" for r in rows):
            print("  AVISO  hay versiones sin la política que restringe la lectura al rol del job: revise el secreto")
        s3 = sess.client("s3")
        have = {v["version"] for v in vs}
        for p in s3.get_paginator("list_objects_v2").paginate(Bucket=names.bucket("artifacts"), Prefix=anon_aws.CONFIG_PREFIX):
            for o in p.get("Contents", []):
                parts = o["Key"].split("/")
                if len(parts) == 5 and parts[-1] == "config.yaml":
                    try:
                        c = yaml.safe_load(s3.get_object(Bucket=names.bucket("artifacts"), Key=o["Key"])["Body"].read())
                        kv = c["privacy"]["key_version"]
                    except Exception:
                        continue
                    flag = "" if kv in have else "   <- NO EXISTE esa versión: el job fallaría"
                    old = "" if not have or kv == max(have) else "   (hay una versión más nueva)"
                    print(f"  {parts[3]}: key_version {kv}{flag}{old}")
        return 0
    rotate = a.action == "rotate"
    version, existing = anon_aws.keys_plan(sess, names, rotate)
    print(f"{'Rotación' if rotate else 'Inicio'} de llaves de {names.project}/{names.env}: se creará la versión {version} "
          f"({names.anon_secret_version(version)}) con 32 bytes aleatorios, cifrada con {names.anon_key_alias}.")
    if not a.yes:
        print("(simulación; use --yes para crearla)")
        return 0
    res = anon_aws.create_key_version(sess, names, version)
    print(f"Creada la versión {res['version']}: {res['secreto']} (el valor no se muestra; solo el rol del job puede leerlo).")
    if rotate:
        print("Para usarla: suba `privacy.key_version` en las configs que deben cambiar, `cg3 anon deploy` y reprocese con "
              "`cg3 anon run <nombre> --force`. Las versiones anteriores se conservan (los datos ya publicados las usan).")
    else:
        print("Siguiente: `cg3 anon deploy <config.yaml> --env " + names.env + " --yes`.")
    return 0


# ---------------------------------------------------------------- registro
def register(sub, Parser, proj_opts, aws_opts) -> None:
    an = sub.add_parser("anon", help="anonimización: configurar, desplegar y operar (docs/13)",
                        epilog="Ayuda de un subcomando: cg3 anon <subcomando> --help")
    asub = an.add_subparsers(dest="anon_cmd", required=True, parser_class=Parser)

    def add(name, **kw):
        sp = asub.add_parser(name, epilog=_epilogo(name), formatter_class=argparse.RawDescriptionHelpFormatter, **kw)
        return sp

    i = add("init", help="crea la config desde una ingesta, una muestra, el catálogo o una lista de columnas")
    i.add_argument("nombre")
    i.add_argument("--layer", choices=("landing", "staging"), help="capa de origen (con --from-ingesta, landing por defecto)")
    i.add_argument("--prefix", help="carpeta del dataset en la capa de origen (por defecto, la de la ingesta o el nombre)")
    i.add_argument("--partitions", help="particiones Hive separadas por coma (p. ej. periodo); vacío = sin particiones")
    i.add_argument("--marker", choices=("_CG3_SUCCESS", "_SUCCESS", "none"), help="marcador de partición lista (staging: _SUCCESS por defecto)")
    g = i.add_argument_group("fuente de las columnas (una)")
    g.add_argument("--from-ingesta", metavar="CONFIG", help="YAML de una ingesta: toma carpeta, particiones y columnas con tipos")
    g.add_argument("--from-sample", metavar="ARCHIVO", help="muestra local de texto (CSV…): infiere nombres y tipos")
    g.add_argument("--from-catalog", metavar="BASE.TABLA", help="tabla del catálogo de Glue (requiere AWS)")
    g.add_argument("--columns", metavar="A,B,C", help="nombres de columnas a mano (sin tipos)")
    i.add_argument("--owner")
    i.add_argument("--out", default=".", metavar="CARPETA")
    i.add_argument("--force", action="store_true")
    proj_opts(i)
    i.add_argument("--env")
    i.add_argument("--profile")
    i.add_argument("--region")
    i.set_defaults(fn=cmd_init)

    v = add("validate", help="valida la config (y, opcional, contra una muestra local)")
    v.add_argument("config")
    v.add_argument("--sample", metavar="ARCHIVO")
    v.add_argument("--env", help="ambiente (dev, prd…) para sustituir ${env}")
    proj_opts(v)
    v.set_defaults(fn=cmd_validate)

    p = add("plan", help="muestra qué hará: origen, destino, columnas, llaves, job y DDL")
    p.add_argument("config")
    p.add_argument("--ddl-only", action="store_true")
    p.add_argument("--env")
    proj_opts(p)
    p.set_defaults(fn=cmd_plan)

    pr = add("preview", help="aplica las reglas a datos sintéticos o a una muestra local, con una llave de demostración")
    pr.add_argument("config")
    pr.add_argument("--sample", metavar="ARCHIVO", help="muestra local; sin ella se usan datos sintéticos")
    pr.add_argument("--rows", type=int, default=6)
    pr.add_argument("--env")
    proj_opts(pr)
    pr.set_defaults(fn=cmd_preview)

    b = add("bootstrap", help="crea el stack de anonimización (buckets staging/analytics si faltan, llaves KMS, roles, trigger)")
    aws_opts(b)
    b.add_argument("--layers", default="landing", help="capas de origen habilitadas: landing, staging o landing,staging (%(default)s)")
    b.add_argument("--alert-email")
    b.add_argument("--reconcile-minutes", type=int, default=30)
    b.add_argument("--yes", action="store_true", help="ejecutar (sin esto solo simula)")
    b.set_defaults(fn=cmd_bootstrap)

    d = add("deploy", help="sube la config a artifacts y crea la tabla de analytics en Athena")
    d.add_argument("config")
    aws_opts(d)
    d.add_argument("--no-ddl", action="store_true")
    d.add_argument("--yes", action="store_true")
    d.set_defaults(fn=cmd_deploy)

    r = add("run", help="invoca al trigger para una anonimización (manual)")
    r.add_argument("nombre")
    aws_opts(r)
    r.add_argument("--partition", help="partition_key (p. ej. periodo=2025-06-01)")
    r.add_argument("--force", action="store_true", help="reprocesa aunque ya esté hecha")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(fn=cmd_run)

    s = add("status", help="estado de las anonimizaciones (S3); --check muestra configs rechazadas; --runs usa Athena")
    s.add_argument("nombre", nargs="?")
    aws_opts(s)
    s.add_argument("--runs", type=int, default=0, metavar="DIAS")
    s.add_argument("--check", action="store_true")
    s.set_defaults(fn=cmd_status)

    h = add("history", help="versiones de la config en artifacts")
    h.add_argument("nombre")
    aws_opts(h)
    h.add_argument("--limit", type=int, default=20)
    h.set_defaults(fn=cmd_history)

    rb = add("rollback", help="restaura una versión anterior de la config")
    rb.add_argument("nombre")
    aws_opts(rb)
    rb.add_argument("--version", required=True)
    rb.add_argument("--yes", action="store_true")
    rb.set_defaults(fn=cmd_rollback)

    k = add("keys", help="llaves: init, status y rotate (un secreto por versión; los valores nunca se muestran)")
    k.add_argument("action", choices=("init", "status", "rotate"))
    aws_opts(k)
    k.add_argument("--yes", action="store_true")
    k.set_defaults(fn=cmd_keys)
