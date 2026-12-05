"""Alerta por configs rechazadas: avisa una vez por conjunto de errores, no en cada reconcile."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from cg3anon import alerting as AL
from cg3anon.store import LocalStore

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
TOPIC = "arn:aws:sns:us-east-1:111111111111:cg3-anon-alerts-acme-lake-dev"
B = "acme-lake-logs-qa-dev"


class AlertingTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cg3alert-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store, self.sent = LocalStore(self.root), []

    def pub(self, **kw):
        self.sent.append(kw)

    def notify(self, errors, topic=TOPIC, publish="default"):
        return AL.notify_config_errors(self.store, B, errors, NOW, project="acme-lake", env="dev", topic_arn=topic,
                                       publish=self.pub if publish == "default" else publish)

    def test_alerts_once_per_error_set_and_again_after_it_clears(self):
        errs = ["cg3/config/anonimizaciones/a/config.yaml: privacy.key_version: entero ≥ 1"]
        self.assertEqual(self.notify(errs), "publicada")
        self.assertEqual(self.notify(errs), "sin_cambios")                           # el siguiente reconcile no repite
        self.assertEqual(self.notify(list(reversed(errs))), "sin_cambios")           # el orden no importa
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.notify(errs + ["otra: error"]), "publicada")            # cambió el conjunto
        self.assertEqual(self.notify([]), "limpiada")                                  # se resolvió
        self.assertEqual(self.notify([]), "sin_cambios")
        self.assertEqual(self.notify(errs), "publicada")                              # reapareció: avisa de nuevo
        self.assertEqual(len(self.sent), 3)

    def test_message_lists_errors_and_hints_without_secrets(self):
        self.notify(["x: error uno", "y: error dos"])
        m = self.sent[0]
        body = json.loads(m["Message"])
        self.assertEqual((body["tipo"], body["cantidad"], body["errores"]), ("config_rechazada", 2, ["x: error uno", "y: error dos"]))
        self.assertIn("cg3 anon validate", body["que_hacer"])
        self.assertEqual(m["TopicArn"], TOPIC)
        self.assertTrue(m["Subject"].startswith("[CG3-ANON WARN]") and len(m["Subject"]) <= 100)

    def test_long_lists_are_capped(self):
        self.notify([f"e{i}" for i in range(35)])
        body = json.loads(self.sent[0]["Message"])
        self.assertEqual((len(body["errores"]), body["mas"], body["cantidad"]), (AL.MAX_LISTED, 15, 35))

    def test_state_keeps_only_a_fingerprint_never_the_text(self):
        self.notify(["SENTINELA-DE-TEXTO"])
        st = self.store.get_text(B, AL.STATE_KEY)
        self.assertNotIn("SENTINELA", st)
        self.assertEqual(set(json.loads(st)), {"hash", "at", "count"})

    def test_without_topic_nothing_is_sent_and_a_failing_publish_is_retried_next_time(self):
        self.assertEqual(self.notify(["e"], topic=None), "sin_destino")
        self.assertEqual(self.sent, [])

        def boom(**kw):
            raise RuntimeError("AccessDenied")
        self.assertEqual(self.notify(["e"], publish=boom), "error")                  # no lanza y NO guarda estado
        self.assertIsNone(self.store.get_text(B, AL.STATE_KEY))
        self.assertEqual(self.notify(["e"]), "publicada")                             # el siguiente ciclo lo reintenta


if __name__ == "__main__":
    unittest.main()
