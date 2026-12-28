"""Testes do fornecedor Linux sysfs/procfs e helpers de plataforma Linux."""
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nexus_sensor_engine as engine  # noqa: E402
import nexus_linux_sensors as linux_sensors  # noqa: E402


def _write(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class LinuxSysfsProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="nexus-linux-provider-")
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.sys = os.path.join(self.root, "sys")
        self.proc = os.path.join(self.root, "proc")
        self.mount_point = os.path.join(self.root, "mnt")
        os.makedirs(self.mount_point, exist_ok=True)
        self.now = [1000.0]
        self.smartctl_calls = []
        self._build_fixture()
        self.provider = linux_sensors.LinuxSysfsSensorProvider(
            sysfs_root=self.sys,
            proc_root=self.proc,
            clock=lambda: self.now[0],
            command_runner=self._run_command,
        )
        self.provider.initialize()

    def _run_command(self, command, timeout=None):
        del timeout
        self.smartctl_calls.append(list(command))
        if command and command[0] == "smartctl" and command[-1] == "/dev/nvme0n1":
            return json.dumps({"nvme_smart_health_information_log":
                               {"percentage_used": 35}})
        return None

    def _snapshot(self, readings):
        return engine.SensorSnapshot(
            readings={reading.sensor_id: reading for reading in readings},
            hardware={device.device_id: device
                      for device in self.provider.hardware_inventory()},
        )

    def _build_fixture(self):
        sys = self.sys
        proc = self.proc

        # CPU hwmon (k10temp).
        _write(os.path.join(sys, "class", "hwmon", "hwmon0", "name"), "k10temp")
        _write(os.path.join(sys, "class", "hwmon", "hwmon0", "temp1_input"), "65500")
        _write(os.path.join(sys, "class", "hwmon", "hwmon0", "temp1_label"), "Tctl")
        _write(os.path.join(sys, "class", "hwmon", "hwmon0", "temp2_input"), "60000")
        _write(os.path.join(sys, "class", "hwmon", "hwmon0", "temp2_label"), "Tccd1")

        # DIMM hwmon (jc42).
        _write(os.path.join(sys, "class", "hwmon", "hwmon1", "name"), "jc42")
        _write(os.path.join(sys, "class", "hwmon", "hwmon1", "temp1_input"), "54000")

        # SuperIO hwmon (nct6798).
        base_board = os.path.join(sys, "class", "hwmon", "hwmon2")
        _write(os.path.join(base_board, "name"), "nct6798")
        _write(os.path.join(base_board, "temp1_input"), "45000")
        _write(os.path.join(base_board, "temp1_label"), "SYSTIN")
        _write(os.path.join(base_board, "fan1_input"), "800")
        _write(os.path.join(base_board, "fan1_label"), "CPU Fan")
        _write(os.path.join(base_board, "fan2_input"), "1200")
        _write(os.path.join(base_board, "pwm1"), "128")
        _write(os.path.join(base_board, "pwm1_max"), "255")
        _write(os.path.join(base_board, "in0_input"), "12000")
        _write(os.path.join(base_board, "in0_label"), "Vcore")
        _write(os.path.join(base_board, "curr1_input"), "5000")
        _write(os.path.join(base_board, "curr1_label"), "CPU Current")
        _write(os.path.join(base_board, "power1_average"), "45000000")
        _write(os.path.join(base_board, "power1_label"), "CPU Package")

        # DMI board identity.
        _write(os.path.join(sys, "class", "dmi", "id", "board_vendor"), "ASUSTeK")
        _write(os.path.join(sys, "class", "dmi", "id", "board_name"), "ROG STRIX")

        # CPU topology (2 physical cores, 4 logical CPUs).
        for index in range(4):
            cpu_base = os.path.join(sys, "devices", "system", "cpu", f"cpu{index}")
            core_id = index // 2
            siblings = "0,1" if core_id == 0 else "2,3"
            _write(os.path.join(cpu_base, "topology", "physical_package_id"), "0")
            _write(os.path.join(cpu_base, "topology", "core_id"), str(core_id))
            _write(os.path.join(cpu_base, "topology", "thread_siblings_list"), siblings)
            freq = ("4000000", "4200000", "3800000", "4000000")[index]
            _write(os.path.join(cpu_base, "cpufreq", "scaling_cur_freq"), freq)
        blocks = []
        for index in range(4):
            mhz = ("4000.000", "4200.000", "3800.000", "4000.000")[index]
            blocks.append(
                f"processor\t: {index}\n"
                f"model name\t: AMD Ryzen 7 5800X 8-Core Processor\n"
                f"cpu MHz\t\t: {mhz}\n"
            )
        _write(os.path.join(proc, "cpuinfo"), "\n".join(blocks))
        self._write_cpu_stat(
            ("100 0 100 800 0 0 0 0",) * 4,
        )

        # RAPL package domain.
        _write(os.path.join(sys, "class", "powercap", "intel-rapl:0", "name"), "package-0")
        _write(os.path.join(sys, "class", "powercap", "intel-rapl:0", "energy_uj"),
               "1000000")
        _write(os.path.join(sys, "class", "powercap", "intel-rapl:0",
                            "max_energy_range_uj"), "1000000000")

        # Memory info.
        _write(os.path.join(proc, "meminfo"),
               "MemTotal:       33554432 kB\n"
               "MemFree:         1000000 kB\n"
               "MemAvailable:   16777216 kB\n")

        # GPU via DRM + hwmon.
        gpu_device = os.path.join(sys, "class", "drm", "card0", "device")
        _write(os.path.join(gpu_device, "vendor"), "0x1002")
        _write(os.path.join(gpu_device, "model"), "Navi 23 [Radeon RX 6650 XT]")
        _write(os.path.join(gpu_device, "uevent"), "PCI_SLOT_NAME=0000:0f:00.0\n")
        _write(os.path.join(gpu_device, "gpu_busy_percent"), "91")
        _write(os.path.join(gpu_device, "mem_info_vram_used"), str(7164 * 1024 * 1024))
        _write(os.path.join(gpu_device, "mem_info_vram_total"), str(8 * 1024 * 1024 * 1024))
        _write(os.path.join(gpu_device, "pp_dpm_sclk"),
               "0: 500Mhz\n1: 2725Mhz *\n")
        _write(os.path.join(gpu_device, "pp_dpm_mclk"),
               "0: 1000Mhz\n1: 1094Mhz *\n")
        gpu_hwmon = os.path.join(gpu_device, "hwmon", "hwmon3")
        _write(os.path.join(gpu_hwmon, "name"), "amdgpu")
        _write(os.path.join(gpu_hwmon, "temp1_input"), "74000")
        _write(os.path.join(gpu_hwmon, "temp1_label"), "edge")
        _write(os.path.join(gpu_hwmon, "temp2_input"), "86000")
        _write(os.path.join(gpu_hwmon, "temp2_label"), "junction")
        _write(os.path.join(gpu_hwmon, "temp3_input"), "74000")
        _write(os.path.join(gpu_hwmon, "temp3_label"), "mem")
        _write(os.path.join(gpu_hwmon, "power1_average"), "83000000")
        _write(os.path.join(gpu_hwmon, "fan1_input"), "1500")

        # Storage + partition + NVMe hwmon + block stat.
        block_base = os.path.join(sys, "class", "block")
        _write(os.path.join(block_base, "nvme0n1", "device", "model"), "NE-1TB 2280 ")
        _write(os.path.join(block_base, "nvme0n1", "dev"), "259:0")
        _write(os.path.join(block_base, "nvme0n1", "stat"),
               "100 0 2048 100 50 0 1024 50 0 400 0")
        _write(os.path.join(block_base, "nvme0n1", "device", "hwmon", "hwmon4", "name"),
               "nvme")
        _write(os.path.join(block_base, "nvme0n1", "device", "hwmon", "hwmon4",
                            "temp1_input"), "54000")
        _write(os.path.join(block_base, "nvme0n1", "device", "hwmon", "hwmon4",
                            "temp1_label"), "Composite")
        _write(os.path.join(block_base, "nvme0n1p1", "dev"), "259:1")
        _write(os.path.join(block_base, "nvme0n1p1", "partition"), "1")

        # Network interfaces (one physical, two virtual).
        net_base = os.path.join(sys, "class", "net")
        _write(os.path.join(net_base, "wlp5s0", "statistics", "rx_bytes"),
               str(int(1.0 * 1024 ** 3)))
        _write(os.path.join(net_base, "wlp5s0", "statistics", "tx_bytes"),
               str(int(0.5 * 1024 ** 3)))
        _write(os.path.join(net_base, "wlp5s0", "speed"), "1000")
        _write(os.path.join(net_base, "lo", "statistics", "rx_bytes"), "999")
        _write(os.path.join(net_base, "lo", "statistics", "tx_bytes"), "999")
        _write(os.path.join(net_base, "docker0", "statistics", "rx_bytes"), "999")
        _write(os.path.join(net_base, "docker0", "statistics", "tx_bytes"), "999")

        # Mount info mapping nvme0n1p1 -> disk nvme0n1.
        _write(os.path.join(proc, "self", "mountinfo"),
               f"36 35 259:1 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p1 rw\n"
               f"37 36 259:1 / {self.mount_point} rw,relatime - ext4 /dev/nvme0n1p1 rw\n")

    def _write_cpu_stat(self, cpu_lines):
        lines = ["cpu  0 0 0 0 0 0 0 0 0"]
        for index, line in enumerate(cpu_lines):
            lines.append(f"cpu{index} {line}")
        _write(os.path.join(self.proc, "stat"), "\n".join(lines) + "\n")

    def test_first_poll_reads_hardware_and_metrics(self):
        readings = list(self.provider.read())
        self.assertGreater(len(readings), 20)
        health = self.provider.health()
        self.assertTrue(health["available"])
        self.assertEqual(health["transport"], "sysfs")

        snapshot = self._snapshot(readings)
        dashboard = engine.lhm_dashboard_values(snapshot)
        self.assertEqual(dashboard["cpu_temp"], 65.5)
        self.assertNotIn("cpu_power", dashboard)

        gpus = engine.lhm_gpu_values_by_device(snapshot)
        self.assertEqual(len(gpus), 1)
        values = gpus[0]["values"]
        self.assertEqual(gpus[0]["name"], "Navi 23 [Radeon RX 6650 XT]")
        self.assertEqual(values["usage"], 91.0)
        self.assertEqual(values["clock"], 2725.0)
        self.assertEqual(values["temp"], 74.0)
        self.assertEqual(values["hotspot"], 86.0)
        self.assertEqual(values["vram_temp"], 74.0)
        self.assertEqual(values["power"], 83.0)
        self.assertAlmostEqual(values["vram_usage"], 7164.0, places=1)

        ram = engine.lhm_ram_values(snapshot)
        self.assertEqual(ram["ram_total_gb"], 32.0)
        self.assertEqual(ram["ram_used_gb"], 16.0)
        self.assertEqual(ram["ram_usage_pct"], 50.0)
        self.assertEqual(ram["ram_temps"], [("DIMM #1", 54.0)])

        self.assertEqual(engine.lhm_cpu_fan_rpm(snapshot), 800.0)
        hardware = list(snapshot.hardware.values())
        self.assertTrue(any(device.name == "ASUSTeK ROG STRIX"
                            and device.hardware_type == "Motherboard" for device in hardware))
        self.assertTrue(any(device.name == "Nuvoton NCT6798D"
                            and device.hardware_type == "SuperIO" for device in hardware))
        self.assertTrue(any(device.name == "NE-1TB 2280"
                            and device.hardware_type == "Storage" for device in hardware))

        by_short = {}
        for reading in readings:
            short = reading.name.split(" — ")[-1]
            by_short[short] = reading
        self.assertEqual(by_short["CPU Fan"].value, 800.0)
        self.assertEqual(by_short["Control #1"].value, round(128 * 100.0 / 255.0, 1))
        self.assertEqual(by_short["Vcore"].value, 12.0)
        self.assertEqual(by_short["CPU Current"].value, 5.0)
        self.assertEqual(by_short["CPU Package"].value, 45.0)
        self.assertEqual(by_short["Composite Temperature"].value, 54.0)
        self.assertEqual(by_short["Life"].value, 65.0)
        self.assertTrue(any("Used Space" in name for name in by_short))
        self.assertIn(["smartctl", "-j", "-a", "/dev/nvme0n1"], self.smartctl_calls)

    def test_second_poll_computes_deltas(self):
        first = list(self.provider.read())
        self.assertTrue(first)

        # Advance clock and counters by one second.
        self.now[0] = 1001.0
        self._write_cpu_stat((
            "200 0 200 1200 0 0 0 0",  # ~33.3% busy
            "250 0 150 1400 0 0 0 0",  # 25.0% busy
            "150 0 100 1000 0 0 0 0",  # ~16.7% busy
            "200 0 100 1700 0 0 0 0",  # jitter
        ))
        _write(os.path.join(self.sys, "class", "powercap", "intel-rapl:0", "energy_uj"),
               "11000000")
        _write(os.path.join(self.sys, "class", "net", "wlp5s0", "statistics", "rx_bytes"),
               str(int(1.0 * 1024 ** 3) + 1_000_000))
        _write(os.path.join(self.sys, "class", "net", "wlp5s0", "statistics", "tx_bytes"),
               str(int(0.5 * 1024 ** 3) + 500_000))
        _write(os.path.join(self.sys, "class", "block", "nvme0n1", "stat"),
               "100 0 4096 200 50 0 2048 100 0 1400 0")

        second = list(self.provider.read())
        snapshot = self._snapshot(second)
        dashboard = engine.lhm_dashboard_values(snapshot)
        self.assertAlmostEqual(dashboard["cpu_power"], 10.0, places=1)

        usage = engine.lhm_core_usage(snapshot)
        self.assertEqual(set(usage["core_usage"]), {"C0", "C1"})
        self.assertEqual(set(usage["core_thread_usage"]), {"C0", "C1"})
        self.assertEqual(len(usage["core_thread_usage"]["C0"]), 2)
        self.assertAlmostEqual(usage["core_usage"]["C0"], 29.15, places=2)

        freqs = engine.lhm_core_frequencies(snapshot)
        self.assertAlmostEqual(freqs["core_freqs"]["C0"], 4100.0, places=1)
        self.assertAlmostEqual(freqs["core_freqs"]["C1"], 3900.0, places=1)

        network = engine.lhm_network_values(snapshot)
        self.assertEqual(network["name"], "wlp5s0")
        self.assertEqual(network["adapter_count"], 1)
        self.assertAlmostEqual(network["download_bps"], 1_000_000.0, places=1)
        self.assertAlmostEqual(network["upload_bps"], 500_000.0, places=1)
        self.assertAlmostEqual(network["utilization_pct"], 1.2, places=1)

        by_short = {}
        for reading in second:
            short = reading.name.split(" — ")[-1]
            if (reading.metadata or {}).get("hardware_type") == "Storage":
                by_short[short] = reading
        self.assertAlmostEqual(by_short["Read Rate"].value, 2048 * 512.0, places=1)
        self.assertAlmostEqual(by_short["Write Rate"].value, 1024 * 512.0, places=1)
        self.assertEqual(by_short["Total Activity"].value, 100.0)

    def test_missing_sysfs_and_denied_files_are_tolerated(self):
        empty = tempfile.TemporaryDirectory(prefix="nexus-linux-empty-")
        self.addCleanup(empty.cleanup)
        provider = linux_sensors.LinuxSysfsSensorProvider(
            sysfs_root=os.path.join(empty.name, "sys"),
            proc_root=os.path.join(empty.name, "proc"),
            clock=lambda: 1.0,
        )
        provider.initialize()
        self.assertEqual(list(provider.read()), [])
        health = provider.health()
        self.assertFalse(health["available"])
        self.assertIn("sysfs ausente", " ".join(health["diagnostics"]))

        # A permission-denied or malformed file is simply skipped.
        denied = os.path.join(self.sys, "class", "hwmon", "hwmon0", "temp1_input")
        os.chmod(denied, 0)
        try:
            readings = list(self.provider.read())
        finally:
            os.chmod(denied, 0o644)
        self.assertTrue(readings)
        self.assertFalse(any(
            (reading.metadata or {}).get("sensor_identifier")
            == "temperature/k10temp/temp1"
            for reading in readings
        ))

    def test_transport_selection_on_linux(self):
        logs = []
        provider = engine.create_lhm_provider(
            self.root, transport="service", log=lambda *args: logs.append(args))
        self.assertIsInstance(provider, linux_sensors.LinuxSysfsSensorProvider)
        self.assertTrue(any("Linux" in " ".join(map(str, item)) for item in logs))
        provider.close()

    def test_nested_rapl_powercap_layout_is_discovered(self):
        with tempfile.TemporaryDirectory(prefix="nexus-rapl-nested-") as tmp:
            zone = os.path.join(tmp, "sys", "class", "powercap", "intel-rapl",
                               "intel-rapl:0")
            _write(os.path.join(zone, "name"), "package-0")
            _write(os.path.join(zone, "energy_uj"), "1000000")
            _write(os.path.join(zone, "max_energy_range_uj"), "1000000000")
            provider = linux_sensors.LinuxSysfsSensorProvider(
                sysfs_root=os.path.join(tmp, "sys"),
                proc_root=os.path.join(tmp, "proc"),
                clock=lambda: 1.0,
            )
            provider.initialize()
            zones = provider._rapl_zones()
        self.assertEqual(len(zones), 1)
        self.assertTrue(zones[0]["path"].endswith(os.path.join("intel-rapl:0")))

    def test_rapl_symlink_aliases_are_not_double_counted(self):
        """O sysfs expõe a mesma zona via class/, intel-rapl/ e subsystem/."""
        with tempfile.TemporaryDirectory(prefix="nexus-rapl-aliases-") as tmp:
            sys_root = os.path.join(tmp, "sys")
            proc_root = os.path.join(tmp, "proc")
            real = os.path.join(sys_root, "devices", "virtual", "powercap",
                                "intel-rapl", "intel-rapl:0")
            _write(os.path.join(real, "name"), "package-0")
            _write(os.path.join(real, "energy_uj"), "1000000")
            _write(os.path.join(real, "max_energy_range_uj"), "1000000000")
            class_dir = os.path.join(sys_root, "class", "powercap")
            os.makedirs(class_dir, exist_ok=True)
            os.symlink("../../devices/virtual/powercap/intel-rapl",
                       os.path.join(class_dir, "intel-rapl"))
            os.symlink("../../devices/virtual/powercap/intel-rapl/intel-rapl:0",
                       os.path.join(class_dir, "intel-rapl:0"))
            os.symlink("../../../../class/powercap",
                       os.path.join(real, "..", "subsystem"))
            _write(os.path.join(proc_root, "cpuinfo"),
                   "processor\t: 0\nmodel name\t: Test CPU\n")

            now = [10.0]
            provider = linux_sensors.LinuxSysfsSensorProvider(
                sysfs_root=sys_root,
                proc_root=proc_root,
                clock=lambda: now[0],
            )
            provider.initialize()
            self.assertEqual(len(provider._rapl_zones()), 1)
            list(provider.read())
            now[0] = 11.0
            _write(os.path.join(real, "energy_uj"), "11000000")  # +10 J em 1 s
            readings = list(provider.read())
            power = [reading.value for reading in readings
                     if (reading.metadata or {}).get("sensor_identifier")
                     == "power/cpu_package"]
        self.assertEqual(power, [10.0])


class LinuxPlatformHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_path = pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"
        cls.module = cls._load_module("nexus_pulse_linux_platform_tests")

    @staticmethod
    def _load_module(name):
        import importlib.machinery
        import importlib.util
        old_env = {key: os.environ.get(key)
                   for key in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                               "NEXUS_DISABLE_SYSTEM_INTEGRATION")}
        tmp = tempfile.TemporaryDirectory(prefix="nexus-linux-platform-")
        os.environ["LOCALAPPDATA"] = tmp.name
        os.environ["NEXUS_DISABLE_SYSTEM_INTEGRATION"] = "1"
        try:
            spec = importlib.util.spec_from_file_location(
                name, model_path := str(pathlib.Path(__file__).resolve().parent.parent / "NexusPulse.pyw"),
                loader=importlib.machinery.SourceFileLoader(name, model_path))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            module._TEST_TMP = tmp
            return module
        finally:
            for key, value in old_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    @classmethod
    def tearDownClass(cls):
        tmp = getattr(cls.module, "_TEST_TMP", None)
        if tmp is not None:
            tmp.cleanup()

    def test_linux_paths_and_fonts(self):
        module = self.module
        self.assertEqual(module.LOCAL_DATA_DIR,
                         os.path.join(module._ENV_LOCALAPPDATA, "NexusSystemMonitor"))
        self.assertEqual(module.UI_TEXT_FONT, "Noto Sans")
        self.assertEqual(module.UI_DISPLAY_FONT, "Noto Sans")
        self.assertEqual(module.UI_MONO_FONT, "DejaVu Sans Mono")
        self.assertNotIn("Segoe UI", module.UI_TEXT_FONT_CSS)

    def test_xdg_paths_without_locallocalappdata(self):
        import importlib.machinery
        import importlib.util
        tmp = tempfile.TemporaryDirectory(prefix="nexus-xdg-")
        self.addCleanup(tmp.cleanup)
        old = {key: os.environ.get(key)
               for key in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                           "HOME", "NEXUS_DISABLE_SYSTEM_INTEGRATION")}
        try:
            os.environ.pop("LOCALAPPDATA", None)
            os.environ["XDG_CONFIG_HOME"] = os.path.join(tmp.name, "config")
            os.environ["XDG_DATA_HOME"] = os.path.join(tmp.name, "data")
            os.environ["HOME"] = os.path.join(tmp.name, "home")
            os.environ["NEXUS_DISABLE_SYSTEM_INTEGRATION"] = "1"
            name = "nexus_pulse_xdg_tests"
            spec = importlib.util.spec_from_file_location(
                name, str(self.app_path),
                loader=importlib.machinery.SourceFileLoader(name, str(self.app_path)))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(module.LOCAL_DATA_DIR,
                         os.path.join(tmp.name, "data", "NexusSystemMonitor"))
        self.assertEqual(module.CONFIG_PATH,
                         os.path.join(tmp.name, "config", "NexusPulse", "nexus_config.json"))

    def test_usb_sysfs_detection_and_pawnio(self):
        module = self.module
        with tempfile.TemporaryDirectory(prefix="nexus-usb-") as tmp:
            devices = os.path.join(tmp, "devices")
            _write(os.path.join(devices, "usb1", "idVendor"), "1234")
            monitor = object.__new__(module.KrakenMonitor)
            with mock.patch.object(module, "LINUX_USB_DEVICES_PATH", devices):
                self.assertFalse(monitor._detect_nzxt_usb())
                _write(os.path.join(devices, "usb2", "idVendor"), "1E71")
                self.assertTrue(monitor._detect_nzxt_usb())
        self.assertFalse(module._pawnio_available())

    def test_disk_c_values_targets_linux_root(self):
        module = self.module
        fake_usage = type("Usage", (), {"total": 500 * 1024 ** 3,
                                        "used": 250 * 1024 ** 3,
                                        "free": 250 * 1024 ** 3})()
        with mock.patch.object(module.shutil, "disk_usage", return_value=fake_usage) as mocked:
            values = module._disk_c_values()
        mocked.assert_called_once_with(os.sep)
        self.assertEqual(values["total_gb"], 500.0)
        self.assertEqual(values["used_gb"], 250.0)
        self.assertAlmostEqual(values["percent"], 50.0)

    def test_linux_storage_mapping(self):
        module = self.module
        with tempfile.TemporaryDirectory(prefix="nexus-diskmap-") as tmp:
            system = os.path.join(tmp, "sys")
            proc = os.path.join(tmp, "proc")
            _write(os.path.join(system, "class", "block", "nvme0n1", "device", "model"),
                   "NE-1TB 2280 ")
            _write(os.path.join(system, "class", "block", "nvme0n1", "size"), "2000000")
            _write(os.path.join(system, "class", "block", "sda", "device", "model"),
                   "CT500MX500SSD1")
            _write(os.path.join(system, "class", "block", "sda", "size"), "1000000")
            _write(os.path.join(system, "class", "block", "loop0", "device", "model"),
                   "Loop")
            _write(os.path.join(system, "class", "block", "nvme0n1p1", "partition"), "1")
            _write(os.path.join(proc, "self", "mountinfo"),
                   "36 35 259:1 / / rw - ext4 /dev/nvme0n1p1 rw\n")
            with mock.patch.object(module, "LINUX_SYS_ROOT", system), \
                    mock.patch.object(module, "LINUX_PROC_ROOT", proc), \
                    mock.patch.object(module, "_linux_lsblk_disks", return_value=None):
                entries = module._linux_storage_drive_entries()
        self.assertEqual(entries, [
            {"letter": "C", "model": "NE-1TB 2280", "size": 2000000 * 512},
            {"letter": "D", "model": "CT500MX500SSD1", "size": 1000000 * 512},
        ])

    def test_linux_storage_mapping_lvm_root_falls_back_to_mounted_disk(self):
        module = self.module
        disks = [
            {"name": "sda", "model": "DISK A", "size": 100,
             "mounts": ["/mnt/data"]},
            {"name": "sdb", "model": "DISK B", "size": 200, "mounts": ["/"]},
        ]
        with mock.patch.object(module, "_linux_lsblk_disks", return_value=disks), \
                mock.patch.object(module, "_linux_root_disk_name",
                                  return_value="dm-0"):
            entries = module._linux_storage_drive_entries()
        self.assertEqual(entries, [
            {"letter": "C", "model": "DISK B", "size": 200},
            {"letter": "D", "model": "DISK A", "size": 100},
        ])

    def test_autostart_desktop_file(self):
        module = self.module
        import types
        with tempfile.TemporaryDirectory(prefix="nexus-autostart-") as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            dummy = types.SimpleNamespace(current_config={"start_with_windows": True})
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(module, "DISABLE_SYSTEM_INTEGRATION", False):
                module.NexusPreview._apply_autostart(dummy)
                desktop = os.path.join(tmp, "autostart", "nexus-pulse.desktop")
                self.assertTrue(os.path.isfile(desktop))
                content = pathlib.Path(desktop).read_text(encoding="utf-8")
                self.assertIn("[Desktop Entry]", content)
                self.assertIn("Exec=", content)
                self.assertIn("NexusPulse.pyw", content)
                self.assertIn("Terminal=false", content)
                dummy.current_config["start_with_windows"] = False
                module.NexusPreview._apply_autostart(dummy)
                self.assertFalse(os.path.exists(desktop))

    def test_open_log_folder_uses_xdg_open(self):
        module = self.module
        import types
        with tempfile.TemporaryDirectory(prefix="nexus-logdir-") as tmp:
            dummy = types.SimpleNamespace()
            with mock.patch.object(module, "LOCAL_DATA_DIR", tmp), \
                    mock.patch.object(module.subprocess, "Popen") as popen:
                module.NexusPreview._open_log_folder(dummy)
            self.assertTrue(os.path.isdir(tmp))
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0], ["xdg-open", tmp])

    def test_linux_update_helper_applies_allowed_zip(self):
        module = self.module
        with tempfile.TemporaryDirectory(prefix="nexus-update-helper-") as tmp:
            app_dir = os.path.join(tmp, "app")
            os.makedirs(app_dir)
            _write(os.path.join(app_dir, "NexusPulse.pyw"), "old-app")
            _write(os.path.join(app_dir, "nexus_sensor_engine.py"), "old-engine")
            _write(os.path.join(app_dir, "nexus_config.json"), '{"keep": true}')
            helper = os.path.join(tmp, "apply-update.py")
            _write(helper, module._UPDATE_HELPER_PY)
            import zipfile
            archive_path = os.path.join(tmp, "update.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("NexusPulse.pyw", "new-app")
                archive.writestr("nexus_sensor_engine.py", "new-engine")
                archive.writestr("nexus_linux_sensors.py", "new-provider")
            marker = os.path.join(tmp, "relaunched.txt")
            relaunch_script = os.path.join(tmp, "relaunch.py")
            _write(relaunch_script,
                   "import pathlib\npathlib.Path(%r).write_text('ok')\n" % marker)
            digest = module._file_sha256(archive_path)
            log_dir = os.path.join(tmp, "logs")
            import subprocess
            completed = subprocess.run(
                [sys.executable, helper, archive_path, app_dir, sys.executable,
                 relaunch_script, digest, log_dir, "0"],
                capture_output=True, text=True, timeout=20)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(pathlib.Path(app_dir, "NexusPulse.pyw").read_text(),
                             "new-app")
            self.assertEqual(pathlib.Path(app_dir, "nexus_sensor_engine.py").read_text(),
                             "new-engine")
            self.assertEqual(pathlib.Path(app_dir, "nexus_config.json").read_text(),
                             '{"keep": true}')
            self.assertTrue(any(name.startswith("backup-update-")
                                for name in os.listdir(app_dir)))
            import time
            deadline = time.time() + 5
            while not os.path.isfile(marker) and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(os.path.isfile(marker))

            # Wrong hash must be rejected without touching files.
            failed = subprocess.run(
                [sys.executable, helper, archive_path, app_dir, sys.executable,
                 relaunch_script, "0" * 64, log_dir, "0"],
                capture_output=True, text=True, timeout=20)
            self.assertEqual(failed.returncode, 2)

    def test_update_allowed_files_accepts_linux_provider(self):
        module = self.module
        with tempfile.TemporaryDirectory(prefix="nexus-update-zip-") as tmp:
            import zipfile
            path = os.path.join(tmp, "update.zip")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("NexusPulse.pyw", "# app")
                archive.writestr("nexus_sensor_engine.py", "# engine")
                archive.writestr("nexus_linux_sensors.py", "# linux")
            names = module._validate_update_zip(path)
        self.assertIn("nexus_linux_sensors.py", names)


if __name__ == "__main__":
    unittest.main()
