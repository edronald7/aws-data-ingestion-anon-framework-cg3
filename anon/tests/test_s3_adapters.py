"""Adaptadores de S3 del módulo (trigger y job) contra moto: son el camino real en AWS y, hasta ahora, solo se probaban sus versiones
sobre disco. Una misma batería de contrato corre contra `S3Store` y `LocalStore`; el resto es específico de S3."""
import tempfile
import threading
import unittest
from unittest import mock

import boto3
from moto import mock_aws

from cg3anon.storage import Storage, split_uri
from cg3anon.store import LocalStore, S3Store
from tests.common import assert_moto, isolate_aws, restore_aws

B = "acme-lake-test-dev"


def setUpModule():
    isolate_aws()


def tearDownModule():
    restore_aws()


class StoreContract:
    """Comportamiento que debe ser idéntico en S3 y en disco."""

    def make(self):
        raise NotImplementedError

    def setUp(self):
        self.s = self.make()

    def test_put_get_delete_and_missing(self):
        self.assertIsNone(self.s.get_text(B, "a/x.json"))
        self.s.put_text(B, "a/x.json", "hola ñ")
        self.assertEqual(self.s.get_text(B, "a/x.json"), "hola ñ")
        self.s.delete(B, "a/x.json")
        self.s.delete(B, "a/x.json")                                   # borrar lo que no existe no falla
        self.assertIsNone(self.s.get_text(B, "a/x.json"))

    def test_list_filters_by_prefix_and_reports_metadata(self):
        for k in ("a/1.txt", "a/2.txt", "ab/3.txt", "b/4.txt"):
            self.s.put_text(B, k, "xx")
        got = sorted(o["key"] for o in self.s.list(B, "a/"))
        self.assertEqual(got, ["a/1.txt", "a/2.txt"])                   # «ab/…» no entra en «a/»
        o = next(iter(self.s.list(B, "b/")))
        self.assertEqual((o["key"], o["size"]), ("b/4.txt", 2))
        self.assertTrue(o["etag"] and "\"" not in o["etag"])
        self.assertIsNotNone(o["last_modified"].tzinfo)

    def test_list_prefixes_returns_sorted_immediate_subfolders(self):
        for k in ("t/periodo=2/_OK", "t/periodo=1/_OK", "t/periodo=1/f.parquet", "t/suelto.txt"):
            self.s.put_text(B, k, "")
        self.assertEqual(self.s.list_prefixes(B, "t/"), ["t/periodo=1/", "t/periodo=2/"])
        self.assertEqual(self.s.list_prefixes(B, "no/existe/"), [])

    def test_head_missing_and_present(self):
        self.assertIsNone(self.s.head(B, "no.txt"))
        self.s.put_text(B, "k/y.txt", "abc")
        h = self.s.head(B, "k/y.txt")
        self.assertEqual((h["key"], h["size"]), ("k/y.txt", 3))
        self.assertIsNotNone(h["last_modified"].tzinfo)

    def test_versioned_read_changes_with_content(self):
        self.assertIsNone(self.s.get_text_versioned(B, "v.json"))
        self.s.put_text(B, "v.json", "uno")
        t1, v1 = self.s.get_text_versioned(B, "v.json")
        self.s.put_text(B, "v.json", "dos")
        t2, v2 = self.s.get_text_versioned(B, "v.json")
        self.assertEqual((t1, t2), ("uno", "dos"))
        self.assertNotEqual(v1, v2)

    def test_put_if_absent_never_overwrites(self):
        self.assertTrue(self.s.put_if_absent(B, "lock/1.lock", "dueño-a"))
        self.assertFalse(self.s.put_if_absent(B, "lock/1.lock", "dueño-b"))
        self.assertEqual(self.s.get_text(B, "lock/1.lock"), "dueño-a")
        self.s.delete(B, "lock/1.lock")
        self.assertTrue(self.s.put_if_absent(B, "lock/1.lock", "dueño-b"))     # liberado: se puede volver a tomar

    def test_only_one_of_many_concurrent_writers_takes_the_lock(self):
        wins, barrier = [], threading.Barrier(8)

        def worker(i):
            barrier.wait()
            if self.s.put_if_absent(B, "lock/carrera.lock", f"w{i}"):
                wins.append(i)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(wins), 1)
        self.assertEqual(self.s.get_text(B, "lock/carrera.lock"), f"w{wins[0]}")


