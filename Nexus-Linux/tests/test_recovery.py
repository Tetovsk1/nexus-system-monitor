"""Tests for provider recovery: restart backoff and pipe reconnection."""
import io
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    LibreHardwareMonitorServiceProvider,
    provider_restart_delay,
)

PAYLOAD = {
    "bridgeVersion": 2,
    "capturedAt": time.time(),
    "lhmVersion": "0.9.6.0",
    "hardware": [{
        "name": "AMD Ryzen 7 5800X",
        "hardwareType": "Cpu",
        "identifier": "/amdcpu/0",
        "parentIdentifier": None,
        "sensors": [{
            "name": "CPU Total",
            "sensorType": "Load",
            "identifier": "/amdcpu/0/load/0",
            "value": 12.0,
            "min": None,
            "max": None,
        }],
    }],
}


class RestartBackoffTests(unittest.TestCase):
    def test_backoff_starts_at_base_and_doubles(self):
        self.assertEqual(provider_restart_delay(0, base=5.0), 5.0)
        self.assertEqual(provider_restart_delay(1, base=5.0), 5.0)
        self.assertEqual(provider_restart_delay(2, base=5.0), 10.0)
        self.assertEqual(provider_restart_delay(3, base=5.0), 20.0)
        self.assertEqual(provider_restart_delay(4, base=5.0), 40.0)

    def test_backoff_is_capped(self):
        self.assertEqual(provider_restart_delay(5, base=5.0, cap=60.0), 60.0)
        self.assertEqual(provider_restart_delay(50, base=5.0, cap=60.0), 60.0)

    def test_cap_never_below_base(self):
        self.assertEqual(provider_restart_delay(3, base=30.0, cap=10.0), 30.0)


class ServiceReconnectTests(unittest.TestCase):
    def test_reconnects_after_the_service_comes_back(self):
        attempts = {"count": 0}

        def opener(path):
            del path
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise FileNotFoundError(2, "O sistema não pode encontrar o ficheiro especificado")
            return io.BytesIO((json.dumps(PAYLOAD) + "\n").encode("utf-8"))

        provider = LibreHardwareMonitorServiceProvider(
            pipe_path=r"\\.\pipe\test",
            reconnect_delay=0.05,
            opener=opener,
        )
        self.addCleanup(provider.close)
        provider.initialize()

        deadline = time.time() + 3.0
        while time.time() < deadline and not provider.hardware_inventory():
            time.sleep(0.02)

        self.assertGreaterEqual(attempts["count"], 3)
        self.assertTrue(provider.hardware_inventory())
        self.assertTrue(provider.health()["available"])
        self.assertIsNone(provider.health()["last_error"])

    def test_stale_bridge_health_reports_unavailable_without_dropping_readings(self):
        def opener(path):
            del path
            return io.BytesIO((json.dumps(PAYLOAD) + "\n").encode("utf-8"))

        provider = LibreHardwareMonitorServiceProvider(
            pipe_path=r"\\.\pipe\test",
            reconnect_delay=0.05,
            opener=opener,
        )
        self.addCleanup(provider.close)
        provider.initialize()
        deadline = time.time() + 3.0
        while time.time() < deadline and not provider.hardware_inventory():
            time.sleep(0.02)

        provider._last_payload_at = time.time() - 120.0
        health = provider.health()
        self.assertFalse(health["available"])
        self.assertTrue(health["has_snapshot"])
        self.assertEqual(health["last_error"], "O snapshot LHM está desatualizado.")


class ProcessHealthTests(unittest.TestCase):
    def test_health_exposes_backoff_state(self):
        from nexus_sensor_engine import LibreHardwareMonitorProcessProvider

        provider = LibreHardwareMonitorProcessProvider(
            app_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            command=[sys.executable, "-c", "import time; time.sleep(0.05)"],
        )
        health = provider.health()
        self.assertEqual(health["consecutive_failures"], 0)
        self.assertEqual(health["restart_backoff_seconds"], provider.restart_cooldown)
        self.assertEqual(health["transport"], "process")

    def test_provider_status_carries_the_transport_into_the_report(self):
        from nexus_sensor_engine import ProviderStatus, SensorSnapshot, build_diagnostic_report

        snapshot = SensorSnapshot(providers={
            "libre_hardware_monitor": ProviderStatus(
                "libre_hardware_monitor", True, True, transport="service-pipe"
            )
        })
        report = build_diagnostic_report(snapshot)
        self.assertEqual(
            report["providers"]["libre_hardware_monitor"]["transport"], "service-pipe"
        )


if __name__ == "__main__":
    unittest.main()
