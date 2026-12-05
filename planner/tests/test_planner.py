import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "cli"), str(ROOT / "job")]

from cg3planner import state
from cg3.tags import job_name as tag_job_name
from cg3planner.awscron import Cron, CronError, is_due
from cg3planner.discovery import discover, fingerprint
from cg3planner.handler import lambda_handler
from cg3planner.planner import run_cycle
from cg3planner.sizing import GB, estimate_bytes, merge_sizing, pack, pick_tier, run_resources
from cg3planner.store import LocalStore
from cg3job.plan import parse_plan  # contrato con el job: el plan que emite el Planner debe ser parseable

EXAMPLE = ROOT / "examples" / "ventas_diarias.yaml"
ART, LOGS, IN, LZ = ("acme-lake-artifacts-dev", "acme-lake-logs-qa-dev", "acme-lake-input-dev",
                     "acme-lake-landing-dev")
UTC = timezone.utc


def err(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


class FakeGlue:
    def __init__(self):
        self.jobs, self.runs, self.block = {}, [], False

    def get_job(self, JobName):
        if JobName not in self.jobs:
            raise err("EntityNotFoundException")
        return {"Job": self.jobs[JobName]}

    def create_job(self, **kw):
        self.jobs[kw["Name"]] = kw

    def start_job_run(self, **kw):
        if self.block:
            raise err("ConcurrentRunsExceededException")
        self.runs.append(kw)
        return {"JobRunId": f"jr_{len(self.runs)}"}


class TestCron(unittest.TestCase):
    def test_last_fire(self):
        now = datetime(2025, 5, 31, 10, 0, tzinfo=UTC)
        self.assertEqual(Cron("cron(0 6 * * ? *)").last_fire(now), datetime(2025, 5, 31, 6, 0, tzinfo=UTC))
        self.assertEqual(Cron("cron(0 12 * * ? *)").last_fire(now), datetime(2025, 5, 30, 12, 0, tzinfo=UTC))
        self.assertEqual(Cron("cron(0/15 * * * ? *)").last_fire(now), now)

    def test_timezone(self):
        now = datetime(2025, 5, 31, 10, 0, tzinfo=UTC)               # 06:00 en Santiago (UTC-4)
        self.assertEqual(Cron("cron(0 6 * * ? *)").last_fire(now, "America/Santiago"), now)

    def test_weekday_and_names(self):
        now = datetime(2025, 5, 31, 10, 0, tzinfo=UTC)               # sábado
        self.assertEqual(Cron("cron(0 6 ? * MON *)").last_fire(now), datetime(2025, 5, 26, 6, 0, tzinfo=UTC))
        self.assertEqual(Cron("cron(0 6 ? * 2 *)").last_fire(now), datetime(2025, 5, 26, 6, 0, tzinfo=UTC))
        self.assertEqual(Cron("cron(0 6 1 * ? *)").last_fire(now), datetime(2025, 5, 1, 6, 0, tzinfo=UTC))

    def test_invalid(self):
        for bad in ("rate(5 minutes)", "cron(0 6 * * *)", "cron(0 6 1 * MON *)", "cron(61 6 * * ? *)"):
            with self.assertRaises(CronError):
                Cron(bad)

    def test_is_due(self):
        now = datetime(2025, 5, 31, 10, 0, tzinfo=UTC)
        sch = {"cron": "cron(0 6 * * ? *)", "timezone": "UTC", "enabled": True}
        self.assertTrue(is_due(sch, None, now))
        self.assertTrue(is_due(sch, datetime(2025, 5, 30, 8, 0, tzinfo=UTC), now))
        self.assertFalse(is_due(sch, datetime(2025, 5, 31, 6, 30, tzinfo=UTC), now))
        self.assertFalse(is_due({**sch, "enabled": False}, None, now))


class TestSizing(unittest.TestCase):
    def test_estimate_and_tiers(self):
        sz = merge_sizing(None)
        self.assertEqual(estimate_bytes([{"key": "a.csv.gz", "size": 100}, {"key": "b.parquet", "size": 10}], sz), 630)
        self.assertEqual(pick_tier(1 * GB, sz), ("G.1X", 2))
        self.assertEqual(pick_tier(10 * GB, sz), ("G.1X", 20))
        self.assertEqual(pick_tier(100 * GB, sz), ("G.2X", 60))
        self.assertEqual(pick_tier(1000 * GB, sz), ("G.4X", 100))

    def test_resources_caps(self):
        sz = merge_sizing(None)
        self.assertEqual(run_resources(100 * GB, 400, None, sz), ("G.2X", 60))
        self.assertEqual(run_resources(100 * GB, 400, {"max_workers": 10}, sz), ("G.2X", 10))
        self.assertEqual(run_resources(10 * GB, 4, None, sz), ("G.1X", 2))        # pocos archivos -> pocos workers
        self.assertEqual(run_resources(10 * GB, 400, {"worker_type": "G.2X"}, sz)[0], "G.2X")

    def test_pack_limits_and_priority(self):
        sz = merge_sizing({"batching": {"max_tables": 3, "max_gb": 5}})
        items = [{"tabla": f"t{i}", "partition_key": "p", "est_bytes": GB, "prio": 1} for i in range(7)]
        bins = pack(items, sz)
        self.assertEqual([len(b) for b in bins], [3, 3, 1])
        items = [{"tabla": "a", "partition_key": "p", "est_bytes": 4 * GB, "prio": 1},
                 {"tabla": "b", "partition_key": "p", "est_bytes": 2 * GB, "prio": 1}]
        self.assertEqual(len(pack(items, sz)), 2)                                  # 4+2 > 5 GB
        items = [{"tabla": "n", "partition_key": "p", "est_bytes": GB, "prio": 1},
                 {"tabla": "h", "partition_key": "p", "est_bytes": GB, "prio": 0}]
        self.assertEqual(pack(items, merge_sizing({"batching": {"max_tables": 1}}))[0][0]["tabla"], "h")


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.store = LocalStore(self.root)
        self.glue = FakeGlue()
        self.now = datetime.now(UTC)
        os.environ.update(CG3_PROJECT="acme-lake", CG3_ENV="dev", CG3_GLUE_ROLE_ARN="arn:aws:iam::1:role/r")
        os.environ.pop("CG3_BUCKETS", None)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def cfg(self, tabla="ventas_diarias", **tags):
        c = yaml.safe_load(EXAMPLE.read_text().replace("${env}", "dev"))
        c["tabla"] = tabla
        c["source"]["prefix"] = f"{tabla}/"
        c["target"]["prefix"] = f"{tabla}/"
        c["tags"].update(tags)
        return c

    def deploy(self, cfg):
        self.store.put_text(ART, f"cg3/config/ingestas/{cfg['tabla']}/config.yaml", yaml.safe_dump(cfg, sort_keys=False))

    def put(self, tabla, folder, name, content="x" * 100, age_min=120):
        p = Path(self.root) / IN / tabla / folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        t = (datetime.now(UTC) - timedelta(minutes=age_min)).timestamp()
        os.utime(p, (t, t))

    def partition(self, tabla, folder="20250531", n=2, ready=True, **kw):
        for i in range(n):
            self.put(tabla, folder, f"part-{i}.csv.gz", **kw)
        if ready:
            self.put(tabla, folder, "_SUCCESS", "")

    def cycle(self, **kw):
        kw.setdefault("now", self.now)
        return run_cycle(env="dev", project="acme-lake", store=self.store, glue=self.glue, role_arn="arn:aws:iam::1:role/r", **kw)


class TestDiscovery(Base):
    def test_partitions_marker_and_filters(self):
        cfg = self.cfg()
        self.partition("ventas_diarias", "20250531")
        self.partition("ventas_diarias", "20250601", ready=False)           # sin _SUCCESS
        self.put("ventas_diarias", "20250531", "notas.pdf")                  # no coincide con include_glob
        self.put("ventas_diarias", "fuera", "x.csv.gz")                      # fuera de layout
        parts, stats = discover(self.store, IN, cfg, self.now)
        by = {p["partition_key"]: p for p in parts}
        self.assertTrue(by["20250531"]["ready"])
        self.assertFalse(by["20250601"]["ready"])
        self.assertEqual(len(by["20250531"]["files"]), 2)
        self.assertEqual(by["20250531"]["values"], {"periodo": "2025-05-31"})
        self.assertEqual((stats["ignorados"], stats["fuera_de_layout"]), (1, 1))

    def test_quiet_window(self):
        cfg = self.cfg()
        del cfg["source"]["ready_marker"]
        self.put("ventas_diarias", "20250531", "a.csv.gz", age_min=5)
        self.put("ventas_diarias", "20250601", "a.csv.gz", age_min=60)
        by = {p["partition_key"]: p["ready"] for p in discover(self.store, IN, cfg, self.now)[0]}
        self.assertEqual(by, {"20250531": False, "20250601": True})

    def test_fingerprint_changes(self):
        a = [{"key": "k1", "size": 1, "etag": "e"}]
        self.assertEqual(fingerprint(a), fingerprint(list(a)))
        self.assertNotEqual(fingerprint(a), fingerprint([{"key": "k1", "size": 2, "etag": "e"}]))


class TestCycle(Base):
    def test_groups_by_tags_and_batches(self):
        for t, tags in (("t1", {}), ("t2", {}), ("t3", {"centro_costo": "cc-otro"})):
            self.deploy(self.cfg(t, **tags))
            self.partition(t)
        s = self.cycle(alerts_topic_arn="arn:aws:sns:us-east-1:1:cg3-alerts-dev")
        self.assertEqual(len(s["runs"]), 2)
        self.assertEqual(len(self.glue.jobs), 2)
        by = {tuple(sorted(x[0] for x in r["tables"])): r for r in s["runs"]}
        self.assertIn(("t1", "t2"), by)                                          # mismo grupo -> un lote
        self.assertIn(("t3",), by)
        self.assertNotEqual(by[("t1", "t2")]["job"], by[("t3",)]["job"])
        job = self.glue.jobs[by[("t3",)]["job"]]
        self.assertEqual(job["Tags"]["centro_costo"], "cc-otro")                 # tags fijos en el recurso job
        self.assertEqual((job["Tags"]["cg3:project"], job["Tags"]["cg3:env"]), ("acme-lake", "dev"))
        self.assertEqual(job["GlueVersion"], "5.0")
        run = next(r for r in self.glue.runs if r["JobName"] == by[("t1", "t2")]["job"])
        self.assertEqual(run["Arguments"]["--run_id"], by[("t1", "t2")]["run_id"])

        # contrato: el job debe poder leer el plan que emitió el Planner
        plan_text = self.store.get_text(LOGS, f"cg3/batches/{by[('t1', 't2')]['run_id']}/plan.json")
        plan = parse_plan(plan_text)
        self.assertEqual({i.tabla for i in plan.items}, {"t1", "t2"})
        self.assertEqual(plan.items[0].values, {"periodo": "2025-05-31"})
        self.assertEqual(plan.items[0].source_bucket, IN)
        self.assertEqual(plan.threads, 2)
        self.assertEqual(plan.alerts_topic_arn, "arn:aws:sns:us-east-1:1:cg3-alerts-dev")
        self.assertEqual((plan.mode, plan.worker_type, plan.workers), ("lote", "G.1X", 2))
        # locks, intentos y última ejecución
        self.assertIsNotNone(self.store.get_text(LOGS, "cg3/locks/t1/20250531.lock"))
        self.assertIsNotNone(state.get_last_launch(self.store, LOGS, "t1"))
        self.assertEqual(json.loads(self.store.get_text(LOGS, "cg3/state/t1/_attempts/20250531.json"))["attempts"], 1)

    def test_not_relaunched_while_locked_and_gate_closed(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        self.assertEqual(len(self.cycle()["runs"]), 1)
        s2 = self.cycle()                                                        # job en curso: la tabla sigue evaluable
        self.assertEqual(s2["runs"], [])                                         # pero el backoff/lock impiden relanzar
        self.assertEqual(s2["tables"]["t1"]["omitidas"], {"espera_reintento": 1})
        s3 = self.cycle(ignore_gate=True)                                        # sin gate: igual no relanza
        self.assertEqual(s3["runs"], [])

    def test_success_skips_unchanged_and_new_files_reprocess(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        self.cycle()
        parts, _ = discover(self.store, IN, self.cfg("t1"), self.now)
        state.release_lock(self.store, LOGS, "t1", "20250531")
        self.store.put_text(LOGS, "cg3/state/t1/20250531.json", json.dumps({"fingerprint": parts[0]["fingerprint"]}))
        s = self.cycle(ignore_gate=True)
        self.assertEqual(s["runs"], [])
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"sin_cambios": 1})
        self.put("t1", "20250531", "part-9.csv.gz")                              # llega un archivo nuevo
        s = self.cycle(ignore_gate=True)
        self.assertEqual(len(s["runs"]), 1)

    def test_retry_backoff_and_max_attempts(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        t = self.now
        self.cycle(now=t)                                                        # intento 1 (el job "falla": sin manifiesto)
        state.release_lock(self.store, LOGS, "t1", "20250531")
        s = self.cycle(now=t + timedelta(minutes=15), ignore_gate=True)
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"espera_reintento": 1})
        for k in (2, 3):
            s = self.cycle(now=t + timedelta(minutes=61 * (k - 1)), ignore_gate=True)
            self.assertEqual(len(s["runs"]), 1, k)
            state.release_lock(self.store, LOGS, "t1", "20250531")
        s = self.cycle(now=t + timedelta(hours=10), ignore_gate=True)
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"max_intentos": 1})
        self.put("t1", "20250531", "nuevo.csv.gz")                               # archivos cambian -> intentos se reinician
        self.assertEqual(len(self.cycle(now=t + timedelta(hours=10), ignore_gate=True)["runs"]), 1)

    def test_retry_happens_outside_cron_window(self):
        """Regresión: tras lanzar, la ventana del cron se cierra; los reintentos no deben esperar al próximo disparo."""
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        t = self.now
        self.assertEqual(len(self.cycle(now=t)["runs"]), 1)                              # intento 1 (el job falla)
        state.release_lock(self.store, LOGS, "t1", "20250531")
        s = self.cycle(now=t + timedelta(minutes=15))                                    # sin ignore_gate
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"espera_reintento": 1})         # evaluada, en backoff
        self.assertIsNotNone(self.store.get_text(LOGS, "cg3/state/t1/_retry.json"))      # sigue abierta
        s = self.cycle(now=t + timedelta(minutes=61))
        self.assertEqual(len(s["runs"]), 1)                                              # intento 2, misma ventana
        state.release_lock(self.store, LOGS, "t1", "20250531")
        parts, _ = discover(self.store, IN, self.cfg("t1"), self.now)
        self.store.put_text(LOGS, "cg3/state/t1/20250531.json", json.dumps({"fingerprint": parts[0]["fingerprint"]}))
        s = self.cycle(now=t + timedelta(minutes=130))                                   # el job tuvo éxito: se resuelve
        self.assertEqual(s["runs"], [])
        self.assertIsNone(self.store.get_text(LOGS, "cg3/state/t1/_retry.json"))         # bandera cerrada
        self.assertEqual(self.cycle(now=t + timedelta(minutes=145))["tables"]["t1"]["estado"], "fuera_de_ventana")

    def test_retry_flag_closes_when_attempts_exhausted(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        t = self.now
        for k in range(3):
            self.assertEqual(len(self.cycle(now=t + timedelta(minutes=61 * k))["runs"]), 1)
            state.release_lock(self.store, LOGS, "t1", "20250531")
        s = self.cycle(now=t + timedelta(hours=5))
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"max_intentos": 1})
        self.assertIsNone(self.store.get_text(LOGS, "cg3/state/t1/_retry.json"))

    def test_live_lock_is_reported_not_silent(self):
        """Hallado en AWS real: un lock vigente impedía lanzar sin decir por qué."""
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        self.store.put_text(LOGS, "cg3/locks/t1/20250531.lock", json.dumps(
            {"run_id": "otro", "created_at": self.now.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        s = self.cycle()
        self.assertEqual(s["runs"], [])
        self.assertEqual(s["tables"]["t1"]["omitidas"], {"lock_vigente": 1})

    def test_stale_lock_is_replaced(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        old = self.now - timedelta(hours=6)
        self.store.put_text(LOGS, "cg3/locks/t1/20250531.lock", json.dumps({"run_id": "x", "created_at": old.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        self.assertEqual(len(self.cycle()["runs"]), 1)

    def test_dedicated_for_big_or_flagged(self):
        small, big, flagged = self.cfg("tab_s"), self.cfg("tab_b"), self.cfg("tab_f")
        flagged["compute"]["dedicated_run"] = True
        for c in (small, big, flagged):
            self.deploy(c)
        self.partition("tab_s", n=1)
        self.partition("tab_b", n=1)
        self.partition("tab_f", n=1)
        sz = merge_sizing({"batching": {"dedicated_above_gb": 300 / GB}})        # umbral de 300 bytes estimados
        self.put("tab_s", "20250531", "part-0.csv.gz", "x" * 10)                     # 10x6=60 bytes: pequeña
        s = self.cycle(sizing=sz)
        modes = {r["tables"][0][0]: r["mode"] for r in s["runs"] if len(r["tables"]) == 1}
        self.assertEqual(modes["tab_b"], "dedicada")
        self.assertEqual(modes["tab_f"], "dedicada")

    def test_concurrency_block_releases_locks(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        self.glue.block = True
        s = self.cycle()
        self.assertEqual(s["runs"], [])
        self.assertEqual(s["blocked"][0]["motivo"], "ConcurrentRunsExceededException")
        self.assertIsNone(self.store.get_text(LOGS, "cg3/locks/t1/20250531.lock"))
        self.assertIsNone(state.get_last_launch(self.store, LOGS, "t1"))         # no consume la ventana
        self.glue.block = False
        self.assertEqual(len(self.cycle()["runs"]), 1)

    def test_limits_per_cycle_and_priority(self):
        sz = merge_sizing({"batching": {"max_runs_per_cycle": 1, "max_tables": 1}})
        low, high = self.cfg("low"), self.cfg("high")
        high["compute"]["priority"] = "alta"
        low["compute"]["priority"] = "baja"
        for c in (low, high):
            self.deploy(c)
            self.partition(c["tabla"])
        s = self.cycle(sizing=sz)
        self.assertEqual([r["tables"][0][0] for r in s["runs"]], ["high"])
        self.assertEqual(len(s["blocked"]), 1)

    def test_bad_config_does_not_stop_others(self):
        self.store.put_text(ART, "cg3/config/ingestas/rota/config.yaml", "tabla: rota\n")
        self.deploy(self.cfg("ok"))
        self.partition("ok")
        s = self.cycle()
        self.assertEqual(len(s["runs"]), 1)
        self.assertEqual(len(s["config_errors"]), 1)

    def test_dry_run_does_not_clear_stale_attempts(self):
        """Hallado en AWS real: `estimate` (dry-run) borraba el estado de intentos de una partición ya ingestada."""
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        self.cycle()                                                                # intento 1
        state.release_lock(self.store, LOGS, "t1", "20250531")
        parts, _ = discover(self.store, IN, self.cfg("t1"), self.now)
        self.store.put_text(LOGS, "cg3/state/t1/20250531.json", json.dumps({"fingerprint": parts[0]["fingerprint"]}))
        self.cycle(dry_run=True, ignore_gate=True)
        self.assertIsNotNone(self.store.get_text(LOGS, "cg3/state/t1/_attempts/20250531.json"))   # dry-run no escribe
        self.cycle(ignore_gate=True)
        self.assertIsNone(self.store.get_text(LOGS, "cg3/state/t1/_attempts/20250531.json"))      # el ciclo real sí lo limpia

    def test_dry_run_has_no_side_effects(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        s = self.cycle(dry_run=True)
        self.assertTrue(s["runs"][0]["dry_run"])
        self.assertEqual(self.glue.runs, [])
        self.assertIsNone(self.store.get_text(LOGS, "cg3/locks/t1/20250531.lock"))


class TestConfigTrust(Base):
    """A1/A2: una config no confiable no puede tocar datos de otras tablas ni salir de landing."""

    def put_cfg(self, folder, cfg, age_min=0):
        key = f"cg3/config/ingestas/{folder}/config.yaml"
        self.store.put_text(ART, key, yaml.safe_dump(cfg, sort_keys=False))
        t = (datetime.now(UTC) - timedelta(minutes=age_min)).timestamp()
        os.utime(Path(self.root) / ART / key, (t, t))

    def load(self):
        from cg3planner.planner import load_configs
        from cg3.buckets import Names
        return load_configs(self.store, ART, "dev", "acme-lake", Names("acme-lake", "dev").buckets)

    def test_valid_configs_load(self):
        self.put_cfg("t1", self.cfg("t1"))
        cfgs, errs = self.load()
        self.assertEqual(([c["tabla"] for c in cfgs], errs), (["t1"], []))

    def test_rejects_dangerous_values(self):
        bad = {}
        c = self.cfg("t1"); c["target"]["bucket"] = LOGS; bad["bucket ajeno"] = c
        c = self.cfg("t2"); c["target"]["prefix"] = "cg3"; bad["prefijo reservado"] = c
        c = self.cfg("t3"); c["target"]["prefix"] = "/"; bad["raíz"] = c
        c = self.cfg("t4"); c["target"]["prefix"] = "a/../b"; bad["traversal"] = c
        c = self.cfg("t5"); c["source"]["bucket"] = LOGS; bad["origen logs-qa"] = c
        c = self.cfg("t6"); c["source"]["prefix"] = "cg3/rejected/"; c["source"]["bucket"] = LOGS; bad["leer rechazados"] = c
        c = self.cfg("t7"); c["tabla"] = "Mal Nombre"; bad["tabla inválida"] = c
        c = self.cfg("t8"); c["tags"].pop("owner"); bad["tags incompletos"] = c
        c = self.cfg("t9"); c["tags"]["owner"] = "CAMBIAR"; bad["tag pendiente"] = c
        c = self.cfg("t10"); c["schema"] = []; bad["schema vacío"] = c
        for i, (name, cfg) in enumerate(bad.items(), 1):
            self.put_cfg(f"t{i}", cfg)
        cfgs, errs = self.load()
        self.assertEqual(cfgs, [])
        self.assertEqual(len(errs), len(bad), errs)

    def test_tabla_must_match_its_folder(self):
        self.put_cfg("finanzas_clientes", self.cfg("t1"))              # config de t1 colocada en la carpeta de otra tabla
        cfgs, errs = self.load()
        self.assertEqual(cfgs, [])
        self.assertIn("no coincide con su carpeta", errs[0])

    def test_older_config_wins_target_conflicts(self):
        a, b, c = self.cfg("antigua"), self.cfg("nueva"), self.cfg("anidada")
        for cfg, pre in ((a, "datos/ventas"), (b, "datos/ventas"), (c, "datos/ventas/sub")):
            cfg["target"]["prefix"] = pre
        self.put_cfg("antigua", a, age_min=60)
        self.put_cfg("nueva", b, age_min=5)                           # intenta pisar el mismo destino
        self.put_cfg("anidada", c, age_min=1)                         # destino anidado dentro del de otra
        cfgs, errs = self.load()
        self.assertEqual([c["tabla"] for c in cfgs], ["antigua"])
        self.assertEqual(len(errs), 2)
        self.assertTrue(all("se solapa con el de la tabla 'antigua'" in e for e in errs))

    def test_conflicting_table_is_not_planned_but_others_are(self):
        a, b, ok = self.cfg("antigua"), self.cfg("nueva"), self.cfg("otra_ok")
        a["target"]["prefix"] = b["target"]["prefix"] = "mismo"
        self.put_cfg("antigua", a, age_min=60)
        self.put_cfg("nueva", b, age_min=5)
        self.put_cfg("otra_ok", ok)
        for t in ("antigua", "nueva", "otra_ok"):
            self.partition(t)
        s = self.cycle()
        planned = {x[0] for r in s["runs"] for x in r["tables"]}
        self.assertEqual(planned, {"antigua", "otra_ok"})
        self.assertEqual(len(s["config_errors"]), 1)

    def test_plan_carries_the_only_allowed_buckets(self):
        self.put_cfg("t1", self.cfg("t1"))
        self.partition("t1")
        s = self.cycle()
        plan = json.loads(self.store.get_text(LOGS, f"cg3/batches/{s['runs'][0]['run_id']}/plan.json"))
        self.assertEqual(plan["buckets"], {"input": IN, "landing": LZ, "logs_qa": LOGS})
        parse_plan(json.dumps(plan))


class TestProjects(Base):
    """Varios proyectos y ambientes pueden convivir en la misma cuenta y región."""

    def test_job_names_are_scoped_by_project_and_env(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        a = self.cycle()["runs"][0]["job"]
        b_glue = FakeGlue()
        store_b = LocalStore(self.root)
        # mismo árbol de datos pero otro proyecto: sus buckets difieren, así que se replica bajo sus nombres
        for src, dst in (("acme-lake-input-dev", "otro-input-dev"), ("acme-lake-artifacts-dev", "otro-artifacts-dev")):
            shutil.copytree(Path(self.root) / src, Path(self.root) / dst)
        other = run_cycle(env="dev", project="otro", store=store_b, glue=b_glue, role_arn="arn", now=self.now)
        self.assertEqual(len(other["runs"]), 1)
        self.assertNotEqual(a, other["runs"][0]["job"])                                  # mismos tags, otro proyecto
        prd = run_cycle(env="prd", project="acme-lake", store=store_b, glue=FakeGlue(), role_arn="arn", now=self.now)
        self.assertEqual(prd["runs"], [])                                                # prd no tiene datos ni configs
        self.assertNotEqual(a, tag_job_name(self.cfg("t1")["tags"], "acme-lake/prd"))

    def test_bucket_overrides_and_project_variable(self):
        cfg = self.cfg("t1")
        cfg["descripcion"] = "tabla de ${project} en ${env}"
        self.deploy(cfg)
        src = Path(self.root) / "datos-del-productor" / "t1" / "20250531"
        src.mkdir(parents=True)
        for n in ("part-0.csv.gz", "_SUCCESS"):
            (src / n).write_text("x")
            t = (datetime.now(UTC) - timedelta(minutes=120)).timestamp()
            os.utime(src / n, (t, t))
        s = self.cycle(bucket_overrides={"input": "datos-del-productor"}, alerts_topic_arn="arn:t")
        self.assertEqual(len(s["runs"]), 1)
        plan = json.loads(self.store.get_text(LOGS, f"cg3/batches/{s['runs'][0]['run_id']}/plan.json"))
        item = plan["tables"][0]
        self.assertEqual((item["source_bucket"], item["target_bucket"]), ("datos-del-productor", LZ))
        self.assertEqual(item["config"]["descripcion"], "tabla de acme-lake en dev")      # ${project} y ${env} resueltos
        self.assertEqual(plan["metrics_db"], "cg3_metrics_acme_lake_dev")
        self.assertEqual(parse_plan(json.dumps(plan)).metrics_db, "cg3_metrics_acme_lake_dev")

    def test_handler_reads_project_and_buckets_from_environment(self):
        self.deploy(self.cfg("t1"))
        src = Path(self.root) / "mi-input" / "t1" / "20250531"
        src.mkdir(parents=True)
        for n in ("a.csv.gz", "_SUCCESS"):
            (src / n).write_text("x")
            t = (datetime.now(UTC) - timedelta(minutes=120)).timestamp()
            os.utime(src / n, (t, t))
        os.environ["CG3_BUCKETS"] = json.dumps({"input": "mi-input"})
        r = lambda_handler({"tabla": "t1", "dry_run": True}, store=self.store, glue=self.glue)
        self.assertEqual(r["project"], "acme-lake")
        self.assertEqual(len(r["runs"]), 1)


class TestHandler(Base):
    def test_manual_and_s3_event(self):
        c = self.cfg("t1")
        self.deploy(c)
        self.partition("t1")
        r = lambda_handler({"tabla": "t1", "dry_run": True}, store=self.store, glue=self.glue)
        self.assertEqual(len(r["runs"]), 1)
        self.assertEqual((r["runs"][0]["mode"], r["runs"][0]["worker_type"], r["runs"][0]["workers"]), ("lote", "G.1X", 2))
        self.assertIn("est_gb", r["runs"][0])
        ev = {"detail-type": "Object Created", "detail": {"bucket": {"name": IN}, "object": {"key": "t1/20250531/_SUCCESS"}}}
        self.assertEqual(lambda_handler(ev, store=self.store, glue=self.glue)["accion"], "diferido")   # priority normal
        c["compute"]["priority"] = "alta"
        self.deploy(c)
        r = lambda_handler(ev, store=self.store, glue=self.glue)
        self.assertEqual(len(r["runs"]), 1)

    def test_force_partition(self):
        self.deploy(self.cfg("t1"))
        self.partition("t1")
        parts, _ = discover(self.store, IN, self.cfg("t1"), self.now)
        self.store.put_text(LOGS, "cg3/state/t1/20250531.json", json.dumps({"fingerprint": parts[0]["fingerprint"]}))
        self.assertEqual(lambda_handler({"tabla": "t1"}, store=self.store, glue=self.glue)["runs"], [])
        r = lambda_handler({"tabla": "t1", "partition_key": "20250531", "force": True}, store=self.store, glue=self.glue)
        self.assertEqual(len(r["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