class LocalStoreContractTest(StoreContract, unittest.TestCase):
    def make(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return LocalStore(self.tmp.name)


class S3StoreContractTest(StoreContract, unittest.TestCase):
    def make(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        assert_moto()
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket=B)
        self.client = c
        return S3Store(c)

    def test_versioning_returns_the_version_id_instead_of_the_etag(self):
        self.client.put_bucket_versioning(Bucket=B, VersioningConfiguration={"Status": "Enabled"})
        self.s.put_text(B, "cfg.yaml", "uno")
        _, vid = self.s.get_text_versioned(B, "cfg.yaml")
        listed = self.client.list_object_versions(Bucket=B, Prefix="cfg.yaml")["Versions"]
        self.assertEqual(vid, listed[0]["VersionId"])

    def test_listing_follows_pagination(self):
        for i in range(25):
            self.client.put_object(Bucket=B, Key=f"p/{i:03d}", Body=b"")
        with mock.patch.object(self.s.c, "get_paginator", wraps=self.s.c.get_paginator) as gp:
            keys = [o["key"] for o in self.s.list(B, "p/")]
        self.assertEqual(len(keys), 25)
        gp.assert_called_with("list_objects_v2")

    def test_head_reraises_unexpected_errors(self):
        from botocore.exceptions import ClientError
        err = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "HeadObject")
        with mock.patch.object(self.s.c, "head_object", side_effect=err):
            with self.assertRaises(ClientError):
                self.s.head(B, "x")

    def test_put_if_absent_reraises_unexpected_errors_and_degrades_without_if_none_match(self):
        from botocore.exceptions import ClientError, ParamValidationError
        denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "PutObject")
        with mock.patch.object(self.s.c, "put_object", side_effect=denied):
            with self.assertRaises(ClientError):
                self.s.put_if_absent(B, "k", "v")
        # boto3 antiguo sin IfNoneMatch: el lock deja de ser atómico, pero sigue sin pisar lo existente y avisa
        real = self.s.c.put_object

        def old_boto(**kw):
            if "IfNoneMatch" in kw:
                raise ParamValidationError(report="Unknown parameter IfNoneMatch")
            return real(**kw)
        with mock.patch.object(self.s.c, "put_object", side_effect=old_boto), mock.patch("builtins.print") as pr:
            self.assertTrue(self.s.put_if_absent(B, "viejo/1", "a"))
            self.assertFalse(self.s.put_if_absent(B, "viejo/1", "b"))
        self.assertTrue(any("AVISO" in str(c) for c in pr.call_args_list))


class SplitUriTest(unittest.TestCase):
    def test_s3_and_file_uris(self):
        self.assertEqual(split_uri("s3://bkt/cg3/anon/batches/r1/plan.json"), ("bkt", "cg3/anon/batches/r1/plan.json"))
        self.assertEqual(split_uri("s3://solo-bucket"), ("solo-bucket", ""))

    def test_other_schemes_are_rejected(self):
        for bad in ("http://x/y", "/ruta/local", "gs://b/k", ""):
            with self.assertRaises(ValueError):
                split_uri(bad)


