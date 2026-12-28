import json
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nexus_sensor_engine import (
    CapabilityStatus,
    HardwareDevice,
    LibreHardwareMonitorProcessProvider,
    SensorEngine,
    SensorReading,
    SensorSnapshot,
    SensorState,
    build_capability_statuses,
    build_diagnostic_report,
    inventory_from_lhm_payload,
    readings_from_lhm_payload,
    write_diagnostic_report,
)


class FakeProvider:
    def __init__(self, provider_id, priority, readings=(), init_error=None, read_error=None, hardware=()):
        self.provider_id = provider_id
        self.priority = priority
        self.readings = readings
        self.init_error = init_error
        self.read_error = read_error
        self.hardware = list(hardware)

    def initialize(self):
        if self.init_error:
            raise RuntimeError(self.init_error)

    def read(self):
        if self.read_error:
            raise RuntimeError(self.read_error)
        return self.readings

    def hardware_inventory(self):
        return list(self.hardware)

    def close(self):
        pass


class SensorContractTests(unittest.TestCase):
    def test_unavailable_sensor_is_explicit(self):
        reading = SensorReading("gpu.hotspot", "GPU Hotspot", None, "°C", "ADLX")
        self.assertFalse(reading.available)
        self.assertIsNone(reading.value)
        self.assertEqual(reading.status, SensorState.UNAVAILABLE)

    def test_zero_is_a_valid_available_measurement(self):
        reading = SensorReading("fan.rpm", "Fan RPM", 0, "RPM", "LHM")
        self.assertTrue(reading.available)
        self.assertEqual(reading.value, 0.0)
        self.assertEqual(reading.status, SensorState.AVAILABLE)

    def test_non_finite_values_are_rejected(self):
        with self.assertRaises(ValueError):
            SensorReading("cpu.temperature", "CPU Temperature", math.nan, "°C", "LHM")

    def test_non_available_states_keep_last_value_but_are_not_usable(self):
        reading = SensorReading(
            "cpu.temperature", "CPU Temperature", 65.0, "°C", "LHM",
            available=False, status=SensorState.STALE,
        )
        self.assertEqual(reading.value, 65.0)
        self.assertFalse(reading.available)
        self.assertEqual(reading.to_dict()["status"], "STALE")


