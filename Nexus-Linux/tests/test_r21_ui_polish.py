"""R21: polimento dos Discos, abas focadas a largura total e colapso estável."""
import copy
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover
    QtCore = QtWidgets = None

import test_ui_smoke as smoke  # noqa: E402


def _reading(sensor_id, hw_id, hw_name, hw_type, name, value, unit, sensor_type):
    return {
        "sensor_id": sensor_id, "name": name, "value": value, "unit": unit,
        "source": "teste", "available": True, "status": "AVAILABLE",
        "device_id": hw_id,
        "metadata": {"hardware_device_id": hw_id, "hardware_type": hw_type,
                     "hardware_name": hw_name, "sensor_type": sensor_type},
    }


def _storage_snapshot(model="CT500MX500SSD1"):
    return {"readings": {
        "ct_temp": _reading("ct_temp", "/disk/ct", model, "Storage",
                            f"{model} — Temperature", 41.0, "°C", "Temperature"),
        "ct_used": _reading("ct_used", "/disk/ct", model, "Storage",
                            f"{model} — Used Space", 78.0, "%", "Load"),
        "ct_activity": _reading("ct_activity", "/disk/ct", model, "Storage",
                                f"{model} — Total Activity", 3.0, "%", "Load"),
        "c_temp": _reading("c_temp", "/disk/ne", "NE-1TB 2280", "Storage",
                           "NE-1TB 2280 — Composite Temperature", 54.0, "°C", "Temperature"),
        "c_activity": _reading("c_activity", "/disk/ne", "NE-1TB 2280", "Storage",
                               "NE-1TB 2280 — Total Activity", 4.0, "%", "Load"),
        "c_life": _reading("c_life", "/disk/ne", "NE-1TB 2280", "Storage",
                           "NE-1TB 2280 — Life", 65.0, "%", "Level"),
        "c_read": _reading("c_read", "/disk/ne", "NE-1TB 2280", "Storage",
                           "NE-1TB 2280 — Read Rate", 167.6, "KB/s", "Throughput"),
        "c_write": _reading("c_write", "/disk/ne", "NE-1TB 2280", "Storage",
                            "NE-1TB 2280 — Write Rate", 0.0, "B/s", "Throughput"),
    }}