class StorageContract:
    """El `Storage` del job: misma interfaz sobre disco y sobre S3."""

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
        self.assertFalse(self.st.exists(B, "a/b.txt"))

    def test_head(self):
        self.assertIsNone(self.st.head(B, "no.txt"))
        self.st.put_text(B, "h/x.txt", "abcd")
        h = self.st.head(B, "h/x.txt")
        self.assertEqual((h["key"], h["size"]), ("h/x.txt", 4))
        self.assertTrue(h["etag"])
        self.assertIsNotNone(h["last_modified"].tzinfo)

    def test_list_keys_is_sorted_recursive_and_bounded_by_the_folder(self):
        for k in ("t/p=1/b.parquet", "t/p=1/a.parquet", "t/p=1/sub/c.parquet", "t/p=10/z.parquet", "otro/q"):
            self.st.put_text(B, k, "x")
        self.assertEqual(self.st.list_keys(B, "t/p=1"), ["t/p=1/a.parquet", "t/p=1/b.parquet", "t/p=1/sub/c.parquet"])   # p=10 no entra
        self.assertEqual(self.st.list_keys(B, "t/p=1/"), self.st.list_keys(B, "t/p=1"))
        self.assertEqual(self.st.list_keys(B, "no/hay"), [])

    def test_delete_prefix_removes_only_that_folder(self):
        for k in ("t/p=1/a", "t/p=1/sub/b", "t/p=10/c", "t/p=2/d"):
            self.st.put_text(B, k, "x")
        self.st.delete_prefix(B, "t/p=1")
        self.assertEqual(self.st.list_keys(B, "t"), ["t/p=10/c", "t/p=2/d"])              # ni p=10 ni p=2
        self.st.delete_prefix(B, "no/existe")                                            # sin nada que borrar: no falla

    def test_copy_prefix_copies_data_and_skips_spark_markers(self):
        for k in ("w/run1/p=1/part-0.parquet", "w/run1/p=1/sub/part-1.parquet", "w/run1/p=1/_SUCCESS", "w/run1/p=1/.hidden", "w/run1/_temporary/x"):
            self.st.put_text(B, k, k)
        self.st.put_text(B, "final/p=1/viejo.parquet", "viejo")
        copied = self.st.copy_prefix(B, "w/run1/p=1", "final/p=1")
        self.assertEqual(sorted(copied), ["final/p=1/part-0.parquet", "final/p=1/sub/part-1.parquet"])
        self.assertEqual(self.st.get_text(B, "final/p=1/sub/part-1.parquet"), "w/run1/p=1/sub/part-1.parquet")
        self.assertFalse(self.st.exists(B, "final/p=1/_SUCCESS"))                          # copy_prefix no toca el destino previo
        self.assertTrue(self.st.exists(B, "final/p=1/viejo.parquet"))


class LocalStorageTest(StorageContract, unittest.TestCase):
    def make(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return Storage(self.tmp.name)

    def test_uri_uses_file_scheme(self):
        self.assertTrue(self.st.uri(B, "k/x").startswith("file://"))
        self.assertTrue(self.st.uri(B, "k/x").endswith(f"/{B}/k/x"))


class S3StorageTest(StorageContract, unittest.TestCase):
    def make(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        assert_moto()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=B)
        return Storage()

    def test_uri_and_lazy_client(self):
        self.assertEqual(self.st.uri(B, "k/x"), f"s3://{B}/k/x")
        self.assertIsNone(self.st._s3)
        self.st.exists(B, "k")
        self.assertIsNotNone(self.st._s3)

    def test_head_reraises_unexpected_errors(self):
        from botocore.exceptions import ClientError
        err = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "HeadObject")
        with mock.patch.object(self.st.s3, "head_object", side_effect=err):
            with self.assertRaises(ClientError):
                self.st.head(B, "x")

    def test_delete_prefix_handles_more_than_one_page(self):
        for i in range(30):
            self.st.put_text(B, f"grande/{i:03d}", "x")
        self.st.put_text(B, "grande2/queda", "x")
        with mock.patch.object(self.st.s3, "get_paginator", wraps=self.st.s3.get_paginator):
            self.st.delete_prefix(B, "grande")
        self.assertEqual(self.st.list_keys(B, "grande"), [])
        self.assertTrue(self.st.exists(B, "grande2/queda"))


if __name__ == "__main__":
    unittest.main()
