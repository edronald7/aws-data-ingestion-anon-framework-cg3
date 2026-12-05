"""infra/anon.yaml: cimientos de la anonimización (docs/13). Pruebas de texto sobre la plantilla (sin AWS)."""
import re
import unittest
from pathlib import Path

from cg3.buckets import Names

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "infra" / "anon.yaml").read_text(encoding="utf-8")
BODY = TEXT.split("\nResources:\n")[1].split("\nOutputs:\n")[0]
BLOCKS = {m.group(1): b for b in re.split(r"(?m)^(?=  \w+:\s*$)", BODY) if (m := re.match(r"  (\w+):\s*\n", b))}
N = Names("acme-lake", "dev")


def sub(s: str) -> str:
    return s.replace("${Project}", "acme-lake").replace("${Env}", "dev")


class NamesParityTest(unittest.TestCase):
    """Los nombres que la plantilla deriva con !Sub deben ser los de cg3.buckets.Names (contrato 4)."""

    def value(self, block: str, key: str) -> str:
        m = re.search(rf"(?m)^\s+{key}: (?:!Sub )?(.+)$", BLOCKS[block])
        self.assertIsNotNone(m, (block, key))
        return sub(m.group(1).strip().strip('"'))

    def test_names_match(self):
        self.assertEqual(self.value("AnonJobRole", "RoleName"), N.anon_job_role)
        self.assertEqual(self.value("AnonTriggerRole", "RoleName"), N.anon_trigger_role)
        self.assertEqual(self.value("SecretKeyAlias", "AliasName"), N.anon_key_alias)
        self.assertEqual(self.value("DataKeyAlias", "AliasName"), N.anon_data_key_alias)
        self.assertEqual(self.value("AlertsTopic", "TopicName"), N.anon_alerts_topic)
        self.assertEqual(self.value("TriggerDlq", "QueueName"), N.anon_dlq)
        self.assertEqual(self.value("AnonWorkGroup", "Name"), N.anon_workgroup)
        self.assertEqual(self.value("AnonSchedulerRole", "RoleName"), N.anon_scheduler_role)
        self.assertEqual(self.value("AnonTriggerFunction", "FunctionName"), N.anon_function)
        self.assertEqual(self.value("AnonReconcile", "Name"), N.anon_schedule)
        self.assertEqual(self.value("AnonMarkerRule", "Name"), N.anon_marker_rule)
        self.assertIn("AnonMetricsDbName", TEXT)

    def test_secret_key_policy_names_the_job_role(self):
        self.assertIn("role/cg3-anon-job-${Project}-${Env}", BLOCKS["SecretKey"])
        self.assertEqual(sub("cg3-anon-job-${Project}-${Env}"), N.anon_job_role)


