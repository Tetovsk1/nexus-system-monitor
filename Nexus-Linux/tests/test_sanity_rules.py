"""Tests for the physical-plausibility (SUSPECT) rules.

The values used here come from real snapshots of the validation machine: an
unprivileged run reported CPU 0 °C and no board sensors, and an elevated run
reported Fan #6 at 11 739 rpm and an unlabelled board channel at 5 °C.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    SensorState,
    build_capability_statuses,
    readings_from_lhm_payload,
)


def _snapshot(hardware):
    return {
        "bridgeVersion": 2,
        "capturedAt": time.time(),
        "lhmVersion": "0.9.6.0",
        "hardware": hardware,
    }


def _device(name, hardware_type, identifier, sensors, parent=None):
    return {
        "name": name,
        "hardwareType": hardware_type,
        "identifier": identifier,
        "parentIdentifier": parent,
        "sensors": [
            {
                "name": sensor_name,
                "sensorType": sensor_type,
                "identifier": f"{identifier}/{sensor_type.lower()}/{index}",
                "value": value,
                "min": None,
                "max": None,
            }
            for index, (sensor_name, sensor_type, value) in enumerate(sensors)
        ],
    }


def _state_by_name(payload):
    readings = readings_from_lhm_payload(payload)
    return {item.metadata["sensor_identifier"]: item for item in readings}


def _first(items, needle):
    return next(item for item in items.values() if needle in item.name)


class SanityRuleTests(unittest.TestCase):
    def test_cpu_zero_temperature_is_suspect(self):
        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 0.0)]),
        ])
        reading = _first(_state_by_name(payload), "Tctl")
        self.assertEqual(reading.status, SensorState.SUSPECT)
        self.assertFalse(reading.available)
        self.assertIn("implaus", reading.metadata["validation_warning"])

    def test_plausible_cpu_temperature_stays_available(self):
        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 54.5)]),
        ])
        reading = _first(_state_by_name(payload), "Tctl")
        self.assertEqual(reading.status, SensorState.AVAILABLE)
        self.assertTrue(reading.available)

    def test_temperature_above_the_limit_is_suspect(self):
        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 140.0)]),
        ])
        self.assertEqual(_first(_state_by_name(payload), "Tctl").status, SensorState.SUSPECT)

    def test_dimm_threshold_channels_are_not_flagged_for_being_zero(self):
        payload = _snapshot([
            _device("Corsair DIMM", "Memory", "/memory/dimm/0", [
                ("Thermal Sensor High Limit", "Temperature", 0.0),
                ("Thermal Sensor Critical Limit", "Temperature", 0.0),
                ("Thermal Sensor Resolution", "Temperature", 0.25),
                ("DIMM #1", "Temperature", 42.0),
            ]),
        ])
        readings = list(_state_by_name(payload).values())
        self.assertTrue(all(item.status == SensorState.AVAILABLE for item in readings))

    def test_impossible_fan_speed_is_suspect(self):
        payload = _snapshot([
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0", [
                ("Fan #6", "Fan", 11739.13),
                ("Fan #3", "Fan", 2080.12),
            ], parent="/motherboard"),
        ])
        by_name = {item.name: item for item in _state_by_name(payload).values()}
        self.assertEqual(by_name["Nuvoton NCT6796D-R — Fan #6"].status, SensorState.SUSPECT)
        self.assertEqual(by_name["Nuvoton NCT6796D-R — Fan #3"].status, SensorState.AVAILABLE)

    def test_empty_superio_header_keeps_zero_but_is_annotated(self):
        payload = _snapshot([
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0",
                    [("Fan #1", "Fan", 0.0)], parent="/motherboard"),
            _device("AMD Radeon RX 6650 XT", "GpuAmd", "/gpu-amd/0",
                    [("GPU Fan", "Fan", 0.0)]),
        ])
        readings = _state_by_name(payload)
        board = _first(readings, "Fan #1")
        gpu = _first(readings, "GPU Fan")
        # A stopped fan is a real measurement: it stays available, only annotated.
        self.assertEqual(board.status, SensorState.AVAILABLE)
        self.assertTrue(board.metadata.get("empty_or_stopped_header"))
        self.assertEqual(gpu.status, SensorState.AVAILABLE)
        self.assertNotIn("empty_or_stopped_header", gpu.metadata)

    def test_unlabelled_board_temperature_below_room_temperature_is_suspect(self):
        payload = _snapshot([
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0", [
                ("Temperature #3", "Temperature", 5.0),
                ("Temperature #1", "Temperature", 35.0),
            ], parent="/motherboard"),
        ])
        by_name = {item.name: item for item in _state_by_name(payload).values()}
        self.assertEqual(
            by_name["Nuvoton NCT6796D-R — Temperature #3"].status, SensorState.SUSPECT)
        self.assertEqual(
            by_name["Nuvoton NCT6796D-R — Temperature #1"].status, SensorState.AVAILABLE)

    def test_zero_load_and_zero_rpm_are_still_valid_measurements(self):
        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("CPU Total", "Load", 0.0)]),
        ])
        reading = _first(_state_by_name(payload), "CPU Total")
        self.assertEqual(reading.status, SensorState.AVAILABLE)
        self.assertEqual(reading.value, 0.0)

    def test_capability_counts_suspect_sensors(self):
        payload = _snapshot([
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0", [
                ("Fan #6", "Fan", 11739.13),
                ("Fan #3", "Fan", 2080.12),
            ], parent="/motherboard"),
        ])
        from nexus_sensor_engine import inventory_from_lhm_payload

        devices = {item.device_id: item for item in inventory_from_lhm_payload(payload)}
        readings = {item.sensor_id: item for item in readings_from_lhm_payload(payload)}
        statuses = build_capability_statuses(devices, readings)
        motherboard = statuses["motherboard"]
        self.assertEqual(motherboard.suspect_sensor_count, 1)
        self.assertEqual(motherboard.available_sensor_count, 1)
        self.assertEqual(motherboard.status, SensorState.AVAILABLE)

    def test_sanity_codes_are_attached_to_the_reading(self):
        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 0.0)]),
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0", [
                ("Fan #6", "Fan", 11739.13),
                ("Temperature #3", "Temperature", 5.0),
            ], parent="/motherboard"),
        ])
        codes = {
            item.name.split(" — ")[-1]: item.metadata.get("validation_code")
            for item in readings_from_lhm_payload(payload)
        }
        self.assertEqual(codes["Core (Tctl/Tdie)"], "temperature_zero")
        self.assertEqual(codes["Fan #6"], "fan_rpm_too_high")
        self.assertEqual(codes["Temperature #3"], "board_temperature_unconnected")

    def test_diagnostic_report_aggregates_reason_codes_without_values(self):
        import json

        from nexus_sensor_engine import (
            SensorSnapshot,
            build_diagnostic_report,
            inventory_from_lhm_payload,
        )

        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 0.0)]),
            _device("Nuvoton NCT6796D-R", "SuperIO", "/lpc/nct6796d/0", [
                ("Fan #6", "Fan", 11739.13),
                ("Fan #1", "Fan", 0.0),
            ], parent="/motherboard"),
        ])
        snapshot = SensorSnapshot()
        for device in inventory_from_lhm_payload(payload):
            snapshot.add_device(device)
        for reading in readings_from_lhm_payload(payload):
            snapshot.add(reading)

        report = build_diagnostic_report(snapshot, app_version="10.0-alpha3")
        self.assertEqual(report["suspect_reasons"], {"temperature_zero": 1, "fan_rpm_too_high": 1})
        self.assertEqual(report["annotations"], {"empty_or_stopped_header": 1})
        self.assertEqual(report["sensor_status_counts"]["SUSPECT"], 2)

        # Hardware models are replaced by their type unless explicitly requested.
        names = {item["name"] for item in report["hardware"]}
        self.assertEqual(names, {"Cpu", "SuperIO"})

        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("11739", serialized)
        self.assertNotIn("NCT6796D", serialized)
        self.assertNotIn("5800X", serialized)

    def test_diagnostic_report_can_include_hardware_names_on_request(self):
        from nexus_sensor_engine import (
            SensorSnapshot,
            build_diagnostic_report,
            inventory_from_lhm_payload,
        )

        payload = _snapshot([
            _device("AMD Ryzen 7 5800X", "Cpu", "/amdcpu/0",
                    [("Core (Tctl/Tdie)", "Temperature", 54.5)]),
        ])
        snapshot = SensorSnapshot()
        for device in inventory_from_lhm_payload(payload):
            snapshot.add_device(device)

        report = build_diagnostic_report(snapshot, include_hardware_names=True)
        self.assertEqual(report["hardware"][0]["name"], "AMD Ryzen 7 5800X")


if __name__ == "__main__":
    unittest.main()
