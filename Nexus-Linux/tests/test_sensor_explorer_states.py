"""O SensorExplorer mostra o estado ao lado do valor.

Cobre o pedido "UI para os estados": leituras que não estão AVAILABLE têm de
ficar visíveis com um selo curto (SUSP/STALE/N/D/...), sem esconder o valor.
"""
import importlib.machinery
import importlib.util
import os
import pathlib
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - só acontece sem PySide6 instalado
    QtWidgets = None

if QtWidgets is not None:  # pragma: no branch
    APP_PATH = pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"
    _spec = importlib.util.spec_from_file_location(
            "nexus_pulse_ui", APP_PATH,
            loader=importlib.machinery.SourceFileLoader("nexus_pulse_ui", str(APP_PATH)))
    nexus_ui = importlib.util.module_from_spec(_spec)
    sys.modules["nexus_pulse_ui"] = nexus_ui
    _spec.loader.exec_module(nexus_ui)


def _reading(sensor_id, value, status, available=True, warning=None, sensor_type="temperature"):
    metadata = {
        "hardware_type": "Cpu",
        "hardware_name": "CPU Teste",
        "sensor_type": sensor_type,
    }
    if warning:
        metadata["validation_warning"] = warning
    return {
        "sensor_id": sensor_id,
        "name": sensor_id,
        "value": value,
        "unit": "°C",
        "source": "teste",
        "available": available,
        "status": status,
        "metadata": metadata,
    }


@unittest.skipIf(QtWidgets is None, "PySide6 não está instalado")
class SensorExplorerStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _explorer(self):
        explorer = nexus_ui.SensorExplorer()
        explorer.set_config(nexus_ui.DEFAULT_CONFIG)
        explorer.update_snapshot({"readings": {
            "ok": _reading("ok", 55.0, "AVAILABLE"),
            "suspect": _reading("suspect", 250.0, "SUSPECT", False, "fora dos limites"),
            "stale": _reading("stale", 40.0, "STALE", False),
            "absent": _reading("absent", None, "NOT_DETECTED", False),
        }})
        return explorer

    def test_available_reading_has_no_badge(self):
        explorer = self._explorer()
        badge = explorer._state_labels["ok"]
        self.assertEqual(badge.text(), "")
        self.assertTrue(badge.isHidden())

    def test_state_badges_are_visible_next_to_the_value(self):
        explorer = self._explorer()
        expected = {"suspect": "SUSP", "stale": "STALE", "absent": "N/D"}
        for sensor_id, text in expected.items():
            badge = explorer._state_labels[sensor_id]
            self.assertEqual(badge.text(), text, sensor_id)
            self.assertFalse(badge.isHidden(), sensor_id)
            self.assertTrue(badge.property("stateKind"), sensor_id)

    def test_suspect_reason_reaches_the_tooltip(self):
        explorer = self._explorer()
        badge = explorer._state_labels["suspect"]
        self.assertIn("suspect", badge.toolTip())
        self.assertIn("fora dos limites", badge.toolTip())


if __name__ == "__main__":
    unittest.main()
