"""R21: layout da Visão geral em Estilo Grelha / Grid Style (duas colunas iguais)."""
import copy
import os
import pathlib
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover
    QtWidgets = None

import test_ui_smoke as smoke  # noqa: E402


@unittest.skipIf(QtWidgets is None, "PySide6 não está instalado")
class GridStyleLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module, cls.tmp = smoke._load_ui_module()

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_grid_style_label_in_five_languages_and_internal_value(self):
        expected = {
            "en": "Grid Style",
            "pt": "Estilo Grelha",
            "fr": "Style Grille",
            "de": "Rasterstil",
            "es": "Estilo Cuadrícula",
        }
        for lang, text in expected.items():
            config = {"_ui_language": lang}
            self.assertEqual(self.module.tr(config, "adaptive_layout"), text)
            self.assertIn(text, self.module.tr(config, "layout_2x2_button"))
            self.assertNotIn("2 × 2", self.module.tr(config, "layout_2x2_button"))
        self.assertEqual(self.module.DEFAULT_CONFIG["ui"]["layout"], "2x2")


@unittest.skipIf(QtWidgets is None, "PySide6 não está instalado")
class GridStyleLayoutTests(unittest.TestCase):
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

    def _build(self, width=1200):
        window = self.module.NexusPreview()
        self.addCleanup(lambda: (window.hide(), window.deleteLater()))
        config = copy.deepcopy(self.module.DEFAULT_CONFIG)
        config["_ui_language"] = "pt"
        config["ui"]["tour_completed"] = True
        config["ui"]["setup_completed"] = True
        window._sync_config(config)
        window.on_backend_data(smoke._payload(config))
        window.show()
        window.resize(width, 760)
        self.app.processEvents()
        self.app.processEvents()
        return window, config

    @staticmethod
    def _column_cards(dashboard):
        result = []
        for layout in (dashboard._masonry_left_layout, dashboard._masonry_right_layout):
            cards = []
            for index in range(layout.count()):
                widget = layout.itemAt(index).widget()
                if widget is not None:
                    cards.append(widget)
            result.append(cards)
        return result

    def test_overview_uses_equal_independent_columns(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._masonry_host)
        left, right = self._column_cards(dashboard)
        self.assertTrue(left)
        self.assertTrue(right)
        self.assertEqual(dashboard._masonry_left_layout.spacing(), 8)
        self.assertEqual(dashboard._masonry_right_layout.spacing(), 8)
        visible_keys = {card.key for card in dashboard._overview_cards()}
        placed = [card.key for card in left + right]
        self.assertEqual(len(placed), len(set(placed)))
        self.assertEqual(set(placed), visible_keys)
        self.assertGreater(dashboard._masonry_left.width(), 0)
        self.assertEqual(dashboard._masonry_left.width(),
                         dashboard._masonry_right.width())
        for cards in (left, right):
            ordered = sorted(cards, key=lambda c: c.geometry().y())
            for previous, current in zip(ordered, ordered[1:]):
                gap = current.geometry().y() - (
                    previous.geometry().y() + previous.height())
                self.assertGreaterEqual(gap, 0)
                self.assertLessEqual(gap, 10)
        # Aba focada mostra a secção em largura total; voltar repõe o Estilo Grelha.
        window._select_section("cpu")
        self.app.processEvents()
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._grid_host)
        self.assertTrue(dashboard.sensor_panel.isHidden() is False)
        window._select_section("all")
        self.app.processEvents()
        self.app.processEvents()
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._masonry_host)
        left2, right2 = self._column_cards(dashboard)
        self.assertEqual(set(c.key for c in left2 + right2), visible_keys)
        self.assertTrue(all(not card.isHidden() for card in left2 + right2))
        self.assertEqual(dashboard._masonry_left.width(),
                         dashboard._masonry_right.width())

    def test_adding_custom_card_keeps_columns_equal_and_balanced(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        payload = smoke._payload(config)
        payload["sensor_snapshot"] = smoke.MainWindowSmokeTests._snapshot()
        window.on_backend_data(payload)
        self.app.processEvents()
        card = dashboard.add_custom_card("Disco Teste")
        self.app.processEvents()
        self.app.processEvents()
        left, right = self._column_cards(dashboard)
        self.assertIn(card, left + right)
        self.assertEqual(dashboard._masonry_left.width(),
                         dashboard._masonry_right.width())
        loads = [sum(dashboard._estimated_card_height(c) for c in column)
                 for column in (left, right)]
        max_weight = max(dashboard._estimated_card_height(c) for c in left + right)
        self.assertLessEqual(abs(loads[0] - loads[1]), max_weight)
        ordered = dashboard._overview_cards()
        split_left, split_right = dashboard._masonry_split(ordered)
        self.assertEqual([c.key for c in split_left], [c.key for c in left])
        self.assertEqual([c.key for c in split_right], [c.key for c in right])

    def test_collapse_inside_grid_style_is_local(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        card = dashboard.cpu_card
        calls = []
        original = dashboard._place_cards
        dashboard._place_cards = lambda *a, **k: (calls.append(True), original(*a, **k))[1]
        self.addCleanup(setattr, dashboard, "_place_cards", original)
        card.toggle_body()
        collapsed = copy.deepcopy(window.current_config)
        collapsed["ui"].setdefault("collapsed", {})["cpu"] = True
        window._sync_config(collapsed)
        self.app.processEvents()
        self.assertEqual(calls, [])
        self.assertTrue(card._collapsed)
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._masonry_host)
        self.assertEqual(dashboard._masonry_left.width(),
                         dashboard._masonry_right.width())
        expanded = copy.deepcopy(collapsed)
        expanded["ui"]["collapsed"]["cpu"] = False
        window._sync_config(expanded)
        self.app.processEvents()
        self.assertEqual(calls, [])
        self.assertFalse(card._collapsed)

    def test_narrow_window_and_single_layout_use_one_stack(self):
        window, config = self._build(1200)
        dashboard = window.dashboard
        window.resize(700, 760)
        self.app.processEvents()
        self.app.processEvents()
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._grid_host)
        visible = dashboard._overview_cards()
        self.assertTrue(all(not card.isHidden() for card in visible))
        for card in visible:
            index = dashboard.grid.indexOf(card)
            self.assertGreaterEqual(index, 0)
            _row, col, _rowspan, _colspan = dashboard.grid.getItemPosition(index)
            self.assertEqual(col, 0)
        single = copy.deepcopy(window.current_config)
        single["_ui_language"] = "pt"
        single["ui"]["layout"] = "single"
        window.resize(1200, 760)
        window._sync_config(single)
        self.app.processEvents()
        self.app.processEvents()
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._grid_host)
        self.assertEqual(dashboard._masonry_left_layout.count(), 0)
        self.assertEqual(dashboard._masonry_right_layout.count(), 0)
        grid_style = copy.deepcopy(single)
        grid_style["ui"]["layout"] = "2x2"
        window._sync_config(grid_style)
        self.app.processEvents()
        self.app.processEvents()
        self.assertIs(dashboard._page_stack.currentWidget(), dashboard._masonry_host)
        self.assertEqual(dashboard._masonry_left.width(),
                         dashboard._masonry_right.width())


if __name__ == "__main__":
    unittest.main()