@unittest.skipIf(QtWidgets is None, "PySide6 não está instalado")
class UiPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.module, cls.tmp = smoke._load_ui_module()
        cls.fake_backend_cls = smoke._make_fake_backend_class()
        cls.original_backend = cls.module.BackendRuntime
        cls.module.BackendRuntime = cls.fake_backend_cls

    @classmethod
    def tearDownClass(cls):
        cls.module.BackendRuntime = cls.original_backend
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _build(self, width=1200, snapshot=None):
        window = self.module.NexusPreview()
        self.addCleanup(lambda: (window.hide(), window.deleteLater()))
        config = copy.deepcopy(self.module.DEFAULT_CONFIG)
        config["_ui_language"] = "pt"
        config["ui"]["tour_completed"] = True
        config["ui"]["setup_completed"] = True
        window._sync_config(config)
        payload = smoke._payload(config)
        if snapshot is not None:
            payload["sensor_snapshot"] = snapshot
        window.on_backend_data(payload)
        window.show()
        window.resize(width, 800)
        self.app.processEvents()
        self.app.processEvents()
        return window, config

    def _fake_drive_map(self, entries):
        cache = self.module._STORAGE_DRIVE_MAP_CACHE
        old_time, old_entries = cache["time"], list(cache["entries"])
        cache["time"] = time.time()
        cache["entries"] = list(entries)
        def restore():
            cache["time"] = old_time
            cache["entries"] = old_entries
        self.addCleanup(restore)

    def test_storage_cards_have_letter_model_and_sit_side_by_side(self):
        self._fake_drive_map([
            {"letter": "C", "model": "NE-1TB 2280", "size": 1024},
            {"letter": "F", "model": "CT500MX500SSD1", "size": 500},
        ])
        window, config = self._build(1200, _storage_snapshot())
        dashboard = window.dashboard
        card = dashboard.add_custom_card("CT500MX500SSD1")
        self.app.processEvents()
        self.assertEqual(card.title_label.text(), "Disco F:")
        self.assertEqual(card.subtitle_label.text(), "CT500MX500SSD1")
        self.assertFalse(card.subtitle_label.isHidden())
        self.assertEqual(dashboard.disk_card.title_label.text(), "Disco C:")
        self.assertEqual(dashboard.disk_card.subtitle_label.text(), "NE-1TB 2280")

        window._select_section("storage")
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(dashboard.disk_card.isHidden())
        self.assertFalse(card.isHidden())
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._masonry_host)
        self.assertEqual(dashboard._masonry_left_layout.spacing(), 8)
        self.assertEqual(dashboard._masonry_right_layout.spacing(), 8)
        entry = dashboard.custom_cards[0]
        self.assertTrue(dashboard.storage_panel.isHidden())
        self.assertTrue(entry["panel"].isHidden())
        self.assertFalse(dashboard.disk_detail_widget.isHidden())
        self.assertFalse(entry["detail_widget"].isHidden())
        self.assertEqual(entry["detail_title"].text(), "Detalhes do volume F:\\")
        self.assertEqual(dashboard.disk_detail_title.text(), "Detalhes do volume C:\\")
        # Cada coluna tem o seu card e logo por baixo o respetivo detalhe.
        columns = []
        for layout in (dashboard._masonry_left_layout, dashboard._masonry_right_layout):
            widgets = [layout.itemAt(i).widget() for i in range(layout.count())
                       if layout.itemAt(i).widget() is not None]
            columns.append(widgets)
        self.assertEqual(len(columns[0]), 2)
        self.assertEqual(len(columns[1]), 2)
        pair_by_card = {widgets[0]: widgets[1] for widgets in columns}
        self.assertIs(pair_by_card[dashboard.disk_card], dashboard.disk_detail_widget)
        self.assertIs(pair_by_card[card], entry["detail_widget"])
        # Larguras iguais e detalhe imediatamente por baixo do card (8 px).
        self.assertEqual(dashboard.disk_card.width(), card.width())
        self.assertEqual(dashboard.disk_detail_widget.width(),
                         entry["detail_widget"].width())
        for widgets in columns:
            top, bottom = widgets
            self.assertLess(top.geometry().y(), bottom.geometry().y())
        self.assertEqual(dashboard.disk_card.title_label.font(),
                         card.title_label.font())
        self.assertFalse(dashboard.disk_detail_life.isHidden())
        self.assertIn("65", dashboard.disk_detail_life.value_label.text())
        self.assertFalse(dashboard.disk_detail_transfer.isHidden())
        self.assertIn("KB/s", dashboard.disk_detail_transfer.value_label.text())

    def test_edit_mode_darkens_and_drag_drop_reorders(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        baseline_left, baseline_right = dashboard._masonry_split(dashboard._overview_cards())
        window.toggle_edit_layout(True)
        self.app.processEvents()
        self.assertTrue(window.edit_layout_button.isChecked())
        self.assertTrue(dashboard.edit_mode)
        self.assertFalse(dashboard._edit_banner.isHidden())
        self.assertIn("Modo edição", dashboard._edit_banner.text())
        self.assertTrue(dashboard.cpu_card.body.testAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertTrue(dashboard.cpu_card.minimize_button.isHidden())
        dashboard._overview_drop("cpu", "cooling", True, 0)
        self.app.processEvents()
        self.app.processEvents()
        left, right = dashboard._masonry_split(dashboard._overview_cards())
        self.assertEqual(left[0].key, "cpu")
        self.assertEqual(window.current_config["ui"]["card_columns"]["cpu"], 0)
        window.toggle_edit_layout(False)
        self.app.processEvents()
        self.assertFalse(dashboard.edit_mode)
        self.assertTrue(dashboard._edit_banner.isHidden())
        self.assertFalse(dashboard.cpu_card.body.testAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertFalse(dashboard.cpu_card.minimize_button.isHidden())
        dashboard._overview_move("cpu", "reset")
        self.app.processEvents()

    def test_focused_tabs_use_full_width_and_ignore_overview_collapse(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        full = dashboard.width() - 40
        for section, card in (("cpu", dashboard.cpu_card),
                              ("memory", dashboard.memory_card),
                              ("cooling", dashboard.cooling_card)):
            window._select_section(section)
            self.app.processEvents()
            self.app.processEvents()
            self.assertFalse(card.isHidden())
            self.assertGreaterEqual(card.width(), full)
            self.assertTrue(card.minimize_button.isHidden())
            self.assertFalse(card.body.isHidden())
            self.assertTrue(card.summary_label.isHidden())

        # Minimizar na Visão geral e mudar para a aba: continua expandido.
        window._select_section("all")
        self.app.processEvents()
        expanded_height = dashboard.cpu_card.height()
        dashboard.cpu_card.toggle_body()
        collapsed = copy.deepcopy(window.current_config)
        collapsed["ui"].setdefault("collapsed", {})["cpu"] = True
        window._sync_config(collapsed)
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(dashboard.cpu_card.body.isHidden())
        self.assertLess(dashboard.cpu_card.height(), expanded_height)
        window._select_section("cpu")
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(dashboard.cpu_card.body.isHidden())
        self.assertTrue(dashboard.cpu_card.summary_label.isHidden())
        self.assertTrue(dashboard.cpu_card._collapsed)  # memória do estado
        window._select_section("all")
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(dashboard.cpu_card.body.isHidden())
        self.assertFalse(dashboard.cpu_card.summary_label.isHidden())
        expanded = copy.deepcopy(window.current_config)
        expanded["ui"]["collapsed"]["cpu"] = False
        window._sync_config(expanded)
        self.app.processEvents()
        self.assertFalse(dashboard.cpu_card.body.isHidden())

    def test_overview_card_ordering_persists_and_moves_columns(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        baseline_left, baseline_right = dashboard._masonry_split(dashboard._overview_cards())
        baseline = [c.key for c in baseline_left], [c.key for c in baseline_right]
        dashboard._overview_move("cpu", "left")
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(window.current_config["ui"]["card_columns"]["cpu"], 0)
        left, right = dashboard._masonry_split(dashboard._overview_cards())
        self.assertIn(dashboard.cpu_card, left)
        dashboard._overview_move("cpu", "top")
        self.app.processEvents()
        self.app.processEvents()
        left, right = dashboard._masonry_split(dashboard._overview_cards())
        self.assertEqual(left[0].key, "cpu")
        dashboard._overview_move("cpu", "right")
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(window.current_config["ui"]["card_columns"]["cpu"], 1)
        left, right = dashboard._masonry_split(dashboard._overview_cards())
        self.assertIn(dashboard.cpu_card, right)
        # O menu de contexto do card inclui as ações de ordenação.
        menu = window._build_card_menu(dashboard.cpu_card)
        labels = [action.text() for action in menu.actions()]
        self.assertIn("Ordenar cards", labels)
        arrange = next(action.menu() for action in menu.actions()
                       if action.text() == "Ordenar cards")
        self.assertEqual([a.text() for a in arrange.actions() if a.text()],
                         ["Mover para o topo", "Mover para cima", "Mover para baixo",
                          "Mover para o fundo", "Mover para a coluna esquerda",
                          "Mover para a coluna direita", "Repor ordem automática"])
        dashboard._overview_move("cpu", "reset")
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(window.current_config["ui"].get("card_order"), [])
        self.assertEqual(window.current_config["ui"].get("card_columns"), {})
        left, right = dashboard._masonry_split(dashboard._overview_cards())
        self.assertEqual(([c.key for c in left], [c.key for c in right]), baseline)

    def test_sensors_tab_keeps_full_content_height_and_scrolls(self):
        readings = {}
        for device in range(4):
            hw = f"Device {device}"
            for group_index, (stype, unit) in enumerate((("Temperature", "°C"),
                                                         ("Load", "%"),
                                                         ("Clock", "MHz"))):
                for item in range(6):
                    sid = f"d{device}_{group_index}_{item}"
                    readings[sid] = _reading(
                        sid, f"/dev/{device}", hw, "Motherboard" if group_index == 0 else "Cpu",
                        f"{hw} — {stype} {item + 1}", 30.0 + item, unit, stype)
        window, config = self._build(1000, {"readings": readings})
        dashboard = window.dashboard
        window.resize(1000, 600)
        self.app.processEvents()
        window._select_section("sensors")
        self.app.processEvents()
        self.app.processEvents()
        panel = dashboard.sensor_panel
        self.assertFalse(panel.isHidden())
        self.assertGreater(panel.minimumSizeHint().height(), 400)
        self.assertGreaterEqual(panel.height(), panel.minimumSizeHint().height())
        self.assertGreater(window.scroll.verticalScrollBar().maximum(), 0)
        # Os grupos têm altura suficiente para todas as linhas (sem corte).
        for grid in panel.findChildren(self.module.SensorGroupGrid):
            for widget in grid._widgets:
                self.assertGreaterEqual(widget.height(), widget.sizeHint().height())
                self.assertLessEqual(widget.geometry().right(), grid.width())

    def test_resizing_large_window_keeps_overview_column_order(self):
        window, config = self._build(1000)
        dashboard = window.dashboard

        def split_keys():
            left, right = dashboard._masonry_split(dashboard._overview_cards())
            return [c.key for c in left], [c.key for c in right]

        baseline = split_keys()
        for width in (1200, 1600, 900, 1100):
            window.resize(width, 800)
            self.app.processEvents()
            self.app.processEvents()
            self.assertEqual(split_keys(), baseline)
            left, right = dashboard._masonry_left_layout, dashboard._masonry_right_layout
            self.assertEqual(dashboard._masonry_left.width(),
                             dashboard._masonry_right.width())


if __name__ == "__main__":
    unittest.main()
