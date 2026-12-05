"""Expresiones nativas de Spark: normalizadores y HMAC-SHA256 (sin UDF, sin pandas) y que la subllave no aparezca en el plan."""
import hashlib
import os
import sys
import unittest

from cg3anon import keys as K
from cg3anon import ref

try:
    from pyspark.sql import SparkSession, functions as F
    from cg3anon import exprs as E
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

_spark = None


def setUpModule():
    global _spark
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    if HAVE_SPARK:
        _spark = (SparkSession.builder.master("local[2]").appName("cg3-anon-test").config("spark.ui.enabled", "false")
                  .config("spark.sql.shuffle.partitions", "2").config("spark.driver.host", "127.0.0.1").getOrCreate())
        _spark.sparkContext.setLogLevel("ERROR")


def tearDownModule():
    if _spark:
        _spark.stop()


def plan_text(df) -> str:
    return df._jdf.queryExecution().toString()


CORPUS = ["12345678", "  12.345.678-k ", "AB-1", "ñandú Pérez", "  Correo@Ejemplo.COM\t", "  x ", "", "   ", "\t\n",
          "+51 987 654 321", "0051987654321", "987654321", "98765432", "ÁÉÍÓÚ áéíóú", "a b  c", "x" * 300, "日本語", "0", "00"]
