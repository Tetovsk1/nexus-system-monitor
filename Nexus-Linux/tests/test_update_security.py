"""Testes de segurança do updater: assinatura Ed25519, URLs e validação do zip."""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_update_crypto import (  # noqa: E402
    public_key_from_seed,
    sign,
    update_signing_payload,
    verify,
    verify_hex,
)

APP_PATH = pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"
TEST_SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
TEST_PUBLIC = public_key_from_seed(TEST_SEED).hex()
# RFC 8032, secção 7.1, TEST 1 (mensagem vazia).
RFC_PUBLIC = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
RFC_SIGNATURE = (
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)


def _load_ui_module():
    previous_local = os.environ.get("LOCALAPPDATA")
    tmp = tempfile.mkdtemp(prefix="nexus-update-tests-")
    os.environ["LOCALAPPDATA"] = tmp
    try:
        spec = importlib.util.spec_from_file_location(
            "nexus_pulse_update_tests", APP_PATH,
            loader=importlib.machinery.SourceFileLoader("nexus_pulse_update_tests", str(APP_PATH)))
        module = importlib.util.module_from_spec(spec)
        sys.modules["nexus_pulse_update_tests"] = module
        spec.loader.exec_module(module)
        return module, tmp
    finally:
        if previous_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = previous_local


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vector(self):
        self.assertEqual(public_key_from_seed(TEST_SEED).hex(), RFC_PUBLIC)
        self.assertEqual(sign(b"", TEST_SEED).hex(), RFC_SIGNATURE)
        self.assertTrue(verify(b"", bytes.fromhex(RFC_SIGNATURE), bytes.fromhex(RFC_PUBLIC)))

    def test_signature_and_tamper_detection(self):
        message = update_signing_payload("0.1 Pre-Release R16", "a" * 64)
        signature = sign(message, TEST_SEED)
        self.assertTrue(verify(message, signature, bytes.fromhex(TEST_PUBLIC)))
        self.assertTrue(verify_hex(message, signature.hex(), TEST_PUBLIC))
        self.assertFalse(verify(message + b"x", signature, bytes.fromhex(TEST_PUBLIC)))
        self.assertFalse(verify_hex(message, "00" * 64, TEST_PUBLIC))
        self.assertFalse(verify_hex(message, "not-hex", TEST_PUBLIC))


class UpdateSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module, cls.tmp = _load_ui_module()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _signed_manifest(self, version="0.1 Pre-Release R16", sha=None, url="NexusUpdate.zip"):
        digest = sha or ("b" * 64)
        signature = sign(update_signing_payload(version, digest), TEST_SEED).hex()
        return {"version": version, "sha256": digest, "url": url, "signature": signature}

    def test_remote_manifest_requires_valid_signature(self):
        source = "https://example.com/nexus/update.json"
        unsigned = {"version": "0.1 Pre-Release R16", "sha256": "b" * 64, "url": "u.zip"}
        with self.assertRaises(ValueError):
            self.module._validate_update_manifest(unsigned, source, public_key=TEST_PUBLIC)

        manifest = self._signed_manifest()
        version, digest = self.module._validate_update_manifest(
            manifest, source, public_key=TEST_PUBLIC)
        self.assertEqual(version, "0.1 Pre-Release R16")
        self.assertEqual(digest, "b" * 64)

        tampered = dict(manifest, version="9.9.9")
        with self.assertRaises(ValueError):
            self.module._validate_update_manifest(tampered, source, public_key=TEST_PUBLIC)

    def test_local_manifest_can_be_unsigned_but_hash_is_mandatory(self):
        manifest = {"version": "0.1 Pre-Release R16", "sha256": "c" * 64,
                    "url": "NexusUpdate.zip"}
        version, digest = self.module._validate_update_manifest(
            manifest, self.tmp + "/update.json", public_key=TEST_PUBLIC)
        self.assertEqual((version, digest), ("0.1 Pre-Release R16", "c" * 64))

        for bad_digest in ("", "abc", "z" * 64):
            with self.assertRaises(ValueError):
                self.module._validate_update_manifest(
                    dict(manifest, sha256=bad_digest), self.tmp + "/update.json",
                    public_key=TEST_PUBLIC)

    def test_signed_local_manifest_is_verified(self):
        manifest = self._signed_manifest()
        manifest["signature"] = "00" * 64
        with self.assertRaises(ValueError):
            self.module._validate_update_manifest(
                manifest, self.tmp + "/update.json", public_key=TEST_PUBLIC)

    def test_remote_sources_must_use_https(self):
        self.module._load_update_manifest  # existe
        with self.assertRaises(ValueError):
            self.module._load_update_manifest("http://example.com/update.json")
        with self.assertRaises(ValueError):
            self.module._update_asset_url({"url": "http://example.com/u.zip"},
                                          "https://example.com/update.json")
        with self.assertRaises(ValueError):
            self.module._download_file("http://example.com/u.zip", self.tmp + "/u.zip")

    def test_asset_url_resolution(self):
        manifest = {"url": "NexusUpdate-R16.zip"}
        self.assertEqual(
            self.module._update_asset_url(manifest, "https://example.com/nexus/update.json"),
            "https://example.com/nexus/NexusUpdate-R16.zip")
        self.assertEqual(
            self.module._update_asset_url({"url": "https://cdn.example.com/u.zip"},
                                          "https://example.com/update.json"),
            "https://cdn.example.com/u.zip")
        local_manifest = os.path.join(self.tmp, "update.json")
        self.assertEqual(
            self.module._update_asset_url(manifest, local_manifest),
            os.path.join(self.tmp, "NexusUpdate-R16.zip"))
        with self.assertRaises(ValueError):
            self.module._update_asset_url({"url": "../fora.zip"}, local_manifest)

    def _zip(self, entries):
        path = os.path.join(self.tmp, f"update-{len(os.listdir(self.tmp))}.zip")
        with zipfile.ZipFile(path, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
        return path

    def test_update_zip_accepts_expected_files(self):
        path = self._zip({
            "NexusPulse.pyw": "# app",
            "nexus_sensor_engine.py": "# engine",
            "nexus_update_crypto.py": "# crypto",
            "Nexus.ico": b"ico",
            "README.txt": "readme",
            "Nexus-CHANGELOG.md": "notas",
        })
        names = self.module._validate_update_zip(path)
        self.assertIn("NexusPulse.pyw", names)
        self.assertIn("nexus_update_crypto.py", names)

    def test_update_zip_rejects_traversal_and_unexpected_files(self):
        valid = {"NexusPulse.pyw": "# app", "nexus_sensor_engine.py": "# engine"}
        cases = [
            ("caminho com ..", {**valid, "../evil.py": "x"}),
            ("subpasta", {**valid, "sub/evil.py": "x"}),
            ("executável", {**valid, "payload.exe": "x"}),
            ("dll", {**valid, "evil.dll": "x"}),
            ("sem app", {"nexus_sensor_engine.py": "# engine"}),
            ("sem engine", {"NexusPulse.pyw": "# app"}),
        ]
        for label, entries in cases:
            with self.subTest(label):
                path = self._zip(entries)
                with self.assertRaises(ValueError):
                    self.module._validate_update_zip(path)

    def test_update_zip_rejects_non_zip(self):
        path = os.path.join(self.tmp, "not-a-zip.zip")
        pathlib.Path(path).write_bytes(b"isto nao e um zip")
        with self.assertRaises(ValueError):
            self.module._validate_update_zip(path)

    def test_persist_config_is_atomic(self):
        config_path = os.path.join(self.tmp, "config-test", "nexus_config.json")
        original_path = self.module.CONFIG_PATH
        self.module.CONFIG_PATH = config_path
        try:
            config = {"backup_retention": 2, "language": "pt", "ui": {"scale": 100}}
            self.module._persist_qt_config(config)
            with open(config_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["language"], "pt")
            self.assertFalse(os.path.exists(config_path + ".writing"))
            self.assertEqual(sorted(os.listdir(os.path.dirname(config_path))),
                             ["nexus_config.json"])
        finally:
            self.module.CONFIG_PATH = original_path


if __name__ == "__main__":
    unittest.main()