class LibreHardwareMonitorAdapterTests(unittest.TestCase):
    def _sample_payload(self):
        return {
            "bridgeVersion": 2,
            "lhmVersion": "0.9.6.0",
            "capturedAt": 1234.5,
            "hardware": [
                {
                    "name": "ASRock X570 Steel Legend",
                    "hardwareType": "Motherboard",
                    "identifier": "/motherboard",
                    "parentIdentifier": None,
                    "sensors": [],
                },
                {
                    "name": "Nuvoton NCT6796D-R",
                    "hardwareType": "SuperIO",
                    "identifier": "/lpc/nct6796dr/0",
                    "parentIdentifier": "/motherboard",
                    "sensors": [
                        {"name": "Temperature #1", "sensorType": "Temperature",
                         "identifier": "/lpc/nct6796dr/0/temperature/1", "value": 37.0,
                         "min": 30.0, "max": 60.0},
                        {"name": "Fan #3", "sensorType": "Fan",
                         "identifier": "/lpc/nct6796dr/0/fan/2", "value": 0.0},
                    ],
                },
                {
                    "name": "AMD Radeon RX 6650 XT",
                    "hardwareType": "GpuAmd",
                    "identifier": "/gpu-amd/0",
                    "parentIdentifier": None,
                    "sensors": [
                        {"name": "GPU Memory Used", "sensorType": "SmallData",
                         "identifier": "/gpu-amd/0/smalldata/0", "value": 1760.0},
                        {"name": "Fullscreen FPS", "sensorType": "Factor",
                         "identifier": "/gpu-amd/0/factor/0", "value": 152.6},
                    ],
                },
                {
                    "name": "Unavailable DIMM sensor",
                    "hardwareType": "Memory",
                    "identifier": "/ram/0",
                    "parentIdentifier": None,
                    "sensors": [
                        {"name": "DIMM Temperature", "sensorType": "Temperature",
                         "identifier": "/ram/0/temperature/0", "value": None},
                    ],
                },
            ],
        }

    def test_inventory_preserves_hardware_without_sensors_and_parent_relationship(self):
        devices = inventory_from_lhm_payload(self._sample_payload())
        by_type = {device.hardware_type: device for device in devices}
        self.assertIn("Motherboard", by_type)
        self.assertEqual(by_type["Motherboard"].sensor_count, 0)
        self.assertEqual(by_type["SuperIO"].sensor_count, 2)
        self.assertEqual(by_type["SuperIO"].parent_device_id, by_type["Motherboard"].device_id)
        self.assertEqual(by_type["SuperIO"].related_device_id, by_type["Motherboard"].device_id)

    def test_readings_preserve_hardware_identity_parent_and_unavailable_values(self):
        readings = readings_from_lhm_payload(self._sample_payload())
        self.assertEqual(len(readings), 5)
        temp = next(item for item in readings if item.name.endswith("Temperature #1"))
        self.assertEqual(temp.unit, "°C")
        self.assertEqual(temp.value, 37.0)
        self.assertEqual(temp.timestamp, 1234.5)
        self.assertEqual(temp.metadata["hardware_type"], "SuperIO")
        self.assertEqual(temp.metadata["logical_device_id"], "lhm.device.motherboard.motherboard")
        unavailable = next(item for item in readings if item.name.endswith("DIMM Temperature"))
        self.assertFalse(unavailable.available)
        self.assertEqual(unavailable.status, SensorState.UNAVAILABLE)

    def test_sensor_zero_is_not_converted_to_missing(self):
        readings = readings_from_lhm_payload(self._sample_payload())
        fan = next(item for item in readings if item.name.endswith("Fan #3"))
        self.assertEqual(fan.value, 0.0)
        self.assertTrue(fan.available)

    def test_factor_fps_uses_named_unit_while_memory_units_are_retained(self):
        readings = readings_from_lhm_payload(self._sample_payload())
        fps = next(item for item in readings if item.name.endswith("Fullscreen FPS"))
        self.assertEqual(fps.unit, "FPS")
        memory = next(item for item in readings if item.name.endswith("GPU Memory Used"))
        self.assertEqual(memory.unit, "MB")

    def test_capabilities_associate_superio_sensors_with_motherboard(self):
        payload = self._sample_payload()
        devices = inventory_from_lhm_payload(payload)
        readings = {item.sensor_id: item for item in readings_from_lhm_payload(payload)}
        capabilities = build_capability_statuses({d.device_id: d for d in devices}, readings)
        self.assertEqual(capabilities["motherboard"].status, SensorState.AVAILABLE)
        self.assertEqual(capabilities["motherboard"].sensor_count, 2)
        self.assertEqual(capabilities["gpu"].status, SensorState.AVAILABLE)
        self.assertEqual(capabilities["cpu"].status, SensorState.NOT_DETECTED)

    def test_obviously_invalid_load_is_marked_suspect(self):
        payload = {
            "hardware": [{"name": "CPU", "hardwareType": "Cpu", "identifier": "/cpu/0",
                          "sensors": [{"name": "CPU Load", "sensorType": "Load",
                                       "identifier": "/cpu/0/load/0", "value": 145.0}]}]
        }
        reading = readings_from_lhm_payload(payload)[0]
        self.assertEqual(reading.status, SensorState.SUSPECT)
        self.assertFalse(reading.available)
        self.assertIn("validation_warning", reading.metadata)

    def test_capability_is_suspect_when_only_suspect_readings_exist(self):
        payload = {
            "hardware": [{"name": "CPU", "hardwareType": "Cpu", "identifier": "/cpu/0",
                          "sensors": [{"name": "CPU Load", "sensorType": "Load",
                                       "identifier": "/cpu/0/load/0", "value": 145.0}]}]
        }
        devices = inventory_from_lhm_payload(payload)
        readings = {item.sensor_id: item for item in readings_from_lhm_payload(payload)}
        capabilities = build_capability_statuses({d.device_id: d for d in devices}, readings)
        self.assertEqual(capabilities["cpu"].status, SensorState.SUSPECT)
        self.assertEqual(capabilities["cpu"].suspect_sensor_count, 1)

    def test_snapshot_serializes_inventory_and_capabilities(self):
        payload = self._sample_payload()
        snapshot = SensorSnapshot(
            readings={item.sensor_id: item for item in readings_from_lhm_payload(payload)},
            hardware={d.device_id: d for d in inventory_from_lhm_payload(payload)},
        )
        snapshot.capabilities = build_capability_statuses(snapshot.hardware, snapshot.readings)
        encoded = json.dumps(snapshot.to_dict())
        decoded = json.loads(encoded)
        self.assertEqual(decoded["schema_version"], 2)
        self.assertEqual(len(decoded["hardware"]), 4)
        self.assertIn("motherboard", decoded["capabilities"])

    def test_privacy_conscious_diagnostic_report_omits_hardware_identifiers(self):
        payload = self._sample_payload()
        snapshot = SensorSnapshot(
            readings={item.sensor_id: item for item in readings_from_lhm_payload(payload)},
            hardware={d.device_id: d for d in inventory_from_lhm_payload(payload)},
        )
        snapshot.capabilities = build_capability_statuses(snapshot.hardware, snapshot.readings)
        report = build_diagnostic_report(snapshot, app_version="10.0 Alpha 3")
        report_text = json.dumps(report)
        self.assertNotIn("/lpc/nct6796dr/0", report_text)
        self.assertNotIn("/gpu-amd/0", report_text)
        self.assertNotIn("lhm.device.gpuamd", report_text)
        self.assertNotIn("device_ids", report_text)
        with tempfile.TemporaryDirectory() as temp_dir:
            output = write_diagnostic_report(snapshot, Path(temp_dir) / "diagnostics.json")
            self.assertTrue(output.is_file())
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["sensor_count"], 5)


