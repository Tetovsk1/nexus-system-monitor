"""Smoke tests offscreen da janela principal (PySide6).

Constrói a NexusPreview com um backend falso (sem tocar no serviço/sensores
reais), alimenta um payload completo e verifica navegação, foco por secção e
fecho. Os ficheiros de runtime (config, ícones do tema) vão para uma pasta
temporária para nunca tocar a configuração do utilizador.
"""
import copy
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover - só acontece sem PySide6 instalado
    QtCore = None
    QtWidgets = None


APP_PATH = pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"


def _load_ui_module():
    """Carrega o .pyw com LOCALAPPDATA temporário (não escreve na pasta real)."""
    previous_local = os.environ.get("LOCALAPPDATA")
    previous_disable = os.environ.get("NEXUS_DISABLE_SYSTEM_INTEGRATION")
    tmp = tempfile.mkdtemp(prefix="nexus-ui-smoke-")
    os.environ["LOCALAPPDATA"] = tmp
    # Os testes nunca podem alterar a chave Run/bandeja do utilizador real.
    os.environ["NEXUS_DISABLE_SYSTEM_INTEGRATION"] = "1"
    try:
        spec = importlib.util.spec_from_file_location(
            "nexus_pulse_ui_smoke", APP_PATH,
            loader=importlib.machinery.SourceFileLoader("nexus_pulse_ui_smoke", str(APP_PATH)))
        module = importlib.util.module_from_spec(spec)
        sys.modules["nexus_pulse_ui_smoke"] = module
        spec.loader.exec_module(module)
        return module, tmp
    finally:
        if previous_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = previous_local
        if previous_disable is None:
            os.environ.pop("NEXUS_DISABLE_SYSTEM_INTEGRATION", None)
        else:
            os.environ["NEXUS_DISABLE_SYSTEM_INTEGRATION"] = previous_disable


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def emit(self, *args):
        for slot in list(self._slots):
            slot(*args)


def _make_fake_backend_class():
    if QtCore is None:
        return None

    class _FakeBackend(QtCore.QObject):
        finished = QtCore.Signal()

        def __init__(self):
            super().__init__()
            self.bridge_ready = _FakeSignal()
            self.bridge_readings = _FakeSignal()
            self.bridge_status = _FakeSignal()
            self.bridge_error = _FakeSignal()
            self.invoked = []
            self.started = False
            self.stopped = False

        def start(self):
            self.started = True

        def invoke(self, method, *args):
            self.invoked.append((method, args))

        def stop(self):
            self.stopped = True

        def isRunning(self):
            return False

    return _FakeBackend


def _payload(config):
    gpu_values = {
        "temp": 60.0, "usage": 40.0, "vram_usage": 2.0, "vram_total_gb": 8.0,
        "vram_unit": "GB", "clock": 1800.0, "power": 100.0, "hotspot": 70.0,
        "vram_temp": 65.0, "vram_clock": 1750.0,
    }
    return {
        "config": config,
        "gpu_inventory": [{"device_id": "/gpu-amd/0", "name": "AMD Radeon RX 6650 XT"}],
        "memory_modules": [{"label": "DIMM 1", "capacity_gb": 16}],
        "kraken": {},
        "cpu_temp": 55.0,
        "core_freqs": {"C0": 4200.0, "C1": 4100.0},
        "core_usage": {"C0": 22.0, "C1": 31.0},
        "core_entries": [],
        "core_summary": "2 cores",
        "ram_temps": [["DIMM 1", 38.0]],
        "ram_used_gb": 8.0,
        "ram_total_gb": 32.0,
        "ram_usage_pct": 25.0,
        "cpu_power": 45.0,
        "ram_power": None,
        "cpu_fan_rpm": 900.0,
        "gpu": dict(gpu_values),
        "gpus": [{"device_id": "/gpu-amd/0", "name": "AMD Radeon RX 6650 XT",
                  "values": dict(gpu_values)}],
        "network": {
            "name": "Wi-Fi", "download_bps": 36500000.0, "upload_bps": 350000.0,
            "downloaded_gb": 36.0, "uploaded_gb": 0.56, "utilization_pct": 16.0,
            "adapter_count": 1, "adapters": ["Wi-Fi"],
        },
        "disk_c": {"total_gb": 500.0, "used_gb": 250.0, "free_gb": 250.0,
                   "percent": 50.0},
        "core_thread_usage": {},
        "error": None,
        "status": "Em direto",
        "cooling_mode": "air",
        "cooling_name": "Air Cooler",
        "cpu_name": "AMD Ryzen 7 5800X",
        "gpu_name": "AMD Radeon RX 6650 XT",
        "memory_name": "Memória",
        "sensor_snapshot": None,
    }


