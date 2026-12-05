"""Llaves: HKDF (vectores del RFC 5869), HMAC (vectores del RFC 4231), secreto maestro y subllaves."""
import base64
import json
import pickle
import unittest

from cg3anon import keys as K


def b(h: str) -> bytes:
    return bytes.fromhex(h)


class HkdfVectorsTest(unittest.TestCase):
    """Vectores públicos del RFC 5869 (apéndice A): oráculo independiente de la implementación."""

    def test_rfc5869_a1_basic(self):
        ikm, salt, info = b"\x0b" * 22, b("000102030405060708090a0b0c"), b("f0f1f2f3f4f5f6f7f8f9")
        self.assertEqual(K.hkdf_extract(salt, ikm).hex(), "077709362c2e32df0ddc3f0dc47bba6390b6c73bb50f9c3122ec844ad7c2b3e5")
        self.assertEqual(K.hkdf(ikm, salt=salt, info=info, length=42).hex(),
                         "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865")

    def test_rfc5869_a3_empty_salt_and_info(self):
        ikm = b"\x0b" * 22
        self.assertEqual(K.hkdf_extract(b"", ikm).hex(), "19ef24a32c717b167f33a91d6f648bdf96596776afdb6377ac434c1c293ccb04")
        self.assertEqual(K.hkdf(ikm, salt=b"", info=b"", length=42).hex(),
                         "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8")

    def test_length_limits(self):
        for bad in (0, -1, 255 * 32 + 1):
            with self.assertRaises(K.KeysError):
                K.hkdf_expand(b"x" * 32, b"", bad)


class HmacVectorsTest(unittest.TestCase):
    """RFC 4231 casos 1 y 2, y los bloques ipad/opad que usa la versión nativa de Spark."""
    CASES = [(b"\x0b" * 20, b"Hi There", "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"),
             (b"Jefe", b"what do ya want for nothing?", "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")]

    def test_reference_matches_rfc4231(self):
        for key, msg, exp in self.CASES:
            self.assertEqual(K.hmac_hex(key, msg), exp)

    def test_pads_rebuild_hmac_with_plain_sha256(self):
        """HMAC = H(opad ‖ H(ipad ‖ m)): la identidad que `exprs.token_col` implementa con sha2/concat/unhex."""
        import hashlib
        for key, msg, exp in self.CASES:
            ipad, opad = K.hmac_pads(key)
            self.assertEqual((len(ipad), len(opad)), (64, 64))
            inner = hashlib.sha256(ipad + msg).digest()
            self.assertEqual(hashlib.sha256(opad + inner).hexdigest(), exp)

    def test_pads_reject_bad_keys(self):
        for bad in (b"", b"x" * 65, "texto", None):
            with self.assertRaises(K.KeysError):
                K.hmac_pads(bad)


MASTER = {1: bytes(range(32)), 2: bytes(range(32, 64))}


def secret_text(version=1, key=None) -> str:
    return json.dumps({"schema": 1, "version": version, "key": base64.b64encode(key or MASTER[version]).decode()})


class VersionSecretTest(unittest.TestCase):
    def test_parse_roundtrip(self):
        v, key = K.parse_version_secret(secret_text(2))
        self.assertEqual((v, key), (2, MASTER[2]))

    def test_invalid_secrets_are_rejected(self):
        good = base64.b64encode(bytes(32)).decode()
        for name, text in {
            "no json": "esto no es json", "lista": "[]", "sin schema": json.dumps({"version": 1, "key": good}),
            "schema 2": json.dumps({"schema": 2, "version": 1, "key": good}),
            "sin version": json.dumps({"schema": 1, "key": good}), "campo extra": json.dumps({"schema": 1, "version": 1, "key": good, "x": 1}),
            "versión 0": json.dumps({"schema": 1, "version": 0, "key": good}), "versión texto": json.dumps({"schema": 1, "version": "1", "key": good}),
            "versión bool": json.dumps({"schema": 1, "version": True, "key": good}),
            "base64 inválido": json.dumps({"schema": 1, "version": 1, "key": "###"}),
            "31 bytes": json.dumps({"schema": 1, "version": 1, "key": base64.b64encode(bytes(31)).decode()}),
            "33 bytes": json.dumps({"schema": 1, "version": 1, "key": base64.b64encode(bytes(33)).decode()}),
            "llave no texto": json.dumps({"schema": 1, "version": 1, "key": 5}),
        }.items():
            with self.assertRaises(K.KeysError, msg=name):
                K.parse_version_secret(text)

    def test_no_key_material_in_repr_errors_or_pickles(self):
        m = K.MasterKeys(MASTER)
        lazy = K.LazyKeys(lambda v: MASTER[v])
        lazy.subkey(1, "persona_id")
        for obj in (m, lazy):
            for rep in (repr(obj), str(obj), f"{obj}", f"{obj!r}"):
                self.assertNotIn(base64.b64encode(MASTER[1]).decode(), rep)
                self.assertNotIn(MASTER[1].hex(), rep)
            with self.assertRaises(TypeError):
                pickle.dumps(obj)                                            # no puede viajar en una clausura de Spark
            with self.assertRaises(AttributeError):
                obj._keys = {}
        marker = "SECRETO-NO-DEBE-APARECER"
        for bad in (marker, json.dumps({"schema": 1, "version": 1, "key": marker}), json.dumps({"schema": 1, "version": marker, "key": "x"})):
            with self.assertRaises(K.KeysError) as cm:
                K.parse_version_secret(bad)
            self.assertNotIn(marker, str(cm.exception))
            self.assertIsNone(cm.exception.__context__)                      # no arrastra el texto como contexto de otra excepción

    def test_new_secrets_are_random_valid_and_versioned(self):
        t1, t2 = K.new_version_secret(1), K.new_version_secret(1)
        self.assertNotEqual(t1, t2)
        self.assertEqual(K.parse_version_secret(t1)[0], 1)
        self.assertEqual(K.parse_version_secret(K.new_version_secret(7))[0], 7)
        for bad in (0, -1, True, "1"):
            with self.assertRaises(K.KeysError):
                K.new_version_secret(bad)

    def test_secret_names_per_version(self):
        self.assertEqual(K.version_secret_name("cg3/acme-lake/dev/anon-master", 3), "cg3/acme-lake/dev/anon-master/3")
        with self.assertRaises(K.KeysError):
            K.version_secret_name("x", 0)

    def test_rotation_adds_versions_without_changing_the_previous_ones(self):
        """Cada versión es un secreto independiente: crear la 2 no requiere leer la 1, y la 1 sigue dando las mismas subllaves."""
        k1 = K.parse_version_secret(K.new_version_secret(1))[1]
        k2 = K.parse_version_secret(K.new_version_secret(2))[1]
        before = K.MasterKeys({1: k1}).subkey(1, "persona_id")
        after = K.MasterKeys({1: k1, 2: k2})
        self.assertEqual(after.subkey(1, "persona_id"), before)
        self.assertNotEqual(after.subkey(2, "persona_id"), before)