class ProcessProviderTests(unittest.TestCase):
    def test_process_provider_reads_json_lines_captures_stderr_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            helper = Path(temp_dir) / "fake_lhm_bridge.py"
            helper.write_text(
                "import json, sys\n"
                "payload = {'bridgeVersion': 2, 'capturedAt': 1234.5, 'lhmVersion': '0.9.6', 'hardware': ["
                "{'name': 'Test GPU', 'hardwareType': 'GpuNvidia', 'identifier': '/gpu/0', 'parentIdentifier': None, "
                "'sensors': [{'name': 'GPU Core', 'sensorType': 'Temperature', "
                "'identifier': '/gpu/0/temperature/0', 'value': 61.5}]}]}\n"
                "print('mock bridge diagnostic', file=sys.stderr, flush=True)\n"
                "print(json.dumps(payload), flush=True)\n"
                "for line in sys.stdin:\n"
                "    if line.strip() == 'shutdown': break\n",
                encoding="utf-8",
            )
            provider = LibreHardwareMonitorProcessProvider(
                app_dir=temp_dir,
                command=[sys.executable, str(helper)],
            )
            provider.initialize()
            self.assertTrue(provider.wait_until_ready(timeout=3.0))
            readings = list(provider.read())
            self.assertEqual(len(readings), 1)
            self.assertEqual(readings[0].value, 61.5)
            self.assertEqual(readings[0].source, "LibreHardwareMonitor")
            self.assertTrue(provider.health()["available"])
            self.assertEqual(provider.health()["bridge_version"], 2)
            self.assertEqual(len(provider.hardware_inventory()), 1)
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and not provider.diagnostics():
                time.sleep(0.01)
            self.assertIn("mock bridge diagnostic", " ".join(provider.diagnostics()))
            provider.close()
            self.assertFalse(provider.health()["running"])

    def test_old_bridge_protocol_remains_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            helper = Path(temp_dir) / "fake_lhm_bridge_v1.py"
            helper.write_text(
                "import json, sys\n"
                "payload = {'bridge_version': 1, 'captured_at': 1234.5, 'hardware': ["
                "{'name': 'Legacy CPU', 'hardware_type': 'Cpu', 'identifier': '/cpu/0', 'sensors': []}]}\n"
                "print(json.dumps(payload), flush=True)\n"
                "for line in sys.stdin:\n"
                "    if line.strip() == 'shutdown': break\n",
                encoding="utf-8",
            )
            provider = LibreHardwareMonitorProcessProvider(app_dir=temp_dir, command=[sys.executable, str(helper)])
            provider.initialize()
            self.assertTrue(provider.wait_until_ready(timeout=3.0))
            self.assertEqual(provider.health()["bridge_version"], 1)
            self.assertEqual(provider.hardware_inventory()[0].name, "Legacy CPU")
            provider.close()

    def test_process_exit_marks_cached_readings_stale_immediately(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            helper = Path(temp_dir) / "fake_lhm_bridge.py"
            helper.write_text(
                "import json, sys, time\n"
                "payload = {'bridgeVersion': 2, 'hardware': [{'name': 'CPU', 'hardwareType': 'Cpu', "
                "'identifier': '/cpu/0', 'sensors': [{'name': 'Temp', 'sensorType': 'Temperature', "
                "'identifier': '/cpu/0/temp/0', 'value': 50.0}]}]}\n"
                "print(json.dumps(payload), flush=True)\n"
                "for line in sys.stdin:\n"
                "    if line.strip() == 'shutdown': break\n",
                encoding="utf-8",
            )
            provider = LibreHardwareMonitorProcessProvider(app_dir=temp_dir, command=[sys.executable, str(helper)])
            provider.initialize()
            self.assertTrue(provider.wait_until_ready(timeout=3.0))
            process = provider._process
            process.terminate()
            process.wait(timeout=2.0)
            readings = list(provider.read())
            self.assertEqual(readings[0].status, SensorState.STALE)
            self.assertFalse(readings[0].available)
            provider.close()

    def test_stale_snapshot_is_explicit_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            helper = Path(temp_dir) / "fake_lhm_bridge.py"
            helper.write_text(
                "import json, sys\n"
                "payload = {'bridgeVersion': 2, 'hardware': [{'name': 'CPU', 'hardwareType': 'Cpu', "
                "'identifier': '/cpu/0', 'sensors': [{'name': 'Temp', 'sensorType': 'Temperature', "
                "'identifier': '/cpu/0/temp/0', 'value': 50.0}]}]}\n"
                "print(json.dumps(payload), flush=True)\n"
                "for line in sys.stdin:\n"
                "    if line.strip() == 'shutdown': break\n",
                encoding="utf-8",
            )
            provider = LibreHardwareMonitorProcessProvider(
                app_dir=temp_dir, command=[sys.executable, str(helper)], max_snapshot_age=1.0
            )
            provider.initialize()
            self.assertTrue(provider.wait_until_ready(timeout=3.0))
            time.sleep(1.1)
            readings = list(provider.read())
            self.assertEqual(readings[0].status, SensorState.STALE)
            self.assertEqual(readings[0].value, 50.0)
            self.assertFalse(readings[0].available)
            provider.close()


class ProviderIsolationTests(unittest.TestCase):
    def test_failed_provider_initialization_does_not_block_fallback(self):
        engine = SensorEngine()
        engine.register_provider(FakeProvider("broken", 1, init_error="init failed"))
        engine.register_provider(FakeProvider("fallback", 20, [
            SensorReading("cpu.temperature", "CPU Temperature", 61.0, "°C", "fallback")
        ]))
        engine.initialize()
        snapshot = engine.poll()
        self.assertEqual(snapshot.get("cpu.temperature").value, 61.0)
        self.assertFalse(snapshot.providers["broken"].available)
        engine.close()

    def test_failed_provider_read_does_not_block_fallback(self):
        engine = SensorEngine()
        engine.register_provider(FakeProvider("unstable", 1, read_error="poll failed"))
        engine.register_provider(FakeProvider("secondary", 10, [
            SensorReading("gpu.temperature", "GPU Temperature", 58.0, "°C", "secondary")
        ]))
        engine.initialize()
        snapshot = engine.poll()
        self.assertEqual(snapshot.get("gpu.temperature").value, 58.0)
        self.assertIn("poll failed", snapshot.providers["unstable"].last_error)
        engine.close()

    def test_sensor_priority_prefers_available_primary(self):
        engine = SensorEngine()
        engine.register_provider(FakeProvider("primary", 1, [
            SensorReading("gpu.temperature", "GPU Temperature", 59.0, "°C", "primary")
        ]))
        engine.register_provider(FakeProvider("secondary", 10, [
            SensorReading("gpu.temperature", "GPU Temperature", 60.0, "°C", "secondary")
        ]))
        engine.initialize()
        snapshot = engine.poll()
        self.assertEqual(snapshot.get("gpu.temperature").source, "primary")
        engine.close()

    def test_engine_retains_zero_sensor_hardware_in_inventory(self):
        board = HardwareDevice(
            device_id="board", name="Example Board", hardware_type="Motherboard",
            identifier="/motherboard", source="test", sensor_count=0,
        )
        engine = SensorEngine()
        engine.register_provider(FakeProvider("inventory", 1, hardware=[board]))
        engine.initialize()
        snapshot = engine.poll()
        self.assertIn("board", snapshot.hardware)
        self.assertEqual(snapshot.capabilities["motherboard"].status, SensorState.UNAVAILABLE)
        engine.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
