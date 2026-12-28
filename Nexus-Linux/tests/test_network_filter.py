"""Tests for the virtual-network-adapter filter.

Names taken from the validation machine, where 42 pseudo-adapters produced 210
of the 482 sensors in the snapshot.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nexus_sensor_engine import (  # noqa: E402
    inventory_from_lhm_payload,
    readings_from_lhm_payload,
)

ADAPTER_NAMES = [
    "Ethernet",
    "Hamachi",
    "Ethernet-QoS Packet Scheduler-0000",
    "Ethernet-WFP Native MAC Layer LightWeight Filter-0000",
    "Wi-Fi 2-Native WiFi Filter Driver-0000",
    "Wi-Fi 2-Virtual WiFi Filter Driver-0000",
    "Ethernet (Depurador de Kernel)",
    "Wi-Fi 2-QoS Packet Scheduler-0000",
]


def _payload(names):
    hardware = []
    for index, name in enumerate(names):
        hardware.append({
            "name": name,
            "hardwareType": "Network",
            "identifier": f"/nic/{index}",
            "parentIdentifier": None,
            "sensors": [
                {
                    "name": "Throughput",
                    "sensorType": "Throughput",
                    "identifier": f"/nic/{index}/throughput/0",
                    "value": 12.5,
                    "min": None,
                    "max": None,
                },
                {
                    "name": "Data",
                    "sensorType": "Data",
                    "identifier": f"/nic/{index}/data/0",
                    "value": 1000.0,
                    "min": None,
                    "max": None,
                },
            ],
        })
    return {
        "bridgeVersion": 2,
        "capturedAt": time.time(),
        "lhmVersion": "0.9.6.0",
        "hardware": hardware,
    }


class NetworkFilterTests(unittest.TestCase):
    def test_pseudo_adapters_are_dropped_and_real_ones_kept(self):
        devices = inventory_from_lhm_payload(_payload(ADAPTER_NAMES))
        names = {device.name for device in devices}
        self.assertEqual(names, {"Ethernet", "Hamachi"})

    def test_readings_follow_the_inventory(self):
        readings = readings_from_lhm_payload(_payload(ADAPTER_NAMES))
        self.assertEqual(len(readings), 4)  # two adapters x two counters
        self.assertTrue(all("QoS" not in item.name for item in readings))
        self.assertTrue(all("WFP" not in item.name for item in readings))

    def test_non_network_hardware_is_never_filtered(self):
        payload = _payload(["Ethernet"])
        payload["hardware"].append({
            "name": "WFP Something",  # wrong type on purpose
            "hardwareType": "Storage",
            "identifier": "/storage/0",
            "parentIdentifier": None,
            "sensors": [],
        })
        names = {device.name for device in inventory_from_lhm_payload(payload)}
        self.assertIn("WFP Something", names)


if __name__ == "__main__":
    unittest.main()