class LazyKeysTest(unittest.TestCase):
    def test_loads_only_what_is_used_and_only_once(self):
        calls = []

        def load(v):
            calls.append(v)
            return MASTER[v]
        lazy = K.LazyKeys(load)
        self.assertEqual(calls, [])                                              # sin columnas hash no se toca el secreto
        a = lazy.subkey(1, "persona_id")
        lazy.subkey(1, "email")
        self.assertEqual(calls, [1])
        self.assertEqual(a, K.MasterKeys(MASTER).subkey(1, "persona_id"))
        lazy.subkey(2, "persona_id")
        self.assertEqual(calls, [1, 2])

    def test_a_missing_version_only_fails_what_uses_it(self):
        def load(v):
            if v != 1:
                raise RuntimeError("ResourceNotFoundException")
            return MASTER[1]
        lazy = K.LazyKeys(load)
        lazy.subkey(1, "persona_id")
        with self.assertRaises(RuntimeError):
            lazy.subkey(9, "persona_id")
        lazy.subkey(1, "email")                                                  # la versión 1 sigue funcionando

    def test_bad_key_length_is_rejected(self):
        with self.assertRaises(K.KeysError):
            K.LazyKeys(lambda v: b"corta").subkey(1, "persona_id")


class SubkeyTest(unittest.TestCase):
    def setUp(self):
        self.m = K.MasterKeys(MASTER)

    def test_deterministic_and_32_bytes(self):
        a = self.m.subkey(1, "persona_id")
        self.assertEqual(a, self.m.subkey(1, "persona_id"))
        self.assertEqual(len(a), 32)

    def test_domain_version_and_table_separate_the_keys(self):
        base = self.m.subkey(1, "persona_id")
        self.assertNotEqual(base, self.m.subkey(1, "email"))
        self.assertNotEqual(base, self.m.subkey(2, "persona_id"))
        t1 = self.m.subkey(1, "persona_id", table="clientes", isolation="table")
        t2 = self.m.subkey(1, "persona_id", table="ventas", isolation="table")
        self.assertEqual(len({base, t1, t2}), 3)
        self.assertEqual(base, self.m.subkey(1, "persona_id", table="clientes", isolation="project"))   # project ignora la tabla

    def test_matches_the_documented_derivation(self):
        exp = K.hkdf(MASTER[1], salt=b"cg3-anon-v1", info=b"domain=persona_id", length=32)
        self.assertEqual(self.m.subkey(1, "persona_id"), exp)
        exp_t = K.hkdf(MASTER[1], salt=b"cg3-anon-v1", info=b"domain=persona_id|table=clientes", length=32)
        self.assertEqual(self.m.subkey(1, "persona_id", table="clientes", isolation="table"), exp_t)

    def test_pinned_regression_vectors(self):
        """Vectores fijos (maestra = bytes 0..31 y 32..63): si cambian, cambiaron los tokens de TODOS los datos ya publicados
        y hay que subir key_version. No son vectores externos: fijan el comportamiento, el RFC 5869 verifica el HKDF."""
        self.assertEqual(self.m.subkey(1, "persona_id").hex(), "ae5b9abbb260d9566bff76bafa7eb1cb9dd21fbf9671beb3f839872f5ada630c")
        self.assertEqual(self.m.subkey(2, "email").hex(), "37c54e343858e661a91aa141ab2bacba0173730b043cb291169278330ab74490")
        self.assertEqual(self.m.subkey(1, "persona_id", table="clientes", isolation="table").hex(),
                         "af4bd6a95de9b5fb99f7e31ec09e3a0fffd63bbfa73234525f2893c4b1fd0b02")

    def test_invalid_inputs(self):
        for kw in ({"version": 3, "domain": "persona_id"}, {"version": 1, "domain": "Persona"}, {"version": 1, "domain": "a|b"},
                   {"version": 1, "domain": "x"}, {"version": 1, "domain": "persona_id", "isolation": "otra"},
                   {"version": 1, "domain": "persona_id", "isolation": "table"},
                   {"version": 1, "domain": "persona_id", "isolation": "table", "table": "a|b"}):
            with self.assertRaises(K.KeysError, msg=kw):
                self.m.subkey(kw.pop("version"), kw.pop("domain"), **kw)


if __name__ == "__main__":
    unittest.main()