@unittest.skipIf(QtWidgets is None, "PySide6 não está instalado")
class MainWindowSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.module, cls.tmp = _load_ui_module()
        cls.fake_backend_cls = _make_fake_backend_class()
        cls.original_backend = cls.module.BackendRuntime
        cls.module.BackendRuntime = cls.fake_backend_cls

    @classmethod
    def tearDownClass(cls):
        cls.module.BackendRuntime = cls.original_backend
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.window = self.module.NexusPreview()
        self.addCleanup(self._destroy_window)

    def _destroy_window(self):
        try:
            self.window.hide()
            self.window.deleteLater()
            self.app.processEvents()
        except Exception:
            pass

    def _config(self):
        config = copy.deepcopy(self.module.DEFAULT_CONFIG)
        config.setdefault("ui", {})["tour_completed"] = True
        config["ui"]["setup_completed"] = True
        return config

    def test_window_builds_with_section_navigation(self):
        self.assertTrue(self.window.backend.started)
        self.assertEqual(
            list(self.window._nav_buttons.keys()),
            ["all", "cooling", "cpu", "gpu", "memory", "network", "storage", "sensors"],
        )
        self.assertEqual(self.window._section, "all")
        titles = [card.title_label.text() for card in self.window.dashboard.cards]
        self.assertTrue(any("Ryzen" in title or "CPU" in title for title in titles))

    def test_first_payload_marks_window_live_and_updates_cards(self):
        config = self._config()
        self.window._sync_config(config)
        received = []
        self.window.first_reading_ready.connect(lambda: received.append(True))

        self.window.on_backend_data(_payload(config))
        self.app.processEvents()

        self.assertTrue(self.window._first_reading_ready)
        self.assertEqual(received, [True])
        self.assertEqual(self.window.status.text(), "Em direto")

    def test_focus_switches_section(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.app.processEvents()

        for section in ("cpu", "gpu", "memory", "cooling", "all"):
            self.window.dashboard.set_focus(section)
            self.app.processEvents()
            self.assertEqual(self.window.dashboard._focus, section)

    def test_show_and_paint_overview_without_qt_errors(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        errors = []

        def handler(message_type, context, message):
            errors.append(str(message))

        previous = QtCore.qInstallMessageHandler(handler)
        try:
            self.window.show()
            self.app.processEvents()
            pixmap = self.window.grab()
            self.app.processEvents()
        finally:
            QtCore.qInstallMessageHandler(previous)
        self.assertFalse(pixmap.isNull())
        python_errors = [m for m in errors
                         if "Error calling Python override" in m or "NameError" in m]
        self.assertEqual(python_errors, [])

    def test_close_event_accepts_when_backend_not_running(self):
        event = QtCore.QEvent(QtCore.QEvent.Type.Close)
        self.window.closeEvent(event)
        self.assertTrue(event.isAccepted())

    @staticmethod
    def _snapshot():
        def reading(sensor_id, name, value, unit, sensor_type):
            return {
                "sensor_id": sensor_id, "name": name, "value": value, "unit": unit,
                "source": "teste", "available": True, "status": "AVAILABLE",
                "device_id": "/disk/test",
                "metadata": {"hardware_device_id": "/disk/test",
                             "hardware_type": "Storage",
                             "hardware_name": "Disco Teste",
                             "sensor_type": sensor_type},
            }
        return {"readings": {
            "disk_temp": reading("disk_temp", "Disco Teste — Temperature", 41.0, "°C", "Temperature"),
            "disk_used": reading("disk_used", "Disco Teste — Used Space", 55.0, "%", "Load"),
        }}

    def test_overview_network_disk_cards_and_font_boost(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.app.processEvents()
        dashboard = self.window.dashboard
        cards = {card.key: card for card in dashboard.cards}
        self.assertIn("network", cards)
        self.assertIn("disk_c", cards)
        self.assertEqual(dashboard.network_adapter.text(),
                         self.module.tr(config, "network_adapter").format(name="Wi-Fi"))
        self.assertIn("34.8 MB/s", dashboard.net_download.value_label.text())
        self.assertIn("50%", dashboard.disk_usage.value_label.text())
        self.assertIn("250.0", dashboard.disk_free.value_label.text())
        self.assertIn("GB", dashboard.disk_free.value_label.text())
        self.assertIn("font-size: 14px", self.window._stylesheet())

    def test_custom_sensor_card_is_persisted_restored_and_can_be_hidden(self):
        config = self._config()
        config["_ui_language"] = "pt"
        self.window._sync_config(config)
        payload = _payload(config)
        payload["sensor_snapshot"] = self._snapshot()
        self.window.on_backend_data(payload)
        self.app.processEvents()
        dashboard = self.window.dashboard
        card = dashboard.add_custom_card("Disco Teste")
        self.assertIsNotNone(card)
        self.assertEqual(len(dashboard.custom_cards), 1)
        entry = dashboard.custom_cards[0]
        self.assertIn(card, dashboard.cards)
        self.assertEqual(entry["device_id"], "/disk/test")
        self.assertEqual(entry["category"], "storage")
        self.assertEqual(entry["panel"]._matched, 2)
        self.assertEqual(card.subtitle_label.text(), "Disco Teste")
        self.assertEqual(card.title_label.text(), "Disco")
        # A aba é por tipo (Disco/Disco, plural com o card extra), não pelo modelo.
        self.assertIn("storage", self.window._nav_keys)
        self.assertEqual(self.window._nav_buttons["storage"].text(), "Discos")
        self.assertNotIn(card.key, self.window._nav_keys)
        self.assertTrue(entry["panel"].isHidden())
        saved = self.window.current_config["ui"]["custom_cards"]
        self.assertEqual(saved[-1]["id"], card.key)
        self.assertEqual(saved[-1]["device_id"], "/disk/test")
        self.assertEqual(saved[-1]["name"], "Disco Teste")
        self.assertEqual(saved[-1]["category"], "storage")

        # Na aba Discos aparece o painel "Detalhes do volume X:\" de cada disco
        # adicionado à Visão geral (não uma lista de sensores de todos os discos).
        self.window._select_section("storage")
        self.app.processEvents()
        self.assertTrue(entry["panel"].isHidden())
        self.assertTrue(dashboard.storage_panel.isHidden())
        self.assertFalse(dashboard.disk_detail_widget.isHidden())
        self.assertFalse(entry["detail_widget"].isHidden())
        self.assertTrue(entry["detail_title"].text().startswith("Detalhes do volume"))
        self.window._select_section("all")
        self.app.processEvents()
        self.assertTrue(entry["panel"].isHidden())
        self.assertTrue(dashboard.storage_panel.isHidden())
        self.assertTrue(dashboard.disk_detail_widget.isHidden())
        self.assertTrue(entry["detail_widget"].isHidden())

        # Simula um novo arranque com a configuração guardada.
        reloaded = self.module.NexusPreview()
        self.addCleanup(lambda: (reloaded.hide(), reloaded.deleteLater()))
        reloaded_config = copy.deepcopy(self.window.current_config)
        reloaded_payload = _payload(reloaded_config)
        reloaded_payload["config"] = reloaded_config
        reloaded_payload["sensor_snapshot"] = self._snapshot()
        reloaded.on_backend_data(reloaded_payload)
        self.app.processEvents()
        self.assertEqual(len(reloaded.dashboard.custom_cards), 1)
        self.assertEqual(reloaded.dashboard.custom_cards[0]["card"].title_label.text(),
                         "Disco")
        self.assertEqual(reloaded.dashboard.custom_cards[0]["card"].subtitle_label.text(),
                         "Disco Teste")
        self.assertEqual(reloaded.dashboard.custom_cards[0]["panel"]._matched, 2)

        # Ocultar remove o card personalizado da config e a aba volta a singular.
        key = card.key
        dashboard._hide_card(key)
        self.app.processEvents()
        self.assertEqual(dashboard.custom_cards, [])
        self.assertNotIn(key, self.window._nav_keys)
        self.assertEqual(self.window._nav_buttons["storage"].text(), "Disco")
        saved_after = self.window.current_config["ui"].get("custom_cards") or []
        self.assertFalse(any(item.get("id") == key for item in saved_after))

    def test_collapse_only_config_change_skips_full_rebuild(self):
        config = self._config()
        config["_ui_language"] = "pt"
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.app.processEvents()
        dashboard = self.window.dashboard
        cards = {card.key: card for card in dashboard.cards}
        ids = {key: id(card) for key, card in cards.items()}
        calls = {"place": 0, "apply": 0, "translate": 0}
        original_place = dashboard._place_cards
        original_apply = dashboard.apply_config
        original_translate = self.window._retranslate_shell
        def place(*args, **kwargs):
            calls["place"] += 1
            return original_place(*args, **kwargs)
        def apply(*args, **kwargs):
            calls["apply"] += 1
            return original_apply(*args, **kwargs)
        def translate(*args, **kwargs):
            calls["translate"] += 1
            return original_translate(*args, **kwargs)
        dashboard._place_cards = place
        dashboard.apply_config = apply
        self.window._retranslate_shell = translate
        self.addCleanup(setattr, dashboard, "_place_cards", original_place)
        self.addCleanup(setattr, dashboard, "apply_config", original_apply)
        self.addCleanup(setattr, self.window, "_retranslate_shell", original_translate)

        card = cards["cpu"]
        card.toggle_body()
        self.assertTrue(card._collapsed)
        collapsed_config = copy.deepcopy(self.window.current_config)
        collapsed_config["ui"].setdefault("collapsed", {})["cpu"] = True
        self.window._sync_config(collapsed_config)
        self.app.processEvents()
        self.assertEqual(calls, {"place": 0, "apply": 0, "translate": 0})
        self.assertTrue(card._collapsed)
        self.assertTrue(card.body.isHidden())
        self.assertFalse(card.summary_label.isHidden())
        self.assertEqual({key: id(c) for key, c in cards.items()}, ids)

        expanded_config = copy.deepcopy(self.window.current_config)
        expanded_config["ui"]["collapsed"]["cpu"] = False
        self.window._sync_config(expanded_config)
        self.app.processEvents()
        self.assertEqual(calls, {"place": 0, "apply": 0, "translate": 0})
        self.assertFalse(card._collapsed)
        self.assertFalse(card.body.isHidden())

    def test_network_and_storage_tabs_show_full_detail(self):
        config = self._config()
        config["_ui_language"] = "pt"
        self.window._sync_config(config)
        payload = _payload(config)
        payload["sensor_snapshot"] = self._rich_snapshot()
        self.window.on_backend_data(payload)
        self.app.processEvents()
        dashboard = self.window.dashboard

        self.window._select_section("network")
        self.app.processEvents()
        self.assertEqual(dashboard._focus, "network")
        self.assertFalse(dashboard.network_panel.isHidden())
        self.assertFalse(dashboard.network_card.isHidden())
        self.assertTrue(dashboard.sensor_panel.isHidden())
        self.assertGreater(dashboard.network_panel._matched, 0)

        self.window._select_section("storage")
        self.app.processEvents()
        self.assertEqual(dashboard._focus, "storage")
        self.assertFalse(dashboard.disk_detail_widget.isHidden())
        self.assertFalse(dashboard.disk_card.isHidden())
        self.assertIn("41", dashboard.disk_detail_temp.value_label.text())
        self.assertIn("41", dashboard.disk_temp.value_label.text())
        self.assertIn("35", dashboard.disk_detail_activity.value_label.text())
        self.assertIn("%", dashboard.disk_detail_activity.value_label.text())
        self.assertIn("35", dashboard.disk_activity.value_label.text())
        self.assertTrue(dashboard.storage_panel.isHidden())
        self.assertIn("250.0 / 500.0 GB", dashboard.disk_card.summary_label.text())

    def test_sensors_filter_noise_and_adapt_columns(self):
        config = self._config()
        config["_ui_language"] = "pt"
        self.window._sync_config(config)
        payload = _payload(config)
        payload["sensor_snapshot"] = self._rich_snapshot()
        self.window.on_backend_data(payload)
        self.app.processEvents()
        self.window._select_section("sensors")
        self.app.processEvents()
        panel = self.window.dashboard.sensor_panel
        self.assertFalse(panel.other_adapters_button.isHidden())
        filtered = panel._matched
        self.assertGreater(filtered, 0)
        panel.other_adapters_button.setChecked(True)
        self.app.processEvents()
        self.assertGreater(panel._matched, filtered)
        self.assertIn("Ethernet-VirtualBox", str(
            [panel._readings.get(sid, {}).get("metadata", {}).get("hardware_name")
             for sid in panel._value_labels]))
        panel.other_adapters_button.setChecked(False)
        self.app.processEvents()

        grid_cls = self.module.SensorGroupGrid
        grid = grid_cls()
        widgets = [QtWidgets.QFrame() for _ in range(4)]
        grid.set_widgets(widgets)
        grid.show()
        grid.resize(300, 200)
        self.app.processEvents()
        self.assertEqual(grid._columns, 1)
        self.assertTrue(all(widget.minimumWidth() >= 200 for widget in widgets))
        grid.resize(1000, 200)
        self.app.processEvents()
        self.assertEqual(grid._columns, 4)
        self.assertGreaterEqual(grid.height(), 60)
        self.assertTrue(all(widget.height() >= widget.sizeHint().height()
                            for widget in widgets))
        grid.resize(300, 200)
        self.app.processEvents()
        self.assertEqual(grid._columns, 1)
        grid.deleteLater()

        elided = self.module.ElidedLabel("Nome muito comprido do sensor")
        elided.resize(80, 20)
        self.assertEqual(elided.toolTip(), "Nome muito comprido do sensor")
        self.assertLessEqual(elided.sizeHint().width(), 154)
        elided.deleteLater()

    def test_header_keeps_nav_labels_complete_at_target_widths(self):
        config = self._config()
        config["_ui_language"] = "pt"
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.app.processEvents()
        self.window.show()
        self.app.processEvents()
        try:
            for width in (700, 900, 1000, 1152, 1280, 1600):
                self.window.resize(width, 760)
                self.app.processEvents()
                self.app.processEvents()
                header = self.window.findChild(QtWidgets.QFrame, "appHeader")
                self.assertEqual(header.width(), width)
                nav_bar = self.window._nav_bar
                for key, button in self.window._nav_buttons.items():
                    self.assertGreaterEqual(
                        button.width(), button.sizeHint().width(),
                        f"{key} cortado em {width}px")
                    self.assertGreaterEqual(button.height(), button.sizeHint().height())
                    self.assertLessEqual(button.geometry().right(), nav_bar.width())
                    self.assertLessEqual(
                        button.fontMetrics().horizontalAdvance(button.text()),
                        button.width(), f"texto de {key} cortado em {width}px")
                self.assertGreaterEqual(nav_bar.height(), nav_bar.minimumHeight())
                self.assertGreaterEqual(
                    header.height(),
                    nav_bar.minimumHeight() + header.layout().contentsMargins().top()
                    + header.layout().contentsMargins().bottom())
        finally:
            self.window.hide()

    @staticmethod
    def _rich_snapshot():
        def reading(sensor_id, hw_id, hw_name, hw_type, name, value, unit, sensor_type,
                    available=True):
            return {
                "sensor_id": sensor_id, "name": name, "value": value, "unit": unit,
                "source": "teste", "available": available,
                "status": "AVAILABLE" if available else "UNAVAILABLE",
                "device_id": hw_id,
                "metadata": {"hardware_device_id": hw_id, "hardware_type": hw_type,
                             "hardware_name": hw_name, "sensor_type": sensor_type},
            }
        return {"readings": {
            "eth_dl": reading("eth_dl", "/nic/real", "Ethernet", "Network",
                              "Ethernet — Download Speed", 1250000.0, "B/s", "Throughput"),
            "eth_ul": reading("eth_ul", "/nic/real", "Ethernet", "Network",
                              "Ethernet — Upload Speed", 250000.0, "B/s", "Throughput"),
            "virt_dl": reading("virt_dl", "/nic/vbox",
                               "Ethernet-VirtualBox NDIS Light-Weight Filter-0000", "Network",
                               "Ethernet-VirtualBox — Download Speed", 5000.0, "B/s", "Throughput"),
            "idle_dl": reading("idle_dl", "/nic/wifi2", "Wi-Fi 2", "Network",
                               "Wi-Fi 2 — Download Speed", 0.0, "B/s", "Throughput"),
            "disk_temp": reading("disk_temp", "/disk/test", "Disco Teste", "Storage",
                                 "Disco Teste — Temperature", 41.0, "°C", "Temperature"),
            "disk_activity": reading("disk_activity", "/disk/test", "Disco Teste", "Storage",
                                     "Disco Teste — Total Activity", 35.0, "%", "Load"),
            "disk_used": reading("disk_used", "/disk/test", "Disco Teste", "Storage",
                                 "Disco Teste — Used Space", 55.0, "%", "Load"),
        }}

    def test_hiding_and_restoring_builtin_network_card_persists(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        dashboard = self.window.dashboard
        dashboard._hide_card("network")
        self.app.processEvents()
        self.assertIn("network", self.window.current_config["ui"]["hidden_cards"])
        self.assertTrue(dashboard.network_card._hidden_by_user)
        restored = copy.deepcopy(self.window.current_config)
        restored["ui"]["hidden_cards"] = [
            key for key in restored["ui"]["hidden_cards"] if key != "network"]
        self.window._sync_config(restored)
        self.app.processEvents()
        self.assertFalse(dashboard.network_card._hidden_by_user)

    def test_history_records_and_exports_csv_and_json(self):
        config = self._config()
        self.window._sync_config(config)
        image = _payload(config)
        image["timestamp"] = 1
        self.window.on_backend_data(image)
        image2 = _payload(config)
        image2["cpu_temp"] = 61.5
        image2["ram_usage_pct"] = 44.0
        self.window.on_backend_data(image2)
        self.app.processEvents()

        samples = self.window.history.samples()
        self.assertGreaterEqual(len(samples), 2)
        self.assertEqual(samples[-1]["cpu_temp"], 61.5)

        out_dir = tempfile.mkdtemp(prefix="nexus-history-", dir=self.tmp)
        csv_path = os.path.join(out_dir, "history.csv")
        json_path = os.path.join(out_dir, "history.json")
        self.module.export_history_csv(samples, csv_path)
        self.module.export_history_json(samples, json_path, "test-version")
        with open(csv_path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(lines[0].split(",")[0], "timestamp")
        self.assertGreaterEqual(len(lines), 3)
        with open(json_path, "r", encoding="utf-8") as handle:
            exported = json.load(handle)
        self.assertEqual(exported["version"], "test-version")
        self.assertEqual(exported["sample_count"], len(samples))
        self.assertEqual(exported["samples"][-1]["cpu_temp_c"], 61.5)
        self.window.history.clear()
        self.assertEqual(len(self.window.history), 0)

    def test_critical_alerts_cover_all_metrics_and_respect_cooldown(self):
        config = self._config()
        config["ui"]["notify_critical"] = True
        config["ui"]["tray_temperature"] = True
        self.window._sync_config(config)

        class FakeTray:
            def __init__(self):
                self.messages = []
                self.tooltip = ""

            def isVisible(self):
                return True

            def setToolTip(self, text):
                self.tooltip = text

            def showMessage(self, title, message, icon=None, duration=0):
                self.messages.append((title, message))

        tray = FakeTray()
        self.window.tray_icon = tray
        data = _payload(config)
        data["cpu_temp"] = 99.0
        data["ram_usage_pct"] = 97.0
        data["gpu"].update({"temp": 95.0, "hotspot": 110.0})
        data["kraken"] = {"liquid": 55.0}
        self.window._update_tray(data)
        self.assertEqual(len(tray.messages), 5)
        self.assertIn("CPU", tray.tooltip)
        self.window._update_tray(data)
        self.assertEqual(len(tray.messages), 5)
        data["cpu_temp"] = 50.0
        data["ram_usage_pct"] = 20.0
        data["gpu"].update({"temp": 50.0, "hotspot": 60.0})
        data["kraken"] = {"liquid": 30.0}
        self.window._update_tray(data)
        self.assertEqual(len(tray.messages), 5)

    def test_history_dialog_and_more_menu_include_new_features(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.app.processEvents()
        dialog = self.module.HistoryDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertGreaterEqual(dialog.table.rowCount(), 1)
        self.assertEqual(dialog.table.item(0, 1).text(), "55.0")
        dialog.close()
        labels = [action.text() for action in self.window._build_more_menu().actions()]
        self.assertIn(self.module.tr(config, "menu_history"), labels)
        self.assertIn(self.module.tr(config, "menu_mini_hud"), labels)

    def test_mini_hud_toggles_and_shows_metrics(self):
        config = self._config()
        self.window._sync_config(config)
        self.window.on_backend_data(_payload(config))
        self.window.toggle_mini_hud()
        self.assertTrue(self.window.mini_hud.isVisible())
        self.assertIn("CPU", self.window.mini_hud.label.text())
        self.assertIn("RAM", self.window.mini_hud.label.text())
        self.window.toggle_mini_hud()
        self.assertFalse(self.window.mini_hud.isVisible())

    def test_runtime_log_rotates_when_over_limit(self):
        mod = self.module
        old_path = mod._RUNTIME_LOG_PATH
        old_max = mod._RUNTIME_LOG_MAX_BYTES
        base = os.path.join(self.tmp, "rotate")
        os.makedirs(base, exist_ok=True)
        log_path = os.path.join(base, "nexus_runtime.log")
        mod._RUNTIME_LOG_PATH = log_path
        mod._RUNTIME_LOG_MAX_BYTES = 100
        try:
            mod._write_runtime_log("a" * 150)
            mod._write_runtime_log("b" * 150)
            self.assertTrue(os.path.isfile(log_path))
            self.assertTrue(os.path.isfile(log_path + ".1"))
            with open(log_path, "r", encoding="utf-8") as handle:
                self.assertIn("b" * 20, handle.read())
            with open(log_path + ".1", "r", encoding="utf-8") as handle:
                self.assertIn("a" * 20, handle.read())
        finally:
            mod._RUNTIME_LOG_PATH = old_path
            mod._RUNTIME_LOG_MAX_BYTES = old_max


if __name__ == "__main__":
    unittest.main()
