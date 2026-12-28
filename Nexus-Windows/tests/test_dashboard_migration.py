"""Tests for the first slice of the dashboard migration (CPU only).

The rule under test is deliberately narrow: the new engine may only replace a
dashboard field when the reading is AVAILABLE. A suspect or stale value must
never overwrite a working HWiNFO reading.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    SensorSnapshot,
    SensorState,
    lhm_core_frequencies,
    _group_logical_clocks,
    _clocks_from_ratios,
    lhm_core_usage,
    lhm_dashboard_values,
    lhm_gpu_values,
    lhm_gpu_values_by_device,
    lhm_ram_values,
    readings_from_lhm_payload,
)


def _cpu_payload(sensors, captured_at=None):
    return {
        "bridgeVersion": 2,
        "capturedAt": captured_at if captured_at is not None else time.time(),
        "lhmVersion": "0.9.6.0",
        "hardware": [{
            "name": "AMD Ryzen 7 5800X",
            "hardwareType": "Cpu",
            "identifier": "/amdcpu/0",
            "parentIdentifier": None,
            "sensors": [
                {
                    "name": name,
                    "sensorType": kind,
                    "identifier": f"/amdcpu/0/{kind.lower()}/{index}",
                    "value": value,
                    "min": None,
                    "max": None,
                }
                for index, (name, kind, value) in enumerate(sensors)
            ],
        }],
    }


def _snapshot(payload):
    snapshot = SensorSnapshot()
    for reading in readings_from_lhm_payload(payload):
        snapshot.add(reading)
    return snapshot


class DashboardMigrationTests(unittest.TestCase):
    def test_tctl_wins_over_other_temperature_sensors(self):
        snapshot = _snapshot(_cpu_payload([
            ("Core (Tctl/Tdie)", "Temperature", 54.5),
            ("CCD1 (Tdie)", "Temperature", 53.0),
            ("Core #2", "Temperature", 60.0),
        ]))
        values = lhm_dashboard_values(snapshot)
        self.assertEqual(values["cpu_temp"], 54.5)

    def test_package_power_is_used(self):
        snapshot = _snapshot(_cpu_payload([
            ("Package", "Power", 65.2),
            ("Cores", "Power", 50.0),
        ]))
        self.assertEqual(lhm_dashboard_values(snapshot)["cpu_power"], 65.2)

    def test_suspect_temperature_never_overrides_the_dashboard(self):
        snapshot = _snapshot(_cpu_payload([("Core (Tctl/Tdie)", "Temperature", 0.0)]))
        self.assertNotIn("cpu_temp", lhm_dashboard_values(snapshot))

    def test_stale_readings_never_override_the_dashboard(self):
        old = time.time() - 60.0
        snapshot = _snapshot(_cpu_payload(
            [("Core (Tctl/Tdie)", "Temperature", 54.5)], captured_at=old))
        for reading in snapshot.readings.values():
            object.__setattr__(reading, "status", SensorState.STALE)
            object.__setattr__(reading, "available", False)
        self.assertEqual(lhm_dashboard_values(snapshot), {})

    def test_gpu_and_board_sensors_are_ignored_by_this_slice(self):
        payload = _cpu_payload([("Core (Tctl/Tdie)", "Temperature", 54.5)])
        payload["hardware"].append({
            "name": "AMD Radeon RX 6650 XT",
            "hardwareType": "GpuAmd",
            "identifier": "/gpu-amd/0",
            "parentIdentifier": None,
            "sensors": [{
                "name": "GPU Core",
                "sensorType": "Temperature",
                "identifier": "/gpu-amd/0/temperature/0",
                "value": 50.0,
                "min": None,
                "max": None,
            }],
        })
        snapshot = _snapshot(payload)
        self.assertEqual(lhm_dashboard_values(snapshot)["cpu_temp"], 54.5)
        self.assertNotIn("gpu_temp", lhm_dashboard_values(snapshot))

    def test_zero_cpu_power_is_not_reported_as_available(self):
        snapshot = _snapshot(_cpu_payload([("Package", "Power", 0.0)]))
        self.assertNotIn("cpu_power", lhm_dashboard_values(snapshot))
        reading = next(iter(snapshot.readings.values()))
        self.assertEqual(reading.status, SensorState.UNAVAILABLE)
        self.assertIn("validation_warning", reading.metadata)


class CoreFrequencyTests(unittest.TestCase):
    """Cores: LHM gives 8 clocks + 8 'effective' clocks and 16 thread loads."""

    def _payload(self):
        sensors = []
        for core in range(1, 9):
            sensors.append((f"Core #{core}", "Clock", 4000.0 + core))
            sensors.append((f"Core #{core} (Effective)", "Clock", 900.0 + core))
            sensors.append((f"CPU Core #{core}", "Load", 5.0))
        sensors.append(("Cores (Average)", "Clock", 4200.0))
        return _snapshot(_cpu_payload(sensors))

    def test_uses_physical_clocks_only_and_keeps_keys(self):
        snapshot = self._payload()
        values = lhm_core_frequencies(snapshot, existing_keys={f"C{i}" for i in range(8)})
        freqs = values["core_freqs"]
        self.assertEqual(sorted(freqs), [f"C{i}" for i in range(8)])
        self.assertEqual(freqs["C0"], 4001.0)
        self.assertEqual(freqs["C7"], 4008.0)
        self.assertNotIn(901.0, freqs.values())  # 'Effective' ignored

    def test_count_mismatch_does_not_override(self):
        snapshot = self._payload()
        self.assertEqual(lhm_core_frequencies(snapshot, existing_keys={f"C{i}" for i in range(16)}), {})

    def test_all_zero_clocks_do_not_override(self):
        snapshot = _snapshot(_cpu_payload([(f"Core #{core}", "Clock", 0.0) for core in range(1, 9)]))
        self.assertEqual(lhm_core_frequencies(snapshot, existing_keys={f"C{i}" for i in range(8)}), {})

    def test_without_existing_keys_names_them_from_zero(self):
        snapshot = self._payload()
        freqs = lhm_core_frequencies(snapshot)["core_freqs"]
        self.assertEqual(sorted(freqs), [f"C{i}" for i in range(8)])


class CoreUsageTests(unittest.TestCase):
    """Pairing verified on real data: thread 1 loaded -> core 0 at ~50 %."""

    def _payload(self, thread_loads):
        sensors = [(f"CPU Core #{i}", "Load", value)
                   for i, value in enumerate(thread_loads, start=1)]
        return _snapshot(_cpu_payload(sensors))

    def test_two_threads_are_averaged_into_one_core(self):
        snapshot = self._payload([100.0, 10.0, 20.0, 20.0])
        usage = lhm_core_usage(snapshot, existing_keys={"C0", "C1"})["core_usage"]
        self.assertAlmostEqual(usage["C0"], 55.0)
        self.assertAlmostEqual(usage["C1"], 20.0)

    def test_one_load_per_core_is_used_directly(self):
        snapshot = self._payload([10.0, 20.0])
        usage = lhm_core_usage(snapshot, existing_keys={"C0", "C1"})["core_usage"]
        self.assertEqual(usage, {"C0": 10.0, "C1": 20.0})

    def test_unexpected_thread_count_does_not_override(self):
        snapshot = self._payload([10.0] * 6)
        self.assertEqual(lhm_core_usage(snapshot, existing_keys={"C0", "C1"}), {})

    def test_average_sensors_are_ignored(self):
        snapshot = _snapshot(_cpu_payload([("Cores (Average)", "Load", 42.0)]))
        self.assertEqual(lhm_core_usage(snapshot, existing_keys={"C0"}), {})


    def test_intel_prefixed_clock_names_are_accepted(self):
        """O Intel chama "CPU Core #1" ao relogio; o Ryzen chama "Core #1"."""
        sensors = [(f"CPU Core #{index}", "Clock", 3900.0 + index) for index in range(1, 5)]
        snapshot = _snapshot(_cpu_payload(sensors))
        freqs = lhm_core_frequencies(snapshot)
        self.assertEqual(
            freqs["core_freqs"],
            {"C0": 3901.0, "C1": 3902.0, "C2": 3903.0, "C3": 3904.0},
        )


class DriverlessClockTests(unittest.TestCase):
    """Fallback sem driver: agrupar processadores lógicos por núcleo."""

    def test_threads_are_averaged_per_core(self):
        self.assertEqual(
            _group_logical_clocks([1000, 3000, 2000, 2000], 2),
            {"C0": 2000.0, "C1": 2000.0},
        )

    def test_one_clock_per_core(self):
        self.assertEqual(
            _group_logical_clocks([800, 1200], 2),
            {"C0": 800.0, "C1": 1200.0},
        )

    def test_ratios_are_scaled_by_base_clock(self):
        self.assertEqual(
            _clocks_from_ratios([166.7, 50.0, None, 100.0], 2400),
            [4001, 1200, 2400],
        )

    def test_ratios_need_a_base_clock(self):
        self.assertEqual(_clocks_from_ratios([100.0], 0), [])

    def test_invalid_input(self):
        self.assertEqual(_group_logical_clocks([], 4), {})
        self.assertEqual(_group_logical_clocks([1000], 0), {})


class IntelThreadUsageTests(unittest.TestCase):
    """Intel HT: o LHM chama "CPU Core #1 Thread #1" a cada processador logico."""

    def _payload(self, loads):
        sensors = [
            (f"CPU Core #{core} Thread #{thread}", "Load", value)
            for (core, thread), value in loads.items()
        ]
        sensors.append(("CPU Total", "Load", 20.0))
        sensors.append(("CPU Core Max", "Load", 90.0))
        return _snapshot(_cpu_payload(sensors))

    def test_thread_named_loads_are_grouped_per_core(self):
        snapshot = self._payload({
            (1, 1): 100.0, (1, 2): 10.0,
            (2, 1): 20.0, (2, 2): 20.0,
        })
        usage = lhm_core_usage(snapshot)
        self.assertEqual(usage["core_usage"], {"C0": 55.0, "C1": 20.0})
        self.assertEqual(
            usage["core_thread_usage"], {"C0": [100.0, 10.0], "C1": [20.0, 20.0]})

    def test_thread_named_loads_keep_existing_keys(self):
        snapshot = self._payload({
            (1, 1): 10.0, (1, 2): 30.0,
            (2, 1): 40.0, (2, 2): 60.0,
        })
        usage = lhm_core_usage(snapshot, existing_keys={"C0", "C1"})
        self.assertEqual(usage["core_usage"], {"C0": 20.0, "C1": 50.0})

    def test_thread_count_mismatch_does_not_override(self):
        snapshot = self._payload({(1, 1): 10.0, (1, 2): 30.0})
        self.assertEqual(lhm_core_usage(snapshot, existing_keys={"C0", "C1"}), {})


class GpuMigrationTests(unittest.TestCase):
    """Sensor names taken from the real RX 6650 XT snapshot."""

    def _payload(self, sensors):
        return _snapshot({
            "bridgeVersion": 2,
            "capturedAt": time.time(),
            "lhmVersion": "0.9.6.0",
            "hardware": [{
                "name": "AMD Radeon RX 6650 XT",
                "hardwareType": "GpuAmd",
                "identifier": "/gpu-amd/0",
                "parentIdentifier": None,
                "sensors": [
                    {
                        "name": name,
                        "sensorType": kind,
                        "identifier": f"/gpu-amd/0/{kind.lower()}/{index}",
                        "value": value,
                        "min": None,
                        "max": None,
                    }
                    for index, (name, kind, value) in enumerate(sensors)
                ],
            }],
        })

    def test_real_sensor_names_map_to_dashboard_fields(self):
        snapshot = self._payload([
            ("GPU Core", "Temperature", 51.0),
            ("GPU Hot Spot", "Temperature", 52.0),
            ("GPU Core", "Load", 1.0),
            ("GPU Core", "Clock", 188.0),
            ("GPU Package", "Power", 17.0),
            ("GPU Memory Used", "SmallData", 1563.0),
        ])
        values = lhm_gpu_values(snapshot)
        self.assertEqual(values["temp"], 51.0)
        self.assertEqual(values["hotspot"], 52.0)
        self.assertEqual(values["usage"], 1.0)
        self.assertEqual(values["clock"], 188.0)
        self.assertEqual(values["power"], 17.0)
        self.assertEqual(values["vram_usage"], 1563.0)
        self.assertEqual(values["vram_unit"], "MB")

    def test_zero_gpu_power_is_not_used(self):
        snapshot = self._payload([
            ("GPU Core", "Temperature", 51.0),
            ("GPU Package", "Power", 0.0),
        ])
        values = lhm_gpu_values(snapshot)
        self.assertNotIn("power", values)
        self.assertEqual(values["temp"], 51.0)

    def test_other_vendor_names_fall_back_by_type(self):
        snapshot = self._payload([
            ("GPU Core", "Temperature", 60.0),
            ("GPU Core", "Load", 45.0),
            ("GPU Core", "Clock", 1500.0),
        ])
        values = lhm_gpu_values(snapshot)
        self.assertEqual(values["temp"], 60.0)
        self.assertEqual(values["usage"], 45.0)
        self.assertEqual(values["clock"], 1500.0)

    def test_suspect_gpu_sensor_is_not_used(self):
        snapshot = self._payload([
            ("GPU Core", "Temperature", 0.0),
            ("GPU Core", "Load", 30.0),
            ("GPU Core", "Clock", 800.0),
        ])
        values = lhm_gpu_values(snapshot)
        self.assertNotIn("temp", values)
        self.assertEqual(values["usage"], 30.0)

    def test_no_gpu_present_returns_nothing(self):
        snapshot = _snapshot(_cpu_payload([("Core (Tctl/Tdie)", "Temperature", 54.5)]))
        self.assertEqual(lhm_gpu_values(snapshot), {})

    def test_disabled_gpu_with_only_memory_and_load_channels_is_ignored(self):
        # Real snapshot of an RX 580 disabled in Device Manager: LHM keeps
        # the device, but temperature/clock/power become UNAVAILABLE and the
        # memory/load channels keep reporting zeros.
        snapshot = self._payload([
            ("GPU Memory Total", "SmallData", 8192.0),
            ("GPU Memory Used", "SmallData", 0.0),
            ("GPU Memory Free", "SmallData", 8192.0),
            ("D3D 3D", "Load", 0.0),
            ("GPU Core", "Load", 0.0),
        ])
        self.assertEqual(lhm_gpu_values(snapshot), {})
        self.assertEqual(lhm_gpu_values_by_device(snapshot), [])

    def test_only_the_live_gpu_is_returned(self):
        payload = {
            "bridgeVersion": 2,
            "capturedAt": time.time(),
            "lhmVersion": "0.9.6.0",
            "hardware": [
                {
                    "name": "AMD Radeon RX 580 2048SP",
                    "hardwareType": "GpuAmd",
                    "identifier": "/gpu-amd/0",
                    "parentIdentifier": None,
                    "sensors": [
                        {"name": "GPU Memory Total", "sensorType": "SmallData",
                         "identifier": "/gpu-amd/0/smalldata/0", "value": 8192.0,
                         "min": None, "max": None},
                        {"name": "GPU Core", "sensorType": "Load",
                         "identifier": "/gpu-amd/0/load/0", "value": 0.0,
                         "min": None, "max": None},
                    ],
                },
                {
                    "name": "AMD Radeon RX 6650 XT",
                    "hardwareType": "GpuAmd",
                    "identifier": "/gpu-amd/7",
                    "parentIdentifier": None,
                    "sensors": [
                        {"name": "GPU Core", "sensorType": "Temperature",
                         "identifier": "/gpu-amd/7/temperature/0", "value": 48.0,
                         "min": None, "max": None},
                        {"name": "GPU Core", "sensorType": "Clock",
                         "identifier": "/gpu-amd/7/clock/0", "value": 69.0,
                         "min": None, "max": None},
                    ],
                },
            ],
        }
        snapshot = _snapshot(payload)
        devices = lhm_gpu_values_by_device(snapshot)
        self.assertEqual([item["name"] for item in devices], ["AMD Radeon RX 6650 XT"])
        self.assertEqual(lhm_gpu_values(snapshot)["temp"], 48.0)

    def test_vram_total_is_reported_in_gb(self):
        snapshot = self._payload([
            ("GPU Core", "Temperature", 45.0),
            ("GPU Memory Total", "SmallData", 8176.0),
            ("GPU Memory Used", "SmallData", 1563.0),
        ])
        values = lhm_gpu_values(snapshot)
        self.assertAlmostEqual(values["vram_total_gb"], 7.98, places=2)
        self.assertEqual(values["vram_usage"], 1563.0)


class RamMigrationTests(unittest.TestCase):
    """Corsair DIMMs expose 'DIMM #N' plus limit/resolution channels."""

    def _payload(self, modules):
        hardware = []
        for index, (label, sensors) in enumerate(modules):
            hardware.append({
                "name": label,
                "hardwareType": "Memory",
                "identifier": f"/memory/dimm/{index}",
                "parentIdentifier": None,
                "sensors": [
                    {
                        "name": name,
                        "sensorType": kind,
                        "identifier": f"/memory/dimm/{index}/{kind.lower()}/{position}",
                        "value": value,
                        "min": None,
                        "max": None,
                    }
                    for position, (name, kind, value) in enumerate(sensors)
                ],
            })
        return _snapshot({
            "bridgeVersion": 2,
            "capturedAt": time.time(),
            "lhmVersion": "0.9.6.0",
            "hardware": hardware,
        })

    def test_dimm_temperatures_are_returned_as_name_value_tuples(self):
        snapshot = self._payload([
            ("Corsair (#2)", [
                ("DIMM #2", "Temperature", 42.0),
                ("Thermal Sensor High Limit", "Temperature", 0.0),
                ("Temperature Sensor Resolution", "Temperature", 0.25),
            ]),
            ("Corsair (#3)", [("DIMM #3", "Temperature", 41.0)]),
        ])
        values = lhm_ram_values(snapshot)
        self.assertEqual(values["ram_temps"], [("DIMM #2", 42.0), ("DIMM #3", 41.0)])

    def test_dimms_are_ordered_by_number(self):
        snapshot = self._payload([
            ("B", [("DIMM #4", "Temperature", 40.0)]),
            ("A", [("DIMM #1", "Temperature", 38.0)]),
        ])
        self.assertEqual(
            [name for name, _ in lhm_ram_values(snapshot)["ram_temps"]],
            ["DIMM #1", "DIMM #4"],
        )

    def test_usage_sensors_are_not_treated_as_dimms(self):
        snapshot = self._payload([
            ("Total Memory", [
                ("Memory Used", "Data", 12.2),
                ("Memory", "Load", 38.0),
            ]),
        ])
        values = lhm_ram_values(snapshot)
        self.assertNotIn("ram_temps", values)
        self.assertAlmostEqual(values["ram_usage_pct"], 38.0)

    def test_suspect_dimm_temperature_is_skipped(self):
        snapshot = self._payload([("A", [("DIMM #1", "Temperature", 0.0)])])
        self.assertEqual(lhm_ram_values(snapshot), {})


    def test_usage_and_total_come_from_the_total_memory_device(self):
        snapshot = self._payload([
            ("Total Memory", [
                ("Memory Used", "Data", 12.19),
                ("Memory Available", "Data", 19.74),
                ("Memory", "Load", 38.17),
            ]),
        ])
        values = lhm_ram_values(snapshot)
        self.assertAlmostEqual(values["ram_used_gb"], 12.19)
        self.assertAlmostEqual(values["ram_total_gb"], 31.93)
        self.assertAlmostEqual(values["ram_usage_pct"], 38.17)
        self.assertNotIn("ram_available_gb", values)





if __name__ == "__main__":
    unittest.main()
