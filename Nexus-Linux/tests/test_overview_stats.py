"""Testes dos novos indicadores da Visão geral (rede e disco C)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    SensorSnapshot,
    lhm_network_values,
    readings_from_lhm_payload,
)


def _network_snapshot():
    payload = {
        "bridgeVersion": 2,
        "capturedAt": 1.0,
        "lhmVersion": "0.9.6.0",
        "hardware": [
            {
                "name": "Wi-Fi", "hardwareType": "Network", "identifier": "/nic/wifi",
                "parentIdentifier": None,
                "sensors": [
                    {"name": "Wi-Fi — Download Speed", "sensorType": "Throughput",
                     "identifier": "/nic/wifi/0", "value": 1000000.0, "unit": "B/s"},
                    {"name": "Wi-Fi — Upload Speed", "sensorType": "Throughput",
                     "identifier": "/nic/wifi/1", "value": 500000.0, "unit": "B/s"},
                    {"name": "Wi-Fi — Data Downloaded", "sensorType": "Data",
                     "identifier": "/nic/wifi/2", "value": 10.0, "unit": "GB"},
                    {"name": "Wi-Fi — Data Uploaded", "sensorType": "Data",
                     "identifier": "/nic/wifi/3", "value": 0.5, "unit": "GB"},
                    {"name": "Wi-Fi — Network Utilization", "sensorType": "Load",
                     "identifier": "/nic/wifi/4", "value": 12.5, "unit": "%"},
                ],
            },
            {
                "name": "Wi-Fi-VirtualBox NDIS Light-Weight Filter-0000",
                "hardwareType": "Network", "identifier": "/nic/vbox",
                "parentIdentifier": None,
                "sensors": [
                    {"name": "Wi-Fi-VirtualBox NDIS Light-Weight Filter-0000 — Download Speed",
                     "sensorType": "Throughput", "identifier": "/nic/vbox/0",
                     "value": 9999999.0, "unit": "B/s"},
                ],
            },
            {
                "name": "Ethernet 2", "hardwareType": "Network", "identifier": "/nic/eth2",
                "parentIdentifier": None,
                "sensors": [
                    {"name": "Ethernet 2 — Download Speed", "sensorType": "Throughput",
                     "identifier": "/nic/eth2/0", "value": 0.0, "unit": "B/s"},
                    {"name": "Ethernet 2 — Data Downloaded", "sensorType": "Data",
                     "identifier": "/nic/eth2/1", "value": 0.0, "unit": "GB"},
                ],
            },
        ],
    }
    snapshot = SensorSnapshot()
    for reading in readings_from_lhm_payload(payload):
        snapshot.add(reading)
    return snapshot


class OverviewStatsTests(unittest.TestCase):
    def test_network_values_pick_active_physical_adapter(self):
        values = lhm_network_values(_network_snapshot())
        self.assertEqual(values["name"], "Wi-Fi")
        self.assertEqual(values["adapter_count"], 1)
        self.assertEqual(values["adapters"], ["Wi-Fi"])
        self.assertAlmostEqual(values["download_bps"], 1000000.0)
        self.assertAlmostEqual(values["upload_bps"], 500000.0)
        self.assertAlmostEqual(values["downloaded_gb"], 10.0)
        self.assertAlmostEqual(values["uploaded_gb"], 0.5)
        self.assertAlmostEqual(values["utilization_pct"], 12.5)

    def test_network_values_empty_snapshot(self):
        self.assertEqual(lhm_network_values(SensorSnapshot()), {})


if __name__ == "__main__":
    unittest.main()
