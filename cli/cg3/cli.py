"""CLI cg3: configuración local (init, validate, plan), despliegue y operación en AWS."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from cg3 import __version__
from cg3 import settings as cfgmod
from cg3.config import load_config, schema_errors, semantic_checks
from cg3.infer import infer_format
from cg3.plan import build_plan
from cg3.tags import PLACEHOLDER, REQUIRED_TAGS
from cg3.validate import validate_sample


def _names(a, required: bool = False):
    """Resuelve (proyecto, ambiente, overrides) con --project/--config/CG3_PROJECT/cg3.toml; completa --profile/--region."""
    st = cfgmod.load(getattr(a, "settings_file", None))
    names = cfgmod.names_for(getattr(a, "env", None), project=getattr(a, "project", None), required=required, settings=st)
    if hasattr(a, "profile") and not a.profile:
        a.profile = st.profile
    if hasattr(a, "region") and not a.region:
        a.region = st.region
    return names


_RUTAS = ("Las rutas pueden ser absolutas o relativas al directorio donde ejecuta el comando; los archivos pueden estar\n"
          "dentro o fuera de la carpeta del proyecto (no hace falta copiarlos).")

EJEMPLOS = {
    "init": ("cg3 init ventas_diarias --sample muestra.csv.gz --owner mi-equipo --out ingestas/\n"
             "cg3 init ventas_diarias --sample ~/Descargas/ventas_20250601.csv.gz --out ../cg3-configs/ingestas/\n"
             "cg3 init ventas_diarias --sample /datos/ventas.txt --layout \"{periodo:YYYY}/{periodo:MM}/\""),
    "validate": ("cg3 validate ingestas/ventas_diarias.yaml --env dev\n"
                 "cg3 validate ingestas/ventas_diarias.yaml --sample ~/Descargas/ventas_20250601.csv.gz --env dev\n"
                 "cg3 validate ingestas/ventas_diarias.yaml --sample /datos/muestra.csv.gz --path-example 20250601/a.csv.gz"),
    "plan": ("cg3 plan ingestas/ventas_diarias.yaml --env dev\n"
             "cg3 plan ingestas/ventas_diarias.yaml --env prd --ddl-only"),
    "bootstrap": "cg3 bootstrap --env dev            # simula\ncg3 bootstrap --env dev --yes      # ejecuta",
    "deploy": ("cg3 deploy ingestas/ventas_diarias.yaml --env dev          # simula\n"
               "cg3 deploy ingestas/ventas_diarias.yaml --env dev --yes    # sube la config y crea la tabla"),
    "history": "cg3 history ventas_diarias --env dev",
    "rollback": "cg3 history ventas_diarias --env dev          # elija un version_id\ncg3 rollback ventas_diarias --env dev --version <version_id> --yes",
    "status": "cg3 status --env dev\ncg3 status ventas_diarias --env dev --runs 1",
    "metrics": "cg3 metrics ventas_diarias --env dev --last 7",
    "estimate": "cg3 estimate ventas_diarias --env dev",
    "run": ("cg3 run ventas_diarias --env dev\n"
            "cg3 run ventas_diarias --env dev --partition 20250601 --force"),
    "ui": "cg3 ui                      # abre http://127.0.0.1:8765\ncg3 ui --port 9000 --no-browser\ncg3 ui anon                # la UI de la anonimización (otras rutas; misma conexión)",
    "wizard": "cg3 wizard",
    "anon": "cg3 anon init clientes_360 --from-ingesta ingestas/clientes.yaml --out anonimizaciones/\ncg3 anon --help          # init, validate, plan, preview, bootstrap, deploy, run, status, history, rollback, keys",
}
_CON_RUTAS = {"init", "validate", "plan", "deploy"}


def _epilogo(cmd: str) -> str:
    ej = EJEMPLOS.get(cmd, "")
    extra = ("\n" + _RUTAS) if cmd in _CON_RUTAS else ""
    return "Ejemplos:\n" + "".join(f"  {l}\n" for l in ej.splitlines()) + extra if ej else ""


class _Parser(argparse.ArgumentParser):
    """Al fallar un argumento muestra el uso, el motivo y ejemplos del comando (no solo la línea de uso)."""
    cmd = ""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write(f"cg3: error: {message}\n")
        if self.epilog:
            sys.stderr.write("\n" + self.epilog + "\n")
        sys.stderr.write(f"Ayuda completa: {self.prog} --help\n")
        sys.exit(2)


def _file_arg(path, what: str, cmd: str) -> str:
    """Valida que la ruta exista y sea un archivo; si no, explica cómo se resuelven las rutas y da ejemplos."""
    p = Path(str(path)).expanduser()
    if p.is_file():
        return str(p)
    cwd = Path.cwd()
    if p.is_dir():
        problema = f"'{path}' es una carpeta; se esperaba un archivo"
    else:
        problema = f"no se encontró {what}: '{path}'"
        if not p.is_absolute():
            problema += f" (se buscó en {cwd / p})"
    raise FileNotFoundError(problema + "\n  " + _RUTAS.replace("\n", "\n  ")
                            + f"\n  Directorio actual: {cwd}\n  Ejemplos de uso:\n"
                            + "".join(f"    {l}\n" for l in EJEMPLOS[cmd].splitlines()).rstrip("\n"))


def _print_issues(errors, warns) -> None:
    for e in errors:
        print(f"  ERROR  {e}")
    for w in warns:
        print(f"  AVISO  {w}")


def cmd_init(a) -> int:
    out = Path(a.out) / f"{a.tabla}.yaml"
    if out.exists() and not a.force:
        print(f"{out} ya existe (usa --force)", file=sys.stderr)
        return 1
    a.sample = _file_arg(a.sample, "el archivo de muestra (--sample)", "init")
    inf = infer_format(a.sample)
    cfg = {
        "version": 1, "tabla": a.tabla, "descripcion": "", "owner": a.owner or "",
        "tags": {k: (a.owner if k == "owner" and a.owner else PLACEHOLDER) for k in REQUIRED_TAGS},
        "source": {"prefix": f"{a.tabla}/", "layout": a.layout,
                   "formats": ["txt" if Path(a.sample).name.endswith((".txt", ".txt.gz")) else "csv"],
                   "quiet_minutes": 15},
        "format": inf["format"],
        "schema": inf["schema"],
        "schema_drift": "fail",
        "partitions": [{"name": "periodo", "type": "date", "from": "path"}],
        "target": {"prefix": f"{a.tabla}/", "format": "parquet",
                   "compression": "snappy", "mode": "overwrite_partition", "add_ingest_date": True,
                   "catalog": {"table": a.tabla}},
        "quality": {"profile": "full", "on_violation": "warn",
                    "rules": [{"type": "row_count", "min": 1}, {"type": "rejected_pct", "max": 1.0},
                              {"type": "schema_match"}]},
        "alerts": {"on_failure": True, "on_rule_violation": True},
        "schedule": {"cron": "cron(0 6 * * ? *)", "timezone": "UTC", "enabled": False},
        "compute": {"min_workers": 2, "max_workers": 20},
    }
    if not a.owner:
        del cfg["owner"]
    if not cfg["descripcion"]:
        del cfg["descripcion"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"Creado {out} ({len(inf['schema'])} columnas, {inf['rows_sampled']} filas muestreadas)")
    print("Completa los tags (valor CAMBIAR): " + ", ".join(REQUIRED_TAGS))
    print("Revisa: layout, partición, base de datos del catálogo y schedule (deshabilitado por defecto).")
    return 0


def _load_checked(path, names):
    cfg = load_config(path, names.env, names.project)
    errs = schema_errors(cfg)
    if errs:
        return cfg, errs, []
    sem_e, sem_w = semantic_checks(cfg)
    return cfg, sem_e, sem_w


def cmd_validate(a) -> int:
    names = _names(a)
    a.config = _file_arg(a.config, "el YAML de la ingesta", "validate")
    if a.sample:
        a.sample = _file_arg(a.sample, "el archivo de muestra (--sample)", "validate")
    cfg, errors, warns = _load_checked(a.config, names)
    print(f"Config {a.config}: {'OK' if not errors else 'CON ERRORES'}")
    _print_issues(errors, warns)
    if errors:
        return 1
    if a.sample:
        rep = validate_sample(cfg, a.sample)
        print(f"Muestra {a.sample}: {rep['rows']} filas leídas")
        _print_issues(rep["errors"], rep["warnings"])
        errors += rep["errors"]
    if a.path_example:
        from cg3.layout import parse_partition_values
        try:
            vals = parse_partition_values(cfg["source"]["layout"], cfg.get("partitions", []), a.path_example)
            print(f"Ruta de ejemplo -> particiones {vals}")
        except ValueError as e:
            print(f"  ERROR  {e}")
            errors.append(str(e))
    print("Resultado:", "VÁLIDO" if not errors else "INVÁLIDO")
    return 1 if errors else 0


def cmd_plan(a) -> int:
    names = _names(a)
    a.config = _file_arg(a.config, "el YAML de la ingesta", "plan")
    cfg, errors, warns = _load_checked(a.config, names)
    if errors:
        print("La config tiene errores; ejecuta `cg3 validate`:")
        _print_issues(errors, warns)
        return 1
    if a.ddl_only:
        from cg3.ddl import athena_ddl
        print(athena_ddl(cfg, names))
    else:
        print(build_plan(cfg, names, a.path_example))
    return 0


def _dist_files(a) -> dict:
    from cg3 import aws
    base = aws.REPO
    return {"planner_zip": Path(a.planner_zip or base / "planner/dist/planner.zip"),
            "job_zip": Path(a.job_zip or base / "job/dist/cg3job.zip"),
            "job_script": Path(a.job_script or base / "job/dist/cg3_ingest.py"),
            "template": Path(base / "infra/bootstrap.yaml"), "sizing": Path(base / "examples/sizing.yaml")}


def cmd_bootstrap(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    st = cfgmod.load(getattr(a, "settings_file", None))
    alert_email = a.alert_email if a.alert_email is not None else st.alert_email
    cycle = a.cycle_minutes if a.cycle_minutes is not None else st.cycle_minutes
    d = _dist_files(a)
    dist = {"planner_zip": d["planner_zip"], "job_zip": d["job_zip"], "job_script": d["job_script"],
            "template": d["template"], "sizing": d["sizing"]}
    plan = aws.bootstrap(names, profile=a.profile, region=a.region, dist=dist, alert_email=alert_email or "",
                         cycle_minutes=cycle, marker_rule=a.marker_rule, dry_run=True)
    print(f"Bootstrap de '{names.project}' en el ambiente '{names.env}':")
    for s in plan["steps"]:
        print(f"  - {s}")
    if not a.yes:
        print("(simulación; use --yes para ejecutar)")
        return 0
    res = aws.bootstrap(names, profile=a.profile, region=a.region, dist=dist, alert_email=alert_email or "",
                        cycle_minutes=cycle, marker_rule=a.marker_rule, dry_run=False, artifacts_admins=st.artifacts_admins)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_deploy(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    a.config = _file_arg(a.config, "el YAML de la ingesta", "deploy")
    cfg, errors, warns = _load_checked(a.config, names)
    _print_issues(errors, warns)
    if errors:
        return 1
    res = aws.deploy_config(Path(a.config), cfg, names, profile=a.profile, region=a.region,
                            with_ddl=not a.no_ddl, dry_run=not a.yes)
    print(f"{'Simulación' if res['dry_run'] else 'Desplegado'}: s3://{res['bucket']}/{res['key']}"
          + (f" (versión {res['version_id']})" if res.get("version_id") else ""))
    if res.get("ddl_estado"):
        print(f"DDL Athena: {res['ddl_estado']}")
    if res["dry_run"]:
        print("(use --yes para subir la config y crear la tabla)")
    return 0


def _table(rows: list[dict], cols: list[str]) -> str:
    if not rows:
        return "  (sin datos)"
    data = [[("" if r.get(c) is None else str(r.get(c))) for c in cols] for r in rows]
    w = [max(len(c), *(len(d[i]) for d in data)) for i, c in enumerate(cols)]
    line = lambda vals: "  " + "  ".join(v.ljust(w[i]) for i, v in enumerate(vals))  # noqa: E731
    return "\n".join([line(cols), line(["-" * x for x in w])] + [line(d) for d in data])


def cmd_history(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    s3 = aws.session(a.profile, a.region).client("s3")
    rows = aws.config_history(s3, names, a.tabla, a.limit)
    print(f"Versiones de la config de {a.tabla} ({names.project}/{names.env}):")
    print(_table(rows, ["version_id", "last_modified", "size", "is_latest"]))
    return 0


def cmd_rollback(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    s3 = aws.session(a.profile, a.region).client("s3")
    r = aws.rollback_config(s3, names, a.tabla, a.version, dry_run=not a.yes)
    print(f"{'Restaurada' if not r['dry_run'] else 'Simulación: se restauraría'} la versión {a.version} en s3://{r['bucket']}/{r['key']}")
    if r.get("version_nueva"):
        print(f"Nueva versión: {r['version_nueva']} (el historial se conserva)")
    if r["dry_run"]:
        print("(use --yes para restaurar)")
    return 0


ORPHAN_LOCK_MIN = 135        # timeout por defecto de una ingesta (120) + margen del lock (15)


def cmd_status(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    sess = aws.session(a.profile, a.region)
    rows = aws.status_data(sess.client("s3"), names, a.tabla)
    if not rows:
        print("Sin ingestas desplegadas" + (f" para '{a.tabla}'" if a.tabla else ""))
        return 1 if a.tabla else 0
    summary = [{"tabla": r["tabla"], "particiones": r["particiones"], "ultimo_manifiesto": r["ultimo_manifiesto"],
                "ultimo_lanzamiento": r["ultimo_lanzamiento"], "en_curso": len(r["en_curso"]),
                "reintentando": len(r["reintentando"]), "detenidas": len(r["detenidas"])} for r in rows]
    print(_table(summary, list(summary[0])))
    for r in rows:
        for key, label in (("detenidas", "DETENIDA (máx. intentos)"), ("reintentando", "reintentando"), ("en_curso", "en curso")):
            for x in r[key]:
                hint = ""
                if key == "en_curso" and (x.get("minutos") or 0) > ORPHAN_LOCK_MIN:
                    hint = (f"  <- posible lock HUÉRFANO (>{ORPHAN_LOCK_MIN} min). Si ningún job de Glue la está procesando: "
                            f"borre cg3/locks/{r['tabla']}/{x['partition_key']}.lock y use `cg3 run {r['tabla']} --partition {x['partition_key']} --force`")
                print(f"  {r['tabla']}: {label} -> {x}{hint}")
    if a.tabla and a.runs:
        print("\nEjecuciones recientes:")
        print(_table(aws.recent_runs(sess.client("athena"), names, a.tabla, a.runs),
                     ["created_at", "particion", "estado", "rows_out", "rows_rejected", "quality_status", "error"]))
    return 0


def cmd_metrics(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    athena = aws.session(a.profile, a.region).client("athena")
    q = aws.metrics_queries(a.tabla, a.last)
    titles = {"ingestas": "Ingestas por día", "violaciones": "Violaciones de calidad", "nulos": "Columnas con nulos"}
    for k, sql in q.items():
        print(f"\n{titles[k]} (últimos {a.last} días):")
        print(_table(aws.athena_rows(athena, sql, names.workgroup, names.metrics_db), _cols(k)))
    return 0


def _cols(kind: str) -> list[str]:
    return {"ingestas": ["fecha", "ingestas", "filas_leidas", "filas_validas", "rechazadas", "fallidas"],
            "violaciones": ["fecha", "particion", "rule", "columna", "value", "threshold", "severity"],
            "nulos": ["columna", "max_null_pct", "max_vacios"]}[kind]


def cmd_estimate(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    res = aws.invoke_planner(names, a.tabla, profile=a.profile, region=a.region, dry_run=True)
    runs = res.get("runs", [])
    if not runs:
        print("Nada pendiente para esta tabla (o fuera de lo elegible: lista, sin cambios, sin backoff).")
        print(json.dumps(res.get("tables", {}).get(a.tabla, {}), ensure_ascii=False))
        return 0
    rows = [{"modo": r["mode"], "worker_type": r.get("worker_type"), "workers_max": r.get("workers"), "est_gb": r.get("est_gb"),
             "job": r["job"], "particiones": ", ".join(f"{t}/{p}" for t, p in r["tables"])} for r in runs]
    print(_table(rows, list(rows[0])))
    return 0


def cmd_ui(a) -> int:
    from cg3 import ui
    st = cfgmod.load(a.settings_file)
    ui.serve(port=a.port, profile=a.profile or st.profile, region=a.region or st.region,
             open_browser=not a.no_browser, project=a.project, settings_file=a.settings_file, mode="anon" if a.mode == "anon" else "ingesta")
    return 0


def cmd_wizard(a) -> int:
    try:
        from cg3 import wizard
    except ImportError as e:               # tkinter no instalado (en Linux: paquete python3-tk)
        print(f"Error: el asistente necesita Tkinter ({e}). En Linux instale el paquete python3-tk.", file=sys.stderr)
        return 2
    return wizard.main()


def cmd_run(a) -> int:
    from cg3 import aws
    names = _names(a, required=True)
    res = aws.invoke_planner(names, a.tabla, profile=a.profile, region=a.region, partition_key=a.partition,
                             force=a.force, dry_run=a.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str))
    return 0


def main(argv=None) -> int:
    p = _Parser(prog="cg3", description="cg3 - configurador y operación",
                epilog="Ayuda de un comando con ejemplos: cg3 <comando> --help   (p. ej. cg3 init --help)")
    p.add_argument("--version", action="version", version=f"cg3 {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=_Parser)
    _add = sub.add_parser

    def _parser(name, **kw):
        return _add(name, epilog=_epilogo(name), formatter_class=argparse.RawDescriptionHelpFormatter, **kw)
    sub.add_parser = _parser

    def proj_opts(sp):
        sp.add_argument("--project", help="prefijo de buckets y recursos (por defecto CG3_PROJECT o `project` de cg3.toml)")
        sp.add_argument("--settings", dest="settings_file", metavar="CG3_TOML",
                        help="ruta de cg3.toml (por defecto CG3_CONFIG o se busca en el directorio actual y sus padres)")

    i = sub.add_parser("init", help="crea config.yaml inferida desde una muestra")
    i.add_argument("tabla", help="nombre de la tabla (será también la carpeta de origen: <tabla>/)")
    i.add_argument("--sample", required=True, metavar="ARCHIVO",
                   help="archivo de ejemplo del que se infieren formato y esquema (csv/txt, con o sin .gz). Ruta absoluta o "
                        "relativa al directorio actual; puede estar fuera del proyecto, no hace falta copiarlo")
    i.add_argument("--layout", default="{periodo:YYYYMMDD}/", help="carpetas del origen dentro de <tabla>/ (por defecto %(default)s)")
    i.add_argument("--owner", help="equipo dueño; se usa también en el tag owner")
    i.add_argument("--out", default=".", metavar="CARPETA",
                   help="carpeta donde se crea <tabla>.yaml (se crea si no existe; por defecto el directorio actual)")
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=cmd_init)

    v = sub.add_parser("validate", help="valida config y (opcional) muestra local")
    v.add_argument("config", help="ruta del YAML de la ingesta (donde sea; relativa al directorio actual o absoluta)")
    v.add_argument("--sample", metavar="ARCHIVO",
                   help="archivo de muestra local para comprobar cabecera, columnas y tipos contra el schema del YAML; "
                        "ruta absoluta o relativa, dentro o fuera del proyecto")
    v.add_argument("--path-example", metavar="RUTA", help="ruta de ejemplo RELATIVA a source.prefix para probar el layout, p. ej. 20250601/a.csv.gz (no es un archivo local)")
    v.add_argument("--env", help="ambiente (dev, prd…) para sustituir ${env} en el YAML")
    proj_opts(v)
    v.set_defaults(fn=cmd_validate)


    pl = sub.add_parser("plan", help="muestra DDL, particiones, schedule y calidad")
    pl.add_argument("config", help="ruta del YAML de la ingesta (relativa al directorio actual o absoluta)")
    pl.add_argument("--path-example", metavar="RUTA", help="ruta de ejemplo relativa a source.prefix, p. ej. 20250601/a.csv.gz")
    pl.add_argument("--ddl-only", action="store_true")
    pl.add_argument("--env", help="ambiente (dev, prd…): determina los nombres de buckets y recursos")
    proj_opts(pl)
    pl.set_defaults(fn=cmd_plan)

    def aws_opts(sp):
        proj_opts(sp)
        sp.add_argument("--env", required=True, help="ambiente (dev, prd…)")
        sp.add_argument("--profile", help="perfil de ~/.aws (por defecto, la cadena de credenciales estándar)")
        sp.add_argument("--region")

    b = sub.add_parser("bootstrap", help="crea la infraestructura base del ambiente (requiere rol de plataforma)")
    aws_opts(b)
    b.add_argument("--yes", action="store_true", help="ejecutar (sin esto solo simula)")
    b.add_argument("--alert-email")
    b.add_argument("--cycle-minutes", type=int, default=None, help="minutos entre ciclos del Planner (15 por defecto)")
    b.add_argument("--marker-rule", action="store_true", help="regla EventBridge para marcadores _SUCCESS")
    b.add_argument("--planner-zip")
    b.add_argument("--job-zip")
    b.add_argument("--job-script")
    b.set_defaults(fn=cmd_bootstrap)

    d = sub.add_parser("deploy", help="sube la config a artifacts y crea la tabla en Athena")
    d.add_argument("config", help="ruta del YAML de la ingesta (relativa al directorio actual o absoluta)")
    aws_opts(d)
    d.add_argument("--yes", action="store_true", help="ejecutar (sin esto solo simula)")
    d.add_argument("--no-ddl", action="store_true")
    d.set_defaults(fn=cmd_deploy)

    h = sub.add_parser("history", help="versiones de la config en artifacts (S3 Versioning)")
    h.add_argument("tabla")
    aws_opts(h)
    h.add_argument("--limit", type=int, default=20)
    h.set_defaults(fn=cmd_history)

    rb = sub.add_parser("rollback", help="restaura una versión anterior de la config")
    rb.add_argument("tabla")
    aws_opts(rb)
    rb.add_argument("--version", required=True, help="version_id de `cg3 history`")
    rb.add_argument("--yes", action="store_true", help="ejecutar (sin esto solo simula)")
    rb.set_defaults(fn=cmd_rollback)

    st = sub.add_parser("status", help="estado de las ingestas (S3) y ejecuciones recientes (Athena con --runs)")
    st.add_argument("tabla", nargs="?")
    aws_opts(st)
    st.add_argument("--runs", type=int, default=0, metavar="DIAS", help="con tabla: ejecuciones de los últimos DIAS días")
    st.set_defaults(fn=cmd_status)

    me = sub.add_parser("metrics", help="resumen de métricas y calidad de una tabla (Athena)")
    me.add_argument("tabla")
    aws_opts(me)
    me.add_argument("--last", type=int, default=7, help="días")
    me.set_defaults(fn=cmd_metrics)

    es = sub.add_parser("estimate", help="qué lanzaría el Planner para la tabla: modo, workers y tamaño")
    es.add_argument("tabla")
    aws_opts(es)
    es.set_defaults(fn=cmd_estimate)

    ui_ = sub.add_parser("ui", help="UI local (solo localhost); `cg3 ui anon` para la anonimización")
    ui_.add_argument("mode", nargs="?", choices=("anon",), help="anon: la UI de la anonimización (mismo servidor y conexión, otras rutas)")
    proj_opts(ui_)
    ui_.add_argument("--port", type=int, default=8765)
    ui_.add_argument("--profile")
    ui_.add_argument("--region")
    ui_.add_argument("--no-browser", action="store_true")
    ui_.set_defaults(fn=cmd_ui)

    wz = sub.add_parser("wizard", help="asistente gráfico (Tk) para instalar y desinstalar la solución en AWS")
    wz.set_defaults(fn=cmd_wizard)

    from cg3 import anoncli
    sub.add_parser = _add                                       # `anon` y sus subcomandos llevan sus propios ejemplos
    anoncli.register(sub, _Parser, proj_opts, aws_opts)
    sub.add_parser = _parser

    r = sub.add_parser("run", help="invoca al Planner para una tabla (ejecución manual)")
    r.add_argument("tabla")
    aws_opts(r)
    r.add_argument("--partition", help="partition_key a reprocesar (con --force)")
    r.add_argument("--force", action="store_true")
    r.add_argument("--dry-run", action="store_true", help="muestra qué lanzaría, sin lanzar")
    r.set_defaults(fn=cmd_run)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (FileNotFoundError, cfgmod.SettingsError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except Exception as e:                      # errores de AWS (permisos, ids inexistentes...): mensaje claro, sin traceback
        if type(e).__module__.startswith("botocore"):
            msg = getattr(e, "response", {}).get("Error", {}).get("Message") or str(e)
            print(f"Error de AWS ({type(e).__name__}): {msg}", file=sys.stderr)
            return 2
        raise
