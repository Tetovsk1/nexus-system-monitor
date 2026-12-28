"""Testes R21 sem Qt: defaults/migração, rede física e instalador em 5 línguas."""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nexus_sensor_engine as engine  # noqa: E402


APP_PATH = pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"
ISS_PATH = (APP_PATH.parent.parent / "nexus-entregar" / "installer" / "NexusPulse.iss")


def _load_app_module():
    previous_local = os.environ.get("LOCALAPPDATA")
    tmp = tempfile.mkdtemp(prefix="nexus-r21-")
    os.environ["LOCALAPPDATA"] = tmp
    try:
        spec = importlib.util.spec_from_file_location(
            "nexus_pulse_r21_test", APP_PATH,
            loader=importlib.machinery.SourceFileLoader("nexus_pulse_r21_test", str(APP_PATH)))
        module = importlib.util.module_from_spec(spec)
        sys.modules["nexus_pulse_r21_test"] = module
        spec.loader.exec_module(module)
        return module, tmp
    finally:
        if previous_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = previous_local


class DefaultsMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module, cls.tmp = _load_app_module()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_r21_defaults_are_enabled(self):
        cfg = self.module.DEFAULT_CONFIG
        self.assertTrue(cfg["start_with_windows"])
        self.assertTrue(cfg["ui"]["tray_enabled"])
        self.assertTrue(cfg["ui"]["tray_temperature"])
        self.assertTrue(cfg["ui"]["notify_critical"])
        self.assertEqual(cfg["ui"]["custom_cards"], [])
        self.assertEqual(self.module.CONFIG_FORMAT_VERSION, 4)

    def test_old_config_migrates_defaults_true_and_creates_backup(self):
        mod = self.module
        folder = tempfile.mkdtemp(prefix="nexus-migrate-", dir=self.tmp)
        config_path = os.path.join(folder, "nexus_config.json")
        legacy_path = os.path.join(folder, "nexus_config_legacy.json")
        old = {
            "config_format_version": 3,
            "start_with_windows": False,
            "ui": {
                "schema_version": mod.UI_CONFIG_SCHEMA_VERSION,
                "layout_schema_version": mod.UI_LAYOUT_SCHEMA_VERSION,
                "tray_enabled": False,
                "tray_temperature": False,
                "notify_critical": False,
                "custom_cards": [{"id": "custom_1", "device_id": "/disk/test",
                                  "name": "Disco Teste"}],
            },
        }
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(old, handle)
        old_config_path = mod.CONFIG_PATH
        old_legacy_path = mod.LEGACY_CONFIG_PATH
        mod.CONFIG_PATH = config_path
        mod.LEGACY_CONFIG_PATH = legacy_path
        try:
            migrated = mod.load_config()
            self.assertTrue(migrated["start_with_windows"])
            self.assertTrue(migrated["ui"]["tray_enabled"])
            self.assertTrue(migrated["ui"]["tray_temperature"])
            self.assertTrue(migrated["ui"]["notify_critical"])
            self.assertEqual(migrated["config_format_version"], 4)
            self.assertEqual(migrated["ui"]["custom_cards"][0]["id"], "custom_1")
            self.assertTrue(migrated["_config_migration"]["backup"])
            self.assertTrue(os.path.isfile(migrated["_config_migration"]["backup"]))
            # Uma configuração já migrada mantém escolhas explícitas do utilizador.
            with open(config_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            saved["ui"]["tray_enabled"] = False
            saved["start_with_windows"] = False
            with open(config_path, "w", encoding="utf-8") as handle:
                json.dump(saved, handle)
            reloaded = mod.load_config()
            self.assertFalse(reloaded["ui"]["tray_enabled"])
            self.assertFalse(reloaded["start_with_windows"])
        finally:
            mod.CONFIG_PATH = old_config_path
            mod.LEGACY_CONFIG_PATH = old_legacy_path


class NetworkSelectionTests(unittest.TestCase):
    def test_virtual_names(self):
        self.assertTrue(engine.is_virtual_network_name(
            "Ethernet-VirtualBox NDIS Light-Weight Filter-0000"))
        self.assertTrue(engine.is_virtual_network_name("WAN Miniport (IP)"))
        self.assertTrue(engine.is_virtual_network_name("Bluetooth Device (Personal Area Network)"))
        self.assertFalse(engine.is_virtual_network_name("Realtek PCIe GbE Family Controller"))
        self.assertFalse(engine.is_virtual_network_name("Intel(R) Wi-Fi 6 AX201 160MHz"))

    def test_summary_prefers_active_physical_nic(self):
        def reading(name, hw_name, value):
            return engine.SensorReading(
                sensor_id=f"{hw_name}:{name}", name=f"{hw_name} — {name}",
                value=value, unit="B/s", source="lhm", status=engine.SensorState.AVAILABLE,
                device_id=f"/nic/{hw_name}",
                metadata={"hardware_type": "Network", "hardware_name": hw_name,
                          "sensor_type": "Throughput"})
        snapshot = engine.SensorSnapshot()
        for item in (
            reading("Download Speed", "Ethernet", 1000.0),
            reading("Upload Speed", "Ethernet", 200.0),
            reading("Download Speed", "Ethernet-VirtualBox NDIS Light-Weight Filter-0000", 9999.0),
            reading("Download Speed", "Wi-Fi 2", 0.0),
        ):
            snapshot.add(item)
        values = engine.lhm_network_values(snapshot)
        self.assertEqual(values["name"], "Ethernet")
        self.assertEqual(values["download_bps"], 1000.0)
        self.assertEqual(values["adapter_count"], 1)
        self.assertEqual(values["adapters"], ["Ethernet"])


@unittest.skipUnless(ISS_PATH.is_file(), "instalador Inno Setup não incluído neste repositório")
class InstallerLocalizationTests(unittest.TestCase):
    LANGS = ("english", "portuguese", "french", "german", "spanish")

    @classmethod
    def setUpClass(cls):
        cls.text = ISS_PATH.read_text(encoding="utf-8")

    def _section(self, name):
        match = re.search(rf"^\[{name}\]\s*$(.*?)(?=^\[|\Z)", self.text,
                          re.MULTILINE | re.DOTALL)
        return match.group(1) if match else ""

    def test_five_languages_and_fallback_order(self):
        section = self._section("Languages")
        names = re.findall(r'Name:\s*"([^"]+)"', section)
        self.assertEqual(names, list(self.LANGS))
        self.assertIn("Default.isl", section)
        for filename in ("Portuguese.isl", "French.isl", "German.isl", "Spanish.isl"):
            self.assertIn(filename, section)
        # Inglês é a primeira entrada (fallback automático do Inno Setup).
        self.assertIn('Name: "english"; MessagesFile: "compiler:Default.isl"', section)

    def test_every_language_defines_all_custom_messages(self):
        section = self._section("CustomMessages")
        messages = {}
        for line in section.splitlines():
            match = re.match(r"\s*([a-z]+)\.([A-Za-z0-9_]+)=(.*)$", line)
            if match:
                messages.setdefault(match.group(1), {})[match.group(2)] = match.group(3)
        self.assertEqual(set(messages), set(self.LANGS))
        base_keys = set(messages["english"])
        self.assertGreaterEqual(len(base_keys), 20)
        for required in ("InstallingDependencies", "InstallingPySide", "PySideAttempt",
                         "PySideFailed", "PawnIOTask", "PawnIONotInstalled", "LaunchApp",
                         "PythonDownloadFailed", "PythonInstallFailed", "PythonNotFound"
                         if "PythonNotFound" in base_keys else "PythonInstalledNotFound",
                         "PythonRequired", "ServiceScriptMissing", "ServiceInstallFailed"):
            self.assertIn(required, base_keys)
        for lang in self.LANGS:
            self.assertEqual(set(messages[lang]), base_keys, f"faltam chaves em {lang}")
            for key, value in messages[lang].items():
                self.assertTrue(value.strip(), f"{lang}.{key} vazio")
        # As mensagens principais estão realmente traduzidas (não copiadas do inglês).
        for lang, key in (("portuguese", "LaunchApp"), ("french", "LaunchApp"),
                          ("german", "LaunchApp"), ("spanish", "LaunchApp")):
            self.assertNotEqual(messages[lang][key], messages["english"][key])

    def test_no_hardcoded_portuguese_user_messages_in_code(self):
        code = self._section("Code")
        for legacy in ("Não foi possível descarregar o Python",
                       "A instalação automática do Python falhou",
                       "O Python foi instalado mas não foi encontrado",
                       "O Python 3.11 ou mais recente é necessário",
                       "Script do serviço em falta",
                       "Não foi possível registar o serviço de sensores"):
            self.assertNotIn(legacy, code)
        self.assertNotIn("Abrir o Nexus Pulse agora", self._section("Run"))
        self.assertNotIn("Desinstalar Nexus Pulse", self._section("Icons"))
        # Todas as MsgBox do [Code] usam mensagens localizadas (sem literais em pt).
        for match in re.finditer(r"MsgBox\(([^\n]+)", code):
            arg = match.group(1)
            self.assertTrue(
                arg.lstrip().startswith("ExpandConstant('{cm:")
                or arg.lstrip().startswith("FmtMessage(ExpandConstant('{cm:"),
                f"MsgBox sem mensagem localizada: {arg[:80]}")


if __name__ == "__main__":
    unittest.main()
