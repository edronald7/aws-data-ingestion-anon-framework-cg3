"""`cg3job.storage.Storage` (S3 con moto y disco): era el 60 % menos probado del job."""
import os
import tempfile
import unittest
from unittest import mock

import boto3
from moto import mock_aws

from cg3job.storage import Storage, split_uri

B = "acme-lake-test-dev"
_ISO = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull}
_DROP = ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE")
_saved: dict = {}


def setUpModule():                                  # sin credenciales reales mientras corre este módulo (ver cli/tests/aws_guard.py)
    for k in (*_ISO, *_DROP):
        _saved[k] = os.environ.get(k)
    for k in _DROP:
        os.environ.pop(k, None)
    os.environ.update(_ISO)


def tearDownModule():
    for k, v in _saved.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class Contract:
    def make(self):
        raise NotImplementedError

    def setUp(self):
        self.st = self.make()

    def test_text_roundtrip_exists_and_delete(self):
        self.assertFalse(self.st.exists(B, "a/b.txt"))
        self.st.put_text(B, "a/b.txt", "contenido ñ")
        self.assertTrue(self.st.exists(B, "a/b.txt"))
        self.assertEqual(self.st.get_text(B, "a/b.txt"), "contenido ñ")
        self.st.delete(B, "a/b.txt")
        self.st.delete(B, "a/b.txt")                                  # idempotente
        self.assertFalse(self.st.exists(B, "a/b.txt"))

    def test_delete_prefix_removes_only_that_folder(self):
        for k in ("t/periodo=1/a", "t/periodo=1/sub/b", "t/periodo=10/c", "t/periodo=2/d"):
            self.st.put_text(B, k, "x")
        self.st.delete_prefix(B, "t/periodo=1")
        self.assertFalse(self.st.exists(B, "t/periodo=1/a") or self.st.exists(B, "t/periodo=1/sub/b"))
        self.assertTrue(self.st.exists(B, "t/periodo=10/c") and self.st.exists(B, "t/periodo=2/d"))   # vecinos con prefijo común intactos
        self.st.delete_prefix(B, "t/periodo=1/")                       # con «/» final es lo mismo y no falla si ya no hay nada


class LocalStorageTest(Contract, unittest.TestCase):
    def make(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return Storage(self.tmp.name)

    def test_uri_uses_file_scheme(self):
        self.assertEqual(self.st.uri(B, "k/x"), f"file://{self.st.local_root}/{B}/k/x")


class S3StorageTest(Contract, unittest.TestCase):
    def make(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        self.assertEqual(boto3.client("sts", region_name="us-east-1").get_caller_identity()["Account"], "123456789012")   # es moto
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=B)
        return Storage()

    def test_uri_and_lazy_client(self):
        self.assertEqual(self.st.uri(B, "k/x"), f"s3://{B}/k/x")
        self.assertIsNone(self.st._s3)
        self.st.exists(B, "k")
        self.assertIsNotNone(self.st._s3)

    def test_exists_is_false_for_any_error(self):
        with mock.patch.object(self.st.s3, "head_object", side_effect=RuntimeError("sin red")):
            self.assertFalse(self.st.exists(B, "k"))

    def test_delete_prefix_covers_several_pages(self):
        for i in range(30):
            self.st.put_text(B, f"grande/{i:03d}", "x")
        self.st.delete_prefix(B, "grande")
        self.assertFalse(any(self.st.exists(B, f"grande/{i:03d}") for i in range(30)))


class SplitUriTest(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(split_uri("s3://bkt/a/b.json"), ("bkt", "a/b.json"))
        self.assertEqual(split_uri("s3://solo"), ("solo", ""))
        for bad in ("http://x/y", "/local", ""):
            with self.assertRaises(ValueError):
                split_uri(bad)


if __name__ == "__main__":
    unittest.main()
