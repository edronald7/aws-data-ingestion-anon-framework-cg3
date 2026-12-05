import os
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "cli")]

import boto3
from moto import mock_aws

from cg3planner.store import S3Store


_ISO = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull}
_DROP = ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL")
_saved: dict = {}


def setUpModule():                                   # sin credenciales reales mientras corre este módulo (ver cli/tests/aws_guard.py)
    for k in (*_ISO, *_DROP):
        _saved[k] = os.environ.get(k)
    for k in _DROP:
        os.environ.pop(k, None)
    os.environ.update(_ISO)


def tearDownModule():
    for k, v in _saved.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


@mock_aws
class TestS3Store(unittest.TestCase):
    def setUp(self):
        os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
        self.assertEqual(boto3.client("sts", region_name="us-east-1").get_caller_identity()["Account"], "123456789012")   # es moto
        self.c = boto3.client("s3", region_name="us-east-1")
        self.c.create_bucket(Bucket="bucket-test")
        self.s = S3Store(self.c)

    def test_list_get_put_delete(self):
        self.s.put_text("bucket-test", "p/a.txt", "hola")
        self.s.put_text("bucket-test", "p/b.txt", "adios")
        self.s.put_text("bucket-test", "q/c.txt", "x")
        objs = list(self.s.list("bucket-test", "p/"))
        self.assertEqual([o["key"] for o in objs], ["p/a.txt", "p/b.txt"])
        self.assertEqual(objs[0]["size"], 4)
        self.assertIsNotNone(objs[0]["last_modified"].tzinfo)
        self.assertEqual(self.s.get_text("bucket-test", "p/a.txt"), "hola")
        self.assertIsNone(self.s.get_text("bucket-test", "no/existe"))
        self.s.delete("bucket-test", "p/a.txt")
        self.assertIsNone(self.s.get_text("bucket-test", "p/a.txt"))

    def test_put_if_absent(self):
        self.assertTrue(self.s.put_if_absent("bucket-test", "lock", "1"))
        self.assertFalse(self.s.put_if_absent("bucket-test", "lock", "2"))
        self.assertEqual(self.s.get_text("bucket-test", "lock"), "1")


if __name__ == "__main__":
    unittest.main()