class SafetyTest(unittest.TestCase):
    def test_buckets_are_never_deleted_with_the_stack(self):
        buckets = {k: b for k, b in BLOCKS.items() if "Type: AWS::S3::Bucket\n" in b}
        self.assertEqual(set(buckets), {"StagingBucket", "AnalyticsBucket", "LogsBucket"})
        for k, b in buckets.items():
            self.assertIn("DeletionPolicy: Retain", b, k)
            self.assertIn("UpdateReplacePolicy: Retain", b, k)
            self.assertIn("BlockPublicAcls: true", b, k)

    def test_kms_keys_are_retained_when_the_stack_is_deleted(self):
        """Desinstalar no puede programar el borrado de las CMK: dejaría ilegibles las llaves y los buckets que se conservan."""
        for k in ("SecretKey", "DataKey"):
            self.assertIn("DeletionPolicy: Retain", BLOCKS[k], k)
            self.assertIn("UpdateReplacePolicy: Retain", BLOCKS[k], k)

    def test_data_buckets_use_kms_and_versioning(self):
        for k in ("StagingBucket", "AnalyticsBucket"):
            self.assertIn('SSEAlgorithm: "aws:kms"', BLOCKS[k], k)
            self.assertIn("Status: Enabled", BLOCKS[k], k)
        self.assertIn("_cg3_work/", BLOCKS["AnalyticsBucket"])                  # área de Write-Audit-Publish con expiración

    def test_tls_only_policies(self):
        for k in ("StagingBucketPolicy", "AnalyticsBucketPolicy"):
            self.assertIn('"aws:SecureTransport": "false"', BLOCKS[k], k)

    def test_the_stack_does_not_create_the_master_secret(self):
        self.assertNotIn("AWS::SecretsManager::Secret", TEXT)                   # lo crea `cg3 anon keys init`: desinstalar no lo borra

    def test_secret_key_denies_direct_decrypt_to_everyone_but_the_job_role(self):
        b = BLOCKS["SecretKey"]
        self.assertIn("Effect: Deny", b)
        self.assertIn("kms:Decrypt", b)
        self.assertIn("ArnNotEquals", b)
        self.assertIn("kms:ViaService", b)
        self.assertIn("EnableKeyRotation: true", b)

    def test_job_role_never_reads_input_and_has_no_wildcards(self):
        b = BLOCKS["AnonJobRole"]
        self.assertNotIn("Input", b)
        self.assertNotRegex(b, r"Action:\s*\[?\s*\"?(s3|kms|secretsmanager|glue|iam)(:\*|\*)")
        self.assertIn("ReadMasterSecret", b)
        self.assertIn("${SecretName}/*", b)                                      # un secreto por versión: <prefijo>/<n>

    def test_job_role_cannot_touch_ingestion_state(self):
        b = BLOCKS["AnonJobRole"]
        self.assertIn("/cg3/anon/*", b)
        self.assertIn("/cg3/metrics/anon_*", b)
        self.assertNotIn("LogsBucketName}/cg3/*", b)                              # ni cg3/state, cg3/locks, cg3/rejected de la ingesta

    def test_trigger_role_cannot_touch_secrets_keys_or_analytics(self):
        b = BLOCKS["AnonTriggerRole"]
        for forbidden in ("secretsmanager", "kms:", "AnalyticsBucketName", "SecretKey", "DataKey", "PutObject}"):
            self.assertNotIn(forbidden, b, forbidden)
        self.assertIn("/*_SUCCESS", b)                                           # solo lee marcadores de las capas de origen
        self.assertIn("job/cg3_anon_*", b)                                       # solo sus jobs, no los de ingesta
        self.assertNotIn("job/cg3_ingest_", b)

    def test_trigger_role_only_writes_anon_state(self):
        b = BLOCKS["AnonTriggerRole"]
        self.assertIn("/cg3/anon/*", b)
        self.assertNotIn("/cg3/state", b)

    def test_source_layers_are_optional_per_role(self):
        for role in ("AnonJobRole", "AnonTriggerRole"):
            self.assertIn("ReadLanding", BLOCKS[role])
            self.assertIn("ReadStaging", BLOCKS[role])

    def test_glue_scoping_uses_project_and_env_tags(self):
        b = BLOCKS["AnonTriggerRole"]
        self.assertIn("aws:RequestTag/cg3:project", b)
        self.assertIn("aws:ResourceTag/cg3:env", b)

    def test_trigger_lambda_is_wired_safely(self):
        b = BLOCKS["AnonTriggerFunction"]
        self.assertIn("Handler: cg3anon.handler.lambda_handler", b)
        self.assertIn("ReservedConcurrentExecutions: 1", b)                       # un ciclo a la vez
        self.assertIn("DeadLetterConfig", b)
        self.assertIn("!GetAtt AnonTriggerRole.Arn", b)
        self.assertNotIn("SecretName", b)                                         # la Lambda ni siquiera conoce el nombre del secreto
        self.assertNotIn("Secret", b.split("Environment:")[1])
        self.assertIn("cg3/code/anon/anon_trigger.zip", TEXT)                    # bajo cg3/code/*: solo los artifacts_admins lo escriben

    def test_marker_rule_and_reconcile(self):
        self.assertIn("suffix: _SUCCESS", BLOCKS["AnonMarkerRule"])               # cubre _SUCCESS y _CG3_SUCCESS
        self.assertIn("Condition: MarkerRule", BLOCKS["AnonMarkerRule"])
        self.assertIn("Condition: MarkerRule", BLOCKS["AnonMarkerPermission"])
        self.assertIn("cg3.anon.reconcile", BLOCKS["AnonReconcile"])
        self.assertIn("FlexibleTimeWindow", BLOCKS["AnonReconcile"])

    def test_at_least_one_source_layer_is_required(self):
        self.assertIn("AtLeastOneSourceLayer", TEXT)

    def test_scheduler_role_can_only_invoke_the_trigger(self):
        b = BLOCKS["AnonSchedulerRole"]
        self.assertIn("lambda:InvokeFunction", b)
        self.assertIn("!GetAtt AnonTriggerFunction.Arn", b)
        self.assertNotIn("s3:", b)

    def test_topic_policy_is_scoped_to_the_failure_rule_and_logs_bucket_has_tls(self):
        self.assertIn('"aws:SourceArn": !GetAtt GlueFailureRule.Arn', BLOCKS["AlertsTopicPolicy"])
        self.assertIn('"aws:SecureTransport": "false"', BLOCKS["LogsBucketPolicy"])
        self.assertIn("Condition: MakeLogs", BLOCKS["LogsBucketPolicy"])

    def test_failure_rule_only_watches_anon_jobs(self):
        self.assertIn("prefix: cg3_anon_", BLOCKS["GlueFailureRule"])


if __name__ == "__main__":
    unittest.main()