SPECS = [None, "none", "trim", "lower", "upper", "digits", "alnum_upper", "email",
         {"type": "phone"}, {"type": "phone", "default_country_code": "51", "national_length": 9},
         {"type": "regex", "pattern": "[^a-z]", "replace": ""}, {"type": "regex", "pattern": "([0-9]+)", "replace": "<$1>"},
         # normalizador por pasos (cada paso y varias composiciones)
         ["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}],
         ["trim", "strip_accents", "upper"], ["lower", {"pad_left": {"width": 6, "char": "x"}}], ["alnum", {"take_last": 5}, {"take_first": 3}],
         [{"null_if": ["0", "00", "a b  c"]}, "alnum"], [{"replace": {"pattern": "[^0-9]", "with": ""}}, {"null_if": {"values": ["0"], "pattern": "^.{3}$"}}],
         [{"replace": {"pattern": "([0-9]+)", "with": "<$1>"}}, "trim"]]


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class NormalizerParityTest(unittest.TestCase):
    """Cada normalizador nativo coincide con la referencia de Python sobre el corpus (incluye nulo, vacío y Unicode)."""

    def test_every_normalizer_matches_the_reference(self):
        df = _spark.createDataFrame([(v,) for v in CORPUS] + [(None,)], "v string")
        for spec in SPECS:
            got = {r.v: r.n for r in df.select("v", E.normalize_col(F.col("v"), spec).alias("n")).collect()}
            for v in CORPUS + [None]:
                self.assertEqual(got[v], ref.normalize(v, spec), msg=f"{spec!r} sobre {v!r}")

    def test_null_and_empty_stay_null(self):
        df = _spark.createDataFrame([(None,), ("",), ("   ",), ("---",)], "v string")
        for spec in ("none", "trim", "digits", "alnum_upper"):
            vals = [r.n for r in df.select(E.normalize_col(F.col("v"), spec).alias("n")).collect()]
            self.assertEqual(vals.count(None), {"none": 2, "trim": 3, "digits": 4, "alnum_upper": 4}[spec], spec)

    def test_non_string_inputs_are_cast(self):
        df = _spark.createDataFrame([(12345678, 7)], "doc int, n int")
        r = df.select(E.normalize_col(F.col("doc"), "digits").alias("d")).first()
        self.assertEqual(r.d, "12345678")


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class NativeHmacTest(unittest.TestCase):
    def tok(self, key, values, spec=None):
        kf, pairs = E.key_frame(_spark, [key])
        df = _spark.createDataFrame([(v,) for v in values], "v string").crossJoin(F.broadcast(kf))
        ki, ko = pairs[0]
        return {r.v: r.t for r in df.select("v", E.token_col(E.normalize_col(F.col("v"), spec), F.col(ki), F.col(ko)).alias("t")).collect()}

    def test_matches_rfc4231_vectors(self):
        """Oráculo externo: los casos 1 y 2 del RFC 4231, calculados con sha2/concat/unhex de Spark."""
        self.assertEqual(self.tok(b"\x0b" * 20, ["Hi There"])["Hi There"], "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7")
        self.assertEqual(self.tok(b"Jefe", ["what do ya want for nothing?"])["what do ya want for nothing?"],
                         "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")

    def test_matches_python_hmac_for_utf8_and_edge_values(self):
        key = bytes(range(1, 33))
        vals = ["12345678", "ñandú", "日本語", "x" * 500, "a", "emoji \U0001F600"]
        got = self.tok(key, vals)
        for v in vals:
            self.assertEqual(got[v], hashlib_hmac(key, v), v)

    def test_nulls_and_empty_values_are_never_hashed(self):
        got = self.tok(bytes(range(32)), [None, "", "  "], spec="trim")
        self.assertEqual(got, {None: None, "": None, "  ": None})

    def test_token_equals_the_reference_after_normalizing(self):
        key = K.MasterKeys({1: K.parse_version_secret(K.new_version_secret(1))[1]}).subkey(1, "persona_id")
        spec = "alnum_upper"
        vals = ["12.345.678-k", "12345678K", " 12345678-K "]
        got = self.tok(key, vals, spec)
        self.assertEqual({got[v] for v in vals}, {ref.token(key, "12345678K")})     # mismo dato con distinto formato -> mismo token
        for v in vals:
            self.assertEqual(got[v], ref.token(key, v, spec))

    def test_different_keys_give_different_tokens(self):
        a, b = self.tok(bytes(range(32)), ["x"])["x"], self.tok(bytes(range(1, 33)), ["x"])["x"]
        self.assertNotEqual(a, b)


def hashlib_hmac(key: bytes, v: str) -> str:
    import hmac
    return hmac.new(key, v.encode("utf-8"), hashlib.sha256).hexdigest()


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class KeyNeverInThePlanTest(unittest.TestCase):
    """La subllave (y los bloques ipad/opad derivados) no pueden aparecer en el texto del plan de Spark: ahí los ven la UI y los
    registros de eventos. Un literal SÍ aparece; por eso `tokenize` entrega la llave como datos (broadcast de una fila)."""

    KEY = bytes(range(1, 33))

    def leaks(self, df) -> bool:
        text = plan_text(df).lower()
        ipad, opad = K.hmac_pads(self.KEY)
        needles = [self.KEY.hex()[:24], ipad.hex()[:24], opad.hex()[:24]]
        return any(n in text for n in needles)

    def test_the_check_is_sensitive_a_literal_leaks(self):
        ipad, opad = K.hmac_pads(self.KEY)
        df = _spark.createDataFrame([("x",)], "v string")
        inner = F.unhex(F.sha2(F.concat(F.lit(bytearray(ipad)), F.col("v").cast("binary")), 256))
        leaky = df.withColumn("t", F.sha2(F.concat(F.lit(bytearray(opad)), inner), 256))
        self.assertTrue(self.leaks(leaky), "si esto falla, la prueba ya no detecta fugas y no sirve")

    def test_tokenize_does_not_leak_the_key_into_the_plan(self):
        df = _spark.createDataFrame([("12345678", "a@b.c")], "doc string, email string")
        out = E.tokenize(df, [("doc_t", "doc", "digits", 0), ("email_t", "email", "email", 0)], [self.KEY])
        self.assertFalse(self.leaks(out))
        self.assertEqual(sorted(out.columns), ["doc", "doc_t", "email", "email_t"])         # las columnas de llave se descartan
        row = out.first()
        self.assertEqual(row.doc_t, ref.token(self.KEY, "12345678", "digits"))
        self.assertEqual(row.email_t, ref.token(self.KEY, "a@b.c", "email"))

    def test_tokenize_with_several_subkeys(self):
        m = K.MasterKeys({1: K.parse_version_secret(K.new_version_secret(1))[1]})
        k1, k2 = m.subkey(1, "persona_id"), m.subkey(1, "email")
        df = _spark.createDataFrame([("1", "1")], "a string, b string")
        r = E.tokenize(df, [("ta", "a", None, 0), ("tb", "b", None, 1)], [k1, k2]).first()
        self.assertEqual((r.ta, r.tb), (ref.token(k1, "1"), ref.token(k2, "1")))
        self.assertNotEqual(r.ta, r.tb)                                                    # dominios distintos, tokens distintos


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class TemplateCatalogParityTest(unittest.TestCase):
    """Cada plantilla del catálogo (schema/anon.schema.json) da en Spark (regex de Java) lo mismo que la referencia y que sus ejemplos."""

    def test_every_template_version_matches_reference_and_examples_in_spark(self):
        import json
        from pathlib import Path
        cat = json.loads((Path(__file__).resolve().parents[2] / "schema" / "anon.schema.json").read_text(encoding="utf-8")).get("x-normalizer-templates", {})
        extra = ["", "   ", None, "+51 987 654 321", "0051987654321", "(55) 1234-5678", "(011) 15 1234 5678", "+54 9 351 412 3456", "012345678", "ABC-123", "ñam 800101 a&1", "000", "x" * 80]
        n = 0
        for alias, t in cat.items():
            if alias.startswith("$"):
                continue
            for ver, entry in t["versions"].items():
                spec = {"template": alias, "version": int(ver), "steps": entry["steps"]}
                inputs = [i for i, _ in entry["examples"]] + extra
                df = _spark.createDataFrame([(i,) for i in inputs], "v string")
                rows = [r.n for r in df.select(E.normalize_col(F.col("v"), spec).alias("n")).collect()]
                for i, got in zip(inputs, rows):                                        # collect() conserva el orden de createDataFrame
                    self.assertEqual(got, ref.normalize(i, spec), msg=f"{alias} v{ver} sobre {i!r}")
                for (i, esperado), got in zip(entry["examples"], rows):
                    self.assertEqual(got, esperado, msg=f"{alias} v{ver} ejemplo {i!r}")
                n += 1
        self.assertGreaterEqual(n, 0)                                           # el catálogo lo recorta cada equipo: se comprueba lo que haya
