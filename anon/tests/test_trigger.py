"""Lambda de trigger: descubrimiento por marcador, huella, estado, locks, reintentos, lotes por tags y lanzamiento del job."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from botocore.exceptions import ClientError

from cg3.buckets import Names
from cg3anon import configs, discovery, state
from cg3anon.handler import lambda_handler
from cg3anon.plan import parse_plan
from cg3anon.store import LocalStore
from cg3anon.trigger import run_cycle
from tests.common import example_config

N = Names("acme-lake", "dev")
ART, STG, LAND, LOGS, ANA = (N.bucket(r) for r in ("artifacts", "staging", "landing", "logs_qa", "analytics"))
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
ROLE = "arn:aws:iam::111111111111:role/cg3-anon-job-acme-lake-dev"
TOPIC = "arn:aws:sns:us-east-1:111111111111:cg3-anon-alerts-acme-lake-dev"


class FakeGlue:
    def __init__(self, block=None, fail_create=False):
        self.jobs, self.runs, self.block, self.fail_create = {}, [], block, fail_create

    def get_job(self, JobName):
        if JobName not in self.jobs:
            raise ClientError({"Error": {"Code": "EntityNotFoundException"}}, "GetJob")
        return {"Job": self.jobs[JobName]}

    def create_job(self, **kw):
        if self.fail_create:
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "CreateJob")
        self.jobs[kw["Name"]] = kw

    def start_job_run(self, **kw):
        if self.block:
            raise ClientError({"Error": {"Code": self.block}}, "StartJobRun")
        self.runs.append(kw)
        return {"JobRunId": f"jr_{len(self.runs)}"}


def cfg_text(cfg: dict) -> str:
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cg3trig-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = LocalStore(self.root)
        self.glue = FakeGlue()

    def put_config(self, cfg=None, nombre=None):
        cfg = cfg or example_config()
        self.store.put_text(ART, f"{configs.CONFIG_PREFIX}{nombre or cfg['nombre']}/config.yaml", cfg_text(cfg))
        return cfg

    def put_partition(self, periodo="2025-06-01", bucket=STG, prefix="clientes_360", marker="_SUCCESS", files=("part-0.parquet",)):
        base = f"{prefix}/periodo={periodo}"
        for f in files:
            self.store.put_text(bucket, f"{base}/{f}", "datos")
        if marker:
            self.store.put_text(bucket, f"{base}/{marker}", "")
        return base

    def cycle(self, **kw):
        kw.setdefault("enabled_layers", ("staging",))
        kw.setdefault("now", NOW)
        return run_cycle(project="acme-lake", env="dev", store=self.store, glue=self.glue, role_arn=ROLE, alerts_topic_arn=TOPIC, **kw)

    def logs(self, key):
        return self.store.get_text(LOGS, key)


class LaunchTest(Base):
    def test_launches_a_run_with_a_valid_plan(self):
        self.put_config()
        self.put_partition()
        s = self.cycle()
        self.assertEqual(len(s["runs"]), 1, s)
        run = s["runs"][0]
        self.assertTrue(run["job"].startswith("cg3_anon_"))
        self.assertEqual(run["particiones"], [("clientes_360", "periodo=2025-06-01")])
        plan = parse_plan(self.logs(f"cg3/anon/batches/{run['run_id']}/plan.json"))
        it = plan.items[0]
        self.assertEqual((it.layer, it.source_bucket, it.target_bucket, it.target_prefix),
                         ("staging", STG, ANA, "clientes_360/periodo=2025-06-01"))
        self.assertEqual((plan.secret_name, plan.metrics_db), (N.anon_secret, N.anon_metrics_db))
        self.assertEqual(set(plan.buckets), {"staging", "analytics", "logs_qa"})            # landing no está habilitada
        self.assertEqual(plan.alerts_topic_arn, TOPIC)
        self.assertTrue(it.config_version_id)
        launch = json.loads(self.logs(f"cg3/anon/batches/{run['run_id']}/launch.json"))
        self.assertEqual(launch["job_run_id"], "jr_1")

    def test_glue_job_is_created_without_spark_ui_and_with_owner_tags(self):
        self.put_config()
        self.put_partition()
        s = self.cycle()
        job = self.glue.jobs[s["runs"][0]["job"]]
        args = job["DefaultArguments"]
        self.assertEqual(args["--enable-spark-ui"], "false")
        self.assertNotIn("--spark-event-logs-path", args)
        self.assertEqual(job["Command"]["ScriptLocation"], f"s3://{ART}/cg3/code/anon/cg3_anon.py")
        self.assertEqual(args["--extra-py-files"], f"s3://{ART}/cg3/code/anon/cg3anon.zip")
        self.assertEqual(job["Role"], ROLE)
        self.assertEqual(job["Tags"]["cg3:project"], "acme-lake")
        self.assertEqual(job["Tags"]["centro_costo"], "CC-0001")
        run = self.glue.runs[0]
        self.assertEqual((run["WorkerType"], run["NumberOfWorkers"], run["Timeout"]), ("G.1X", 4, 60))

    def test_state_lock_and_attempt_are_recorded(self):
        self.put_config()
        self.put_partition()
        self.cycle()
        self.assertTrue(self.store.get_text(LOGS, state.lock_key("clientes_360", "periodo=2025-06-01")))
        a = json.loads(self.logs(state.attempts_key("clientes_360", "periodo=2025-06-01")))
        self.assertEqual(a["attempts"], 1)

    def test_partition_without_marker_is_not_ready(self):
        self.put_config()
        self.put_partition(marker=None)
        s = self.cycle()
        self.assertEqual((s["runs"], s["anonimizaciones"]["clientes_360"]["omitidas"]), ([], {"no_lista": 1}))

    def test_several_partitions_go_in_one_run(self):
        self.put_config()
        for d in ("2025-06-01", "2025-06-02", "2025-06-03"):
            self.put_partition(d)
        s = self.cycle()
        self.assertEqual((len(s["runs"]), len(s["runs"][0]["particiones"])), (1, 3))
        self.assertEqual(len(parse_plan(self.logs(f"cg3/anon/batches/{s['runs'][0]['run_id']}/plan.json")).items), 3)

    def test_nothing_to_do(self):
        s = self.cycle()
        self.assertEqual((s["runs"], s["blocked"], s["config_errors"]), ([], [], []))


class IdempotencyTest(Base):
    def done(self, cfg, fp, version, kv=1, pk="periodo=2025-06-01"):
        self.store.put_text(LOGS, state.state_key("clientes_360", pk), json.dumps(
            {"estado": "SUCCEEDED", "fingerprint": fp, "config_version_id": version, "key_version": kv}))

    def fingerprint_and_version(self, pk_prefix="clientes_360/periodo=2025-06-01"):
        meta = self.store.head(STG, f"{pk_prefix}/_SUCCESS")
        text = self.store.get_text(ART, f"{configs.CONFIG_PREFIX}clientes_360/config.yaml")
        import hashlib
        return discovery.marker_fingerprint(meta), hashlib.md5(text.encode()).hexdigest()

    def test_done_partitions_are_skipped_and_stale_attempts_cleared(self):
        cfg = self.put_config()
        self.put_partition()
        fp, ver = self.fingerprint_and_version()
        self.done(cfg, fp, ver)
        self.store.put_text(LOGS, state.attempts_key("clientes_360", "periodo=2025-06-01"), json.dumps(
            {"fingerprint": fp, "attempts": 2, "last_attempt": "2026-11-17T11:00:00Z"}))
        s = self.cycle()
        self.assertEqual((s["runs"], s["anonimizaciones"]["clientes_360"]["omitidas"]), ([], {"sin_cambios": 1}))
        self.assertIsNone(self.logs(state.attempts_key("clientes_360", "periodo=2025-06-01")))

    def test_rewritten_marker_new_config_or_new_key_version_reprocess(self):
        cfg = self.put_config()
        self.put_partition()
        fp, ver = self.fingerprint_and_version()
        self.done(cfg, fp, ver)
        self.assertEqual(self.cycle()["runs"], [])
        self.store.put_text(STG, "clientes_360/periodo=2025-06-01/_SUCCESS", "reescrito")             # la curación reprocesó
        self.assertEqual(len(self.cycle()["runs"]), 1)
        fp2, _ = self.fingerprint_and_version()
        self.done(cfg, fp2, ver)
        self.glue.runs.clear()
        self.assertEqual(self.cycle(now=NOW + timedelta(days=1))["runs"], [])
        cfg["descripcion"] = "cambió la config"                                                          # otra versión de config
        self.put_config(cfg)
        self.assertEqual(len(self.cycle(now=NOW + timedelta(days=1))["runs"]), 1)
        _, ver2 = self.fingerprint_and_version()
        self.done(cfg, fp2, ver2, kv=1)
        self.assertEqual(self.cycle(now=NOW + timedelta(days=2))["runs"], [])
        cfg["privacy"]["key_version"] = 2                                                                # rotación de llave
        self.put_config(cfg)
        self.assertEqual(len(self.cycle(now=NOW + timedelta(days=3))["runs"]), 1)


class RetriesAndLocksTest(Base):
    def test_backoff_and_max_attempts(self):
        self.put_config()
        self.put_partition()
        self.assertEqual(len(self.cycle()["runs"]), 1)                                                   # intento 1
        again = self.cycle(now=NOW + timedelta(minutes=5))
        self.assertEqual(again["anonimizaciones"]["clientes_360"]["omitidas"], {"espera_reintento": 1})
        for i in range(2, 4):                                                                              # intentos 2 y 3
            self.store.delete(LOGS, state.lock_key("clientes_360", "periodo=2025-06-01"))
            self.assertEqual(len(self.cycle(now=NOW + timedelta(hours=i))["runs"]), 1)
        self.store.delete(LOGS, state.lock_key("clientes_360", "periodo=2025-06-01"))
        final = self.cycle(now=NOW + timedelta(hours=9))
        self.assertEqual(final["anonimizaciones"]["clientes_360"]["omitidas"], {"max_intentos": 1})

    def test_a_live_lock_prevents_a_second_launch_and_a_stale_one_does_not(self):
        self.put_config()
        self.put_partition()
        lk = state.lock_key("clientes_360", "periodo=2025-06-01")
        self.store.put_text(LOGS, lk, json.dumps({"run_id": "otro", "created_at": "2026-11-17T11:50:00Z"}))
        s = self.cycle()
        self.assertEqual((s["runs"], s["anonimizaciones"]["clientes_360"]["omitidas"]), ([], {"lock_vigente": 1}))
        self.assertEqual(self.glue.runs, [])
        self.store.put_text(LOGS, lk, json.dumps({"run_id": "viejo", "created_at": "2026-11-17T01:00:00Z"}))   # job caído hace horas
        self.assertEqual(len(self.cycle()["runs"]), 1)

    def test_launch_blocked_releases_locks_and_records_no_attempt(self):
        self.put_config()
        self.put_partition()
        self.glue = FakeGlue(block="ConcurrentRunsExceededException")
        s = self.cycle()
        self.assertEqual((s["runs"], s["blocked"][0]["motivo"]), ([], "ConcurrentRunsExceededException"))
        self.assertIsNone(self.logs(state.lock_key("clientes_360", "periodo=2025-06-01")))
        self.assertIsNone(self.logs(state.attempts_key("clientes_360", "periodo=2025-06-01")))
        self.glue = FakeGlue()
        self.assertEqual(len(self.cycle()["runs"]), 1)                                                   # el siguiente ciclo lo toma

    def test_unexpected_glue_failure_releases_locks(self):
        self.put_config()
        self.put_partition()
        self.glue = FakeGlue(fail_create=True)
        s = self.cycle()
        self.assertIn("AccessDeniedException", s["runs"][0]["error"])
        self.assertIsNone(self.logs(state.lock_key("clientes_360", "periodo=2025-06-01")))


class RevisionHardeningTest(Base):
    """Hallazgos de la revisión de seguridad independiente (docs/13 §12)."""

    def test_two_launches_in_the_same_second_get_different_run_ids_and_plans(self):
        self.put_config()
        self.put_partition()
        a = self.cycle()["runs"][0]["run_id"]
        self.store.delete(LOGS, state.lock_key("clientes_360", "periodo=2025-06-01"))
        self.store.delete(LOGS, state.attempts_key("clientes_360", "periodo=2025-06-01"))
        b = self.cycle()["runs"][0]["run_id"]                                                      # mismo `now`
        self.assertNotEqual(a, b)
        for r in (a, b):
            self.assertTrue(self.logs(f"cg3/anon/batches/{r}/plan.json"))                          # ninguno pisó el plan del otro

    def test_the_lock_uses_the_longest_timeout_of_the_batch(self):
        short = self.put_config(self.other_cfg("corta", timeout_min=30))
        self.put_partition(prefix="corta")
        long_ = self.put_config(self.other_cfg("larga", timeout_min=120))
        self.put_partition(prefix="larga")
        old = "2026-11-17T11:10:00Z"                                                              # hace 50 min: vencido para 30+10, vivo para 120+10
        self.store.put_text(LOGS, state.lock_key("corta", "periodo=2025-06-01"), json.dumps({"run_id": "viva", "created_at": old}))
        s = self.cycle()
        self.assertEqual(s["anonimizaciones"]["corta"]["omitidas"], {"lock_vigente": 1})
        self.assertEqual(s["runs"][0]["particiones"], [("larga", "periodo=2025-06-01")])
        self.assertTrue(short and long_)

    def other_cfg(self, nombre, **compute):
        c = example_config()
        c.update(nombre=nombre)
        c["source"]["prefix"] = nombre
        c["target"] = {"prefix": nombre, "catalog": {"table": nombre}}
        c["compute"] = {"worker_type": "G.1X", "max_workers": 4, **compute}
        return c

    def test_oversized_and_malformed_configs_are_rejected_without_stopping_the_cycle(self):
        self.put_config()
        self.put_partition()
        big = example_config()
        big["nombre"], big["descripcion"] = "enorme", "x" * (configs.MAX_CONFIG_BYTES + 10)
        self.put_config(big)
        bad = example_config()
        bad["nombre"], bad["compute"] = "mal_compute", {"max_workers": "muchos"}
        self.put_config(bad)
        s = self.cycle()
        self.assertEqual(len(s["runs"]), 1)                                                         # la válida sigue
        text = "\n".join(s["config_errors"])
        self.assertIn("pesa", text)
        self.assertIn("compute.max_workers", text)

    def test_two_configs_cannot_share_a_catalog_table(self):
        self.put_config()
        dup = example_config()
        dup["nombre"], dup["source"]["prefix"], dup["target"]["prefix"] = "copia", "otra", "otra_salida"
        self.put_config(dup)                                                                        # misma tabla `clientes_360`
        os.utime(f"{self.root}/{ART}/{configs.CONFIG_PREFIX}clientes_360/config.yaml", (1_700_000_000, 1_700_000_000))
        ok, errors = configs.load_configs(self.store, ART, "acme-lake", "dev", {"staging"})
        self.assertEqual([e["cfg"]["nombre"] for e in ok], ["clientes_360"])
        self.assertIn("la tabla 'clientes_360' ya la usa", errors[0])


class GroupingAndLimitsTest(Base):
    def other(self, nombre, **tags):
        c = example_config()
        c["nombre"] = nombre
        c["target"] = {"prefix": nombre, "catalog": {"table": nombre}}
        c["source"]["prefix"] = nombre
        c["tags"].update(tags)
        self.put_config(c)
        return c

    def test_different_tags_make_different_jobs_and_runs(self):
        self.put_config()
        self.put_partition()
        self.other("ventas_360", centro_costo="CC-0002")
        self.put_partition(prefix="ventas_360")
        s = self.cycle()
        self.assertEqual(len(s["runs"]), 2)
        self.assertEqual(len({r["job"] for r in s["runs"]}), 2)
        self.assertEqual(len(self.glue.jobs), 2)

    def test_same_tags_share_job_and_run(self):
        self.put_config()
        self.put_partition()
        self.other("ventas_360")
        self.put_partition(prefix="ventas_360")
        s = self.cycle()
        self.assertEqual((len(s["runs"]), len(s["runs"][0]["particiones"])), (1, 2))

    def test_runs_are_split_by_max_partitions_and_limited_per_cycle(self):
        self.put_config()
        for d in range(1, 8):
            self.put_partition(f"2025-06-0{d}")
        settings = configs.load_settings(self.store, ART)
        settings["batching"].update(max_partitions_per_run=3, max_runs_per_tag_group=2)
        s = self.cycle(settings=settings)
        self.assertEqual([len(r["particiones"]) for r in s["runs"]], [3, 3])
        self.assertEqual(s["blocked"], [{"group": s["blocked"][0]["group"], "items": 1, "motivo": "limite_de_ciclo_o_grupo"}])
        # lo que quedó sin lanzar tiene su lock liberado: el siguiente ciclo lo toma
        nxt = self.cycle(settings=settings, now=NOW + timedelta(hours=1))
        self.assertEqual(sum(len(r["particiones"]) for r in nxt["runs"]), 1)

    def test_settings_file_overrides_defaults(self):
        self.store.put_text(ART, configs.SETTINGS_KEY, "retry:\n  max_attempts: 1\nbatching:\n  max_partitions_per_run: 2\n")
        st = configs.load_settings(self.store, ART)
        self.assertEqual((st["retry"]["max_attempts"], st["retry"]["backoff_minutes"], st["batching"]["max_partitions_per_run"]), (1, 30, 2))

    def test_compute_comes_from_the_items(self):
        c = self.put_config()
        c["compute"] = {"worker_type": "G.2X", "max_workers": 8, "timeout_min": 30}
        self.put_config(c)
        self.put_partition()
        self.cycle()
        r = self.glue.runs[0]
        self.assertEqual((r["WorkerType"], r["NumberOfWorkers"], r["Timeout"]), ("G.2X", 8, 30))


class EventsAndManualRunsTest(Base):
    def setUp(self):
        super().setUp()
        self.put_config()
        for d in ("2025-06-01", "2025-06-02"):
            self.put_partition(d)

    def test_marker_event_evaluates_only_that_partition(self):
        s = self.cycle(marker_event=(STG, "clientes_360/periodo=2025-06-02/_SUCCESS"))
        self.assertEqual(s["runs"][0]["particiones"], [("clientes_360", "periodo=2025-06-02")])

    def test_events_that_do_not_belong_are_ignored(self):
        for ev in [(STG, "otra_cosa/periodo=2025-06-01/_SUCCESS"), (STG, "clientes_360/periodo=2025-06-01/part-0.parquet"),
                   (STG, "clientes_360/periodo=2025-06-01/_CG3_SUCCESS"), (LAND, "clientes_360/periodo=2025-06-01/_SUCCESS"),
                   (STG, "clientes_360/anio=2025/_SUCCESS"), (STG, "clientes_360/_SUCCESS")]:
            s = self.cycle(marker_event=ev)
            self.assertEqual(s["runs"], [], ev)

    def test_manual_force_reruns_a_done_partition_and_dry_run_changes_nothing(self):
        self.cycle()
        self.glue.runs.clear()
        live = self.cycle(only="clientes_360", partition_key="periodo=2025-06-01", force=True, now=NOW + timedelta(minutes=1))
        self.assertEqual((live["runs"], live["anonimizaciones"]["clientes_360"]["omitidas"]), ([], {"lock_vigente": 1}))   # el job sigue
        for pk in ("periodo=2025-06-01", "periodo=2025-06-02"):
            self.store.delete(LOGS, state.lock_key("clientes_360", pk))                                  # el job terminó y liberó
        self.assertEqual(self.cycle(only="clientes_360", partition_key="periodo=2025-06-01", force=True,
                                    now=NOW + timedelta(minutes=1))["runs"][0]["particiones"],
                         [("clientes_360", "periodo=2025-06-01")])
        self.assertEqual(self.glue.runs[-1]["Arguments"]["--env"], "dev")
        before = sorted(p.as_posix() for p in Path(self.root).rglob("*") if p.is_file())
        n = len(self.glue.runs)
        d = self.cycle(only="clientes_360", force=True, dry_run=True, now=NOW + timedelta(hours=2))
        self.assertTrue(d["runs"][0]["dry_run"])
        self.assertEqual((len(self.glue.runs), sorted(p.as_posix() for p in Path(self.root).rglob("*") if p.is_file())), (n, before))

    def test_manual_run_of_an_unknown_name_does_nothing(self):
        self.assertEqual(self.cycle(only="no_existe")["runs"], [])


class DiscoveryTest(Base):
    def test_two_level_partitions_and_unpartitioned_datasets(self):
        c = example_config()
        c["source"].update(partitions=["anio", "mes"], prefix="ventas")
        c["nombre"], c["target"] = "ventas", {"prefix": "ventas", "catalog": {"table": "ventas"}}
        self.put_config(c)
        for a, m in (("2025", "05"), ("2025", "06"), ("2026", "01")):
            self.store.put_text(STG, f"ventas/anio={a}/mes={m}/_SUCCESS", "")
            self.store.put_text(STG, f"ventas/anio={a}/mes={m}/p.parquet", "x")
        self.store.put_text(STG, "ventas/otra/mes=01/_SUCCESS", "")                                    # carpeta ajena: se ignora
        s = self.cycle()
        pks = sorted(p[1] for r in s["runs"] for p in r["particiones"])
        self.assertEqual(pks, ["anio=2025_mes=05", "anio=2025_mes=06", "anio=2026_mes=01"])
        c2 = example_config()
        c2["source"].update(partitions=[], prefix="catalogo")
        c2["nombre"], c2["target"] = "catalogo", {"prefix": "catalogo", "catalog": {"table": "catalogo"}}
        self.put_config(c2)
        self.store.put_text(STG, "catalogo/_SUCCESS", "")
        self.store.put_text(STG, "catalogo/p.parquet", "x")
        self.glue.runs.clear()
        s2 = self.cycle(only="catalogo", now=NOW + timedelta(hours=1))
        self.assertEqual(s2["runs"][0]["particiones"], [("catalogo", "root")])

    def test_without_marker_it_waits_for_quiet_minutes_and_follows_the_files(self):
        c = example_config()
        c["source"].update(marker="none", quiet_minutes=15)
        self.put_config(c)
        base = self.put_partition(marker=None)
        real_now = datetime.now(timezone.utc)
        self.assertEqual(self.cycle(now=real_now)["runs"], [])                                         # archivos recién escritos
        s = self.cycle(now=real_now + timedelta(minutes=20))
        self.assertEqual(len(s["runs"]), 1)
        fp1 = discovery.files_fingerprint(list(self.store.list(STG, base + "/")))
        self.store.put_text(STG, f"{base}/part-1.parquet", "mas")
        fp2 = discovery.files_fingerprint(list(self.store.list(STG, base + "/")))
        self.assertNotEqual(fp1, fp2)                                                                  # un archivo nuevo cambia la huella

    def test_force_ignores_the_quiet_period_but_needs_files(self):
        c = example_config()
        c["source"].update(marker="none")
        self.put_config(c)
        self.put_partition(marker=None)
        self.assertEqual(len(self.cycle(only="clientes_360", force=True, now=datetime.now(timezone.utc))["runs"]), 1)

    def test_partition_from_marker_key(self):
        c = example_config()
        self.assertEqual(discovery.partition_from_marker_key(c, "clientes_360/periodo=2025-06-01/_SUCCESS"),
                         {"values": {"periodo": "2025-06-01"}, "prefix": "clientes_360/periodo=2025-06-01"})
        for bad in ("x/periodo=1/_SUCCESS", "clientes_360/periodo=../_SUCCESS", "clientes_360/periodo=1/a/_SUCCESS", "clientes_360/_SUCCESS"):
            self.assertIsNone(discovery.partition_from_marker_key(c, bad), bad)


class ConfigLoadingTest(Base):
    def errs(self):
        return configs.load_configs(self.store, ART, "acme-lake", "dev", {"staging"})

    def test_invalid_configs_are_reported_without_stopping_the_others(self):
        self.put_config()
        bad = example_config()
        bad["privacy"]["key_version"] = 0
        self.put_config(bad, nombre="rota")
        self.store.put_text(ART, f"{configs.CONFIG_PREFIX}basura/config.yaml", "{ esto: [no cierra  SECRETO-EN-LA-CONFIG")
        ok, errors = self.errs()
        self.assertEqual([e["cfg"]["nombre"] for e in ok], ["clientes_360"])
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("SECRETO-EN-LA-CONFIG" not in e for e in errors), errors)                  # no se cita el contenido

    def test_folder_name_layer_and_placeholder_tags(self):
        c = example_config()
        self.put_config(c, nombre="otra_carpeta")
        l = example_config()
        l["nombre"], l["source"] = "en_landing", {"layer": "landing", "prefix": "x"}
        l["target"] = {"prefix": "en_landing", "catalog": {"table": "en_landing"}}
        self.put_config(l)
        t = example_config()
        t["nombre"], t["tags"]["owner"] = "con_tags", "CAMBIAR"
        t["target"] = {"prefix": "con_tags", "catalog": {"table": "con_tags"}}
        self.put_config(t)
        ok, errors = self.errs()
        self.assertEqual(ok, [])
        text = "\n".join(errors)
        self.assertIn("distinto de la carpeta", text)
        self.assertIn("no está habilitada", text)
        self.assertIn("valores pendientes", text)

    def test_oldest_config_wins_an_overlapping_target(self):
        a, b = example_config(), example_config()
        b["nombre"] = "copia"
        self.put_config(a)
        self.put_config(b)
        old = f"{self.root}/{ART}/{configs.CONFIG_PREFIX}clientes_360/config.yaml"
        os.utime(old, (1_700_000_000, 1_700_000_000))
        ok, errors = self.errs()
        self.assertEqual([e["cfg"]["nombre"] for e in ok], ["clientes_360"])
        self.assertIn("se solapa", errors[0])

    def test_disabled_configs_are_skipped_silently(self):
        c = example_config()
        c["enabled"] = False
        self.put_config(c)
        self.assertEqual(self.errs(), ([], []))

    def test_variables_are_substituted(self):
        c = example_config()
        c["descripcion"] = "${project}-${env}"
        self.put_config(c)
        ok, _ = self.errs()
        self.assertEqual(ok[0]["cfg"]["descripcion"], "acme-lake-dev")


class ConfigErrorAlertTest(Base):
    def setUp(self):
        super().setUp()
        self.sent = []
        bad = example_config()
        bad["privacy"]["key_version"] = 0
        self.put_config(bad, nombre="rota")

    def reconcile(self, **kw):
        return run_cycle(project="acme-lake", env="dev", store=self.store, glue=self.glue, role_arn=ROLE, alerts_topic_arn=TOPIC,
                         enabled_layers=("staging",), now=NOW, publish=lambda **m: self.sent.append(m), **kw)

    def test_a_rejected_config_is_announced_once_by_the_full_reconcile(self):
        self.assertEqual(self.reconcile()["alerta_configs"], "publicada")
        self.assertEqual(self.reconcile()["alerta_configs"], "sin_cambios")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("rota", self.sent[0]["Message"])

    def test_partial_or_dry_runs_do_not_alert(self):
        for kw in ({"dry_run": True}, {"only": "clientes_360"}, {"marker_event": (STG, "clientes_360/periodo=2025-06-01/_SUCCESS")}):
            self.assertNotIn("alerta_configs", self.reconcile(**kw))
        self.assertEqual(self.sent, [])

    def test_fixing_the_config_clears_the_state_and_a_new_error_alerts_again(self):
        self.reconcile()
        self.put_config(example_config(), nombre="rota")
        os.remove(f"{self.root}/{ART}/{configs.CONFIG_PREFIX}rota/config.yaml")
        self.assertEqual(self.reconcile()["alerta_configs"], "limpiada")
        bad = example_config()
        bad["privacy"]["key_version"] = 0
        self.put_config(bad, nombre="rota")
        self.assertEqual(self.reconcile()["alerta_configs"], "publicada")
        self.assertEqual(len(self.sent), 2)


class HandlerTest(Base):
    def setUp(self):
        super().setUp()
        self.put_config()
        self.put_partition()
        self.env = {"CG3_PROJECT": "acme-lake", "CG3_ENV": "dev", "CG3_ANON_JOB_ROLE_ARN": ROLE, "CG3_ANON_ALERTS_TOPIC_ARN": TOPIC,
                    "CG3_ANON_LAYERS": "staging"}
        for k, v in self.env.items():
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)

    def call(self, event):
        # `publish` doble: sin él el handler crea un cliente real de SNS (falla sin región configurada, como en la CI)
        return lambda_handler(event, None, store=self.store, glue=self.glue, now=NOW, publish=lambda **kw: None)

    def test_reconcile_event(self):
        self.assertEqual(len(self.call({"source": "cg3.anon.reconcile"})["runs"]), 1)

    def test_s3_marker_event_with_url_encoded_key(self):
        ev = {"detail-type": "Object Created", "detail": {"bucket": {"name": STG}, "object": {"key": "clientes_360/periodo%3D2025-06-01/_SUCCESS"}}}
        self.assertEqual(len(self.call(ev)["runs"]), 1)

    def test_manual_event(self):
        s = self.call({"nombre": "clientes_360", "dry_run": True})
        self.assertTrue(s["runs"][0]["dry_run"])

    def test_it_does_not_import_spark(self):
        """La Lambda no tiene Spark: el handler y todo lo que importa deben funcionar sin pyspark."""
        code = ("import sys; sys.path[:0] = [%r, %r]; import cg3anon.handler, cg3anon.trigger, cg3anon.configs, cg3anon.discovery;"
                "assert 'pyspark' not in sys.modules, 'importa pyspark'") % (str(Path(__file__).resolve().parents[1]),
                                                                              str(Path(__file__).resolve().parents[2] / "cli"))
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
