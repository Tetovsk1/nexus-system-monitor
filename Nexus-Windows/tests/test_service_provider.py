"""Tests for the named-pipe (Windows service) LHM provider.

The transport itself is trivial; what must be proven here is that the service
path parses exactly like the process path, keeps the parent/child hierarchy and
degrades to STALE instead of silently dropping readings.
"""
import io
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    LibreHardwareMonitorServiceProvider,
    SensorState,
)


def _payload(captured_at=None):
    return {
        "bridgeVersion": 2,
        "capturedAt": captured_at if captured_at is not None else time.time(),
        "lhmVersion": "0.9.6.0",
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
                "identifier": "/lpc/nct6796d/0",
                "parentIdentifier": "/motherboard",
                "sensors": [
                    {
                        "name": "Temperature #1",
                        "sensorType": "Temperature",
                        "identifier": "/lpc/nct6796d/0/temperature/0",
                        "value": 35.0,
                        "min": None,
                        "max": None,
                    },
                    {
                        "name": "Fan #6",
                        "sensorType": "Fan",
                        "identifier": "/lpc/nct6796d/0/fan/5",
                        "value": 11739.0,
                        "min": None,
                        "max": None,
                    },
                ],
            },
            {
                "name": "AMD Ryzen 7 5800X",
                "hardwareType": "Cpu",
                "identifier": "/amdcpu/0",
                "parentIdentifier": None,
                "sensors": [
                    {
                        "name": "Core (Tctl/Tdie)",
                        "sensorType": "Temperature",
                        "identifier": "/amdcpu/0/temperature/2",
                        "value": 54.5,
                        "min": None,
                        "max": None,
                    }
                ],
            },
        ],
    }


class _FakePipe:
    """Hands out a fresh, finite stream per connection."""

    def __init__(self, lines, fail_after=None):
        self._lines = list(lines)
        self._fail_after = fail_after
        self.opens = 0

    def __call__(self, path):
        del path
        self.opens += 1
        if self._fail_after is not None and self.opens > self._fail_after:
            raise FileNotFoundError(2, "O sistema não pode encontrar o ficheiro especificado")
        return io.BytesIO(b"".join((line + "\n").encode("utf-8") for line in self._lines))


def _wait_for(predicate, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class ServiceProviderTests(unittest.TestCase):
    def _provider(self, opener, **kwargs):
        provider = LibreHardwareMonitorServiceProvider(
            pipe_path=r"\\.\pipe\test",
            reconnect_delay=0.1,
            opener=opener,
            **kwargs,
        )
        self.addCleanup(provider.close)
        return provider

    def test_reads_snapshot_and_preserves_parent_hierarchy(self):
        provider = self._provider(_FakePipe([json.dumps(_payload())]))
        provider.initialize()

        self.assertTrue(_wait_for(lambda: provider.hardware_inventory()))
        inventory = provider.hardware_inventory()
        self.assertEqual(len(inventory), 3)

        superio = next(item for item in inventory if item.hardware_type == "SuperIO")
        self.assertIsNotNone(superio.parent_device_id)
        motherboard = next(item for item in inventory if item.hardware_type == "Motherboard")
        self.assertEqual(superio.parent_device_id, motherboard.device_id)

        readings = list(provider.read())
        names = " | ".join(item.name for item in readings)
        self.assertIn("Core (Tctl/Tdie)", names)
        self.assertIn("Fan #6", names)
        # 11 739 rpm is physically implausible, so the sanity rules flag it.
        fan = next(item for item in readings if item.name.endswith("Fan #6"))
        self.assertEqual(fan.status, SensorState.SUSPECT)

        health = provider.health()
        self.assertTrue(health["available"])
        self.assertEqual(health["transport"], "service-pipe")
        self.assertEqual(health["bridge_version"], 2)

    def test_keeps_last_values_but_marks_them_stale_when_the_service_goes_quiet(self):
        provider = self._provider(_FakePipe([json.dumps(_payload())]))
        provider.initialize()
        self.assertTrue(_wait_for(lambda: provider.hardware_inventory()))

        # Simulate a service that stopped sending snapshots.
        provider._last_payload_at = time.time() - 60.0

        readings = list(provider.read())
        self.assertTrue(readings)
        self.assertTrue(all(item.status == SensorState.STALE for item in readings))
        self.assertTrue(all(not item.available for item in readings))
        self.assertFalse(provider.health()["available"])

    def test_reports_unavailable_when_the_service_is_not_installed(self):
        def opener(path):
            del path
            raise FileNotFoundError(2, "O sistema não pode encontrar o ficheiro especificado")

        provider = self._provider(opener)
        provider.initialize()
        self.assertTrue(_wait_for(lambda: provider.health()["last_error"] is not None))

        health = provider.health()
        self.assertFalse(health["available"])
        self.assertIn("indisponível", (health["last_error"] or "").lower())
        self.assertEqual(list(provider.read()), [])

    def test_probe_detects_a_listening_service(self):
        self.assertTrue(self._provider(_FakePipe([])).probe())

        def opener(path):
            del path
            raise FileNotFoundError(2, "missing")

        self.assertFalse(self._provider(opener).probe())


if __name__ == "__main__":
    unittest.main()
