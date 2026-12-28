"""Nexus Pulse - native Linux sensor provider backed by sysfs and procfs.

The provider mirrors the normalized contract used by the LibreHardwareMonitor
providers (``SensorReading``/``HardwareDevice``) and reuses the engine's own
plausibility rules and metadata conventions, so the dashboard does not need a
second interpretation layer.  Every path is injectable to keep tests isolated
from the host machine, and external helpers (``lspci``/``smartctl``) are
strictly optional: when they are missing or denied the provider simply carries
on with the information available in sysfs.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import shlex
import time
from typing import Any, Callable, Iterable

from nexus_sensor_engine import (
    EMPTY_HEADER_NOTE,
    HardwareDevice,
    SensorReading,
    SensorState,
    _lhm_value_state,
    _sanity_warning,
    _sensor_slug,
    _zero_fan_note,
    _zero_power_note,
)


_FAN_CHIP_RE = re.compile(
    r"^(?:nct6775|nct6776|nct6779|nct679\d|it8\d{3}|it87\d*|f718\w+|"
    r"w836\w+|w837\w+|adt7\d+|lm7\d+|smsc\w*|sch\w+|asus\w*)$",
    re.IGNORECASE,
)
_CPU_TEMP_CHIPS = {"k10temp", "coretemp", "zenpower", "k8temp"}
_DIMM_CHIP_NAMES = {"jc42", "spd5118"}
_GPU_TEMP_CHIP_NAMES = {"amdgpu", "radeon", "nouveau", "i915", "xe"}
_BOARD_CHIP_LABELS = {
    "nct6798": "Nuvoton NCT6798D",
    "nct6797": "Nuvoton NCT6797D",
    "nct6796": "Nuvoton NCT6796D",
    "nct6795": "Nuvoton NCT6795D",
    "nct6793": "Nuvoton NCT6793D",
    "nct6792": "Nuvoton NCT6792D",
    "nct6791": "Nuvoton NCT6791D",
    "nct6779": "Nuvoton NCT6779D",
    "nct6776": "Nuvoton NCT6776F",
    "nct6775": "Nuvoton NCT6775F",
}
_GPU_VENDOR_TYPES = {
    0x1002: ("GpuAmd", "AMD GPU"),
    0x10DE: ("GpuNvidia", "NVIDIA GPU"),
    0x8086: ("GpuIntel", "Intel GPU"),
}
_VIRTUAL_NET_PREFIXES = (
    "veth", "docker", "br-", "virbr", "tun", "tap", "wg", "zt",
    "tailscale", "dummy", "ifb", "cni", "flannel", "cali", "kube",
)
_VIRTUAL_NET_EXACT = {
    "lo", "sit0", "ip6tnl0", "gre0", "gretap0", "erspan0", "ip6gre0",
}
_SKIP_BLOCK_PREFIXES = ("loop", "ram", "zram", "sr", "dm-", "md", "nbd", "fd", "mtdblock")
_STORAGE_DEVICE_RE = re.compile(
    r"^(?:sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$"
)
_PCI_SLOT_RE = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")
_HEX_RE = re.compile(r"^-?0x[0-9a-fA-F]+$")


def _natural_key(value: Any) -> list[Any]:
    return [int(part) if part.isdigit() else str(part).casefold()
            for part in re.split(r"(\d+)", str(value or ""))]


def _clean_number(value: Any) -> float | None:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_fslug(value: Any) -> str:
    return _sensor_slug(value)


class _CollectionContext:
    """Per-poll builder keeping device ids, sensor ids and counts consistent."""

    def __init__(self, provider: "LinuxSysfsSensorProvider", timestamp: float) -> None:
        self.provider = provider
        self.timestamp = timestamp
        self.readings: list[SensorReading] = []
        self.devices: dict[str, dict[str, Any]] = {}
        self.counts: dict[str, int] = {}
        self.used_ids: set[str] = set()

    def register(
        self,
        name: str,
        hardware_type: str,
        identifier: str,
        *,
        parent_device_id: str | None = None,
        related_device_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        device_id = f"linux.device.{_safe_fslug(hardware_type)}.{_safe_fslug(identifier)}"
        base = device_id
        suffix = 2
        while device_id in self.devices and self.devices[device_id]["identifier"] != identifier:
            device_id = f"{base}_{suffix}"
            suffix += 1
        self.devices[device_id] = {
            "device_id": device_id,
            "name": name or hardware_type or "Device",
            "hardware_type": hardware_type or "Unknown",
            "identifier": identifier or name or hardware_type or "device",
            "parent_device_id": parent_device_id,
            "related_device_id": related_device_id,
            "metadata": dict(metadata or {}),
        }
        self.counts.setdefault(device_id, 0)
        return device_id

    def add(
        self,
        device_id: str,
        sensor_identifier: str,
        short_name: str,
        value: float | None,
        unit: str,
        sensor_type: str,
        *,
        extra_metadata: dict[str, Any] | None = None,
    ) -> SensorReading | None:
        device = self.devices.get(device_id)
        if device is None:
            return None
        short_name = str(short_name or sensor_type or "Sensor").strip() or "Sensor"
        numeric = _clean_number(value)
        if numeric is None:
            return None
        hw_type = device["hardware_type"]
        hw_name = device["name"]
        identifier = device["identifier"]
        logical_id = device.get("related_device_id") or device_id

        state, validation_warning = _lhm_value_state(
            sensor_type, numeric, sensor_name=short_name, hardware_type=hw_type
        )
        metadata: dict[str, Any] = {
            "hardware_name": hw_name,
            "hardware_type": hw_type,
            "hardware_identifier": identifier,
            "hardware_device_id": device_id,
            "logical_device_id": logical_id,
            "sensor_type": sensor_type,
            "sensor_identifier": sensor_identifier,
            "source": "linux-sysfs",
        }
        if extra_metadata:
            metadata.update(extra_metadata)
        if _zero_power_note(sensor_type, numeric, hw_type):
            metadata["validation_code"] = "zero_power_reading"
        sanity = _sanity_warning(sensor_type, short_name, numeric, hw_type)
        if sanity:
            metadata["validation_code"] = sanity[0]
        elif state == SensorState.SUSPECT:
            metadata.setdefault("validation_code", "value_out_of_bounds")
        if _zero_fan_note(sensor_type, numeric, hw_type):
            metadata[EMPTY_HEADER_NOTE] = True
        if validation_warning:
            metadata["validation_warning"] = validation_warning

        base_id = (
            f"linux.{_safe_fslug(hw_type)}.{_safe_fslug(identifier)}."
            f"{_safe_fslug(sensor_identifier)}"
        )
        sensor_id = base_id
        suffix = 2
        while sensor_id in self.used_ids:
            sensor_id = f"{base_id}_{suffix}"
            suffix += 1
        self.used_ids.add(sensor_id)

        reading = SensorReading(
            sensor_id=sensor_id,
            name=f"{hw_name} — {short_name}",
            value=numeric,
            unit=unit,
            source="LinuxSysfs",
            available=state == SensorState.AVAILABLE,
            timestamp=self.timestamp,
            device_id=identifier,
            metadata=metadata,
            status=state,
        )
        self.readings.append(reading)
        self.counts[device_id] = self.counts.get(device_id, 0) + 1
        return reading

    def hardware(self) -> list[HardwareDevice]:
        result: list[HardwareDevice] = []
        for device_id, info in self.devices.items():
            result.append(HardwareDevice(
                device_id=device_id,
                name=info["name"],
                hardware_type=info["hardware_type"],
                identifier=info["identifier"],
                source="LinuxSysfs",
                parent_device_id=info.get("parent_device_id"),
                related_device_id=info.get("related_device_id"),
                sensor_count=self.counts.get(device_id, 0),
                metadata=info.get("metadata") or {},
            ))
        return result


class LinuxSysfsSensorProvider:
    """``SensorProvider`` implementation for Linux sysfs/procfs."""

    provider_id = "linux_sysfs"
    priority = 20

    def __init__(
        self,
        *,
        sysfs_root: str | os.PathLike[str] = "/sys",
        proc_root: str | os.PathLike[str] = "/proc",
        clock: Callable[[], float] | None = None,
        command_runner: Callable[..., Any] | None = None,
        smartctl_retry_seconds: float = 300.0,
    ) -> None:
        self.sysfs_root = os.path.abspath(os.fspath(sysfs_root))
        self.proc_root = os.path.abspath(os.fspath(proc_root))
        self._clock = clock or time.time
        self._runner = command_runner
        self._smartctl_retry = max(1.0, float(smartctl_retry_seconds or 300.0))

        self._initialized = False
        self._closed = False
        self._last_readings: list[SensorReading] = []
        self._last_hardware: list[HardwareDevice] = []
        self._last_success: float | None = None
        self._last_error: str | None = None
        self._diagnostics: list[str] = []

        self._discovered: dict[str, Any] = {}
        self._cpu_stats: dict[str, Any] = {"time": None, "counters": {}}
        self._rapl_stats: dict[str, Any] = {"time": None, "energies": {}}
        self._net_stats: dict[str, dict[str, Any]] = {}
        self._disk_stats: dict[str, dict[str, Any]] = {}
        self._smart_cache: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ public
    def initialize(self) -> None:
        self._closed = False
        self._initialized = True
        try:
            self._discovered = self._discover()
            self._diagnostics = list(self._discovered.get("diagnostics") or [])
        except Exception as exc:  # discovery must never block the engine
            self._discovered = {}
            self._last_error = f"Descoberta Linux falhou: {type(exc).__name__}: {exc}"
            self._diagnostics.append(self._last_error[:300])

    def read(self) -> Iterable[SensorReading]:
        if self._closed:
            return []
        if not self._initialized:
            self.initialize()
        timestamp = _clean_number(self._clock())
        if timestamp is None:
            timestamp = time.time()
        ctx = _CollectionContext(self, timestamp)
        try:
            self._collect_cpu(ctx, timestamp)
            self._collect_memory(ctx, timestamp)
            self._collect_gpus(ctx, timestamp)
            self._collect_storage(ctx, timestamp)
            self._collect_network(ctx, timestamp)
            self._collect_board(ctx, timestamp)
        except Exception as exc:
            self._last_error = f"Leitura Linux falhou: {type(exc).__name__}: {exc}"
            self._diagnostics.append(self._last_error[:300])
        self._last_readings = list(ctx.readings)
        self._last_hardware = ctx.hardware()
        if ctx.readings:
            self._last_success = timestamp
            self._last_error = None
        elif self._last_error is None:
            self._last_error = "Nenhum sensor Linux disponível."
        return list(self._last_readings)

    def hardware_inventory(self) -> list[HardwareDevice]:
        return list(self._last_hardware)

    def health(self) -> dict[str, Any]:
        return {
            "available": bool(self._last_readings),
            "last_success": self._last_success,
            "last_error": self._last_error,
            "diagnostics": tuple(self._diagnostics[-20:]),
            "hardware_count": len(self._last_hardware),
            "sensor_count": len(self._last_readings),
            "transport": "sysfs",
        }

    def diagnostics(self) -> tuple[str, ...]:
        return tuple(self._diagnostics[-20:])

    def close(self) -> None:
        self._closed = True

    # ------------------------------------------------------------- io helpers
    def _path(self, root: str, *parts: str) -> str:
        return os.path.join(root, *parts)

    def _sys(self, *parts: str) -> str:
        return os.path.join(self.sysfs_root, *parts)

    def _proc(self, *parts: str) -> str:
        return os.path.join(self.proc_root, *parts)

    def _read_text(self, path: str) -> str | None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                return handle.read().strip()
        except (OSError, ValueError):
            return None

    def _read_float(self, path: str) -> float | None:
        text = self._read_text(path)
        if text is None or text == "":
            return None
        token = text.split()[0]
        try:
            if _HEX_RE.match(token):
                return float(int(token, 16))
            return _clean_number(token)
        except ValueError:
            return None

    def _read_int(self, path: str) -> int | None:
        value = self._read_float(path)
        if value is None:
            return None
        return int(value)

    def _run(self, command: list[str], timeout: float) -> str | None:
        runner = self._runner
        if runner is None:
            try:
                import subprocess
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    check=False,
                )
                if result.returncode != 0 and not (result.stdout or "").strip():
                    return None
                return result.stdout or ""
            except Exception:
                return None
        try:
            try:
                output = runner(command, timeout)
            except TypeError:
                output = runner(command)
        except Exception:
            return None
        if output is None:
            return None
        if isinstance(output, bytes):
            return output.decode("utf-8", "replace")
        return str(output)

    # -------------------------------------------------------------- discovery
    def _discover(self) -> dict[str, Any]:
        diagnostics: list[str] = []
        if not os.path.isdir(self.sysfs_root):
            diagnostics.append(f"sysfs ausente: {self.sysfs_root}")
        if not os.path.isdir(self.proc_root):
            diagnostics.append(f"procfs ausente: {self.proc_root}")

        hwmons = self._discover_hwmons()
        cpuinfo = self._parse_cpuinfo()
        cpu = self._discover_cpu(cpuinfo)
        memory = self._discover_memory_dimm(hwmons)
        gpus = self._discover_gpus()
        storage = self._discover_storage()
        network = self._discover_network()
        board = self._discover_board(hwmons)

        # Board chips are consumed by the board collector; avoid them leaking
        # into CPU/memory collectors when chips share generic hwmon names.
        board_paths = {entry["path"] for entry in board.get("chips", [])}
        cpu["hwmons"] = [entry for entry in hwmons
                         if entry["name"].strip().casefold() in _CPU_TEMP_CHIPS]
        memory["hwmons"] = [entry for entry in hwmons
                            if entry["name"].strip().casefold() in _DIMM_CHIP_NAMES]
        diagnostics.extend(board.pop("diagnostics", []))

        return {
            "hwmons": hwmons,
            "cpu": cpu,
            "memory": memory,
            "gpus": gpus,
            "storage": storage,
            "network": network,
            "board": board,
            "board_hwmon_paths": board_paths,
            "diagnostics": diagnostics,
        }

    def _discover_hwmons(self) -> list[dict[str, Any]]:
        base = self._sys("class", "hwmon")
        if not os.path.isdir(base):
            return []
        entries: list[dict[str, Any]] = []
        try:
            names = os.listdir(base)
        except OSError:
            return []
        for entry in sorted(names, key=_natural_key):
            if not entry.startswith("hwmon"):
                continue
            path = os.path.join(base, entry)
            name = self._read_text(os.path.join(path, "name"))
            if not name:
                continue
            try:
                real = os.path.realpath(path)
            except OSError:
                real = path
            entries.append({"path": path, "real": real, "name": name})
        return entries

    def _parse_cpuinfo(self) -> dict[str, Any]:
        text = self._read_text(self._proc("cpuinfo")) or ""
        model = ""
        mhz: dict[int, float] = {}
        processor_count = 0
        blocks = re.split(r"\n\s*\n", text)
        for block in blocks:
            current_proc: int | None = None
            for line in block.splitlines():
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                key = key.strip().casefold()
                value = value.strip()
                if key == "processor":
                    try:
                        current_proc = int(value)
                        processor_count = max(processor_count, current_proc + 1)
                    except ValueError:
                        current_proc = None
                elif key == "model name" and value and not model:
                    model = value
                elif key in ("cpu mhz", "clock") and value and current_proc is not None:
                    match = re.search(r"[-+]?\d+(?:\.\d+)?", value)
                    if match:
                        try:
                            mhz[current_proc] = float(match.group(0))
                        except ValueError:
                            pass
        return {"model": model, "mhz": mhz, "count": processor_count}

    def _expand_cpu_list(self, value: str) -> list[int]:
        cpus: set[int] = set()
        for part in str(value or "").strip().split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                start_text, _, end_text = part.partition("-")
                try:
                    start, end = int(start_text), int(end_text)
                except ValueError:
                    continue
                if start <= end and end - start <= 4096:
                    cpus.update(range(start, end + 1))
            else:
                try:
                    cpus.add(int(part))
                except ValueError:
                    pass
        return sorted(cpus)

    def _discover_cpu(self, cpuinfo: dict[str, Any]) -> dict[str, Any]:
        base = self._sys("devices", "system", "cpu")
        cpu_dirs: dict[int, str] = {}
        if os.path.isdir(base):
            try:
                for entry in os.listdir(base):
                    match = re.match(r"^cpu(\d+)$", entry)
                    if not match:
                        continue
                    path = os.path.join(base, entry)
                    if os.path.isdir(path):
                        cpu_dirs[int(match.group(1))] = path
            except OSError:
                pass

        groups: dict[Any, list[int]] = {}
        fallback: dict[Any, list[int]] = {}
        for cpu_num in sorted(cpu_dirs):
            path = cpu_dirs[cpu_num]
            pkg = self._read_text(os.path.join(path, "topology", "physical_package_id"))
            core = self._read_text(os.path.join(path, "topology", "core_id"))
            siblings = self._read_text(os.path.join(path, "topology", "thread_siblings_list"))
            if siblings:
                key: Any = ("siblings", siblings)
            elif pkg is not None and core is not None:
                key = ("pkg_core", pkg, core)
            else:
                key = ("cpu", cpu_num)
            groups.setdefault(key, []).append(cpu_num)
            fallback[key] = list(groups[key])

        if not groups and cpuinfo.get("count"):
            for cpu_num in range(int(cpuinfo["count"])):
                groups[("cpu", cpu_num)] = [cpu_num]

        ordered_groups = sorted(groups.values(), key=lambda items: min(items))
        cores: list[dict[str, Any]] = []
        for index, logical in enumerate(ordered_groups, start=1):
            logical = sorted(logical)
            threads = {cpu_num: thread_index
                       for thread_index, cpu_num in enumerate(logical, start=1)}
            cores.append({
                "number": index,
                "cpus": logical,
                "threads": threads,
            })

        model = str(cpuinfo.get("model") or "").strip() or "CPU"
        return {
            "model": model,
            "cores": cores,
            "cpu_dirs": cpu_dirs,
            "cpuinfo": cpuinfo,
            "hwmons": [],
            "siblings": {cpu_num: sorted(items) for items in groups.values()
                         for cpu_num in items},
        }

    def _discover_memory_dimm(self, hwmons: list[dict[str, Any]]) -> dict[str, Any]:
        dimms = [entry for entry in hwmons
                 if entry["name"].strip().casefold() in _DIMM_CHIP_NAMES]
        dimms.sort(key=lambda entry: _natural_key(entry.get("real") or entry["path"]))
        return {"hwmons": dimms}

    def _lspci_model(self, slot: str) -> str:
        if not slot:
            return ""
        output = self._run(["lspci", "-s", slot, "-mm"], 2.0)
        if not output:
            return ""
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                tokens = shlex.split(line)
            except ValueError:
                tokens = line.split()
            if len(tokens) >= 4:
                model = tokens[3].strip()
                if model and model.casefold() not in {"device", "gpu"}:
                    return model
            break
        return ""

    def _discover_gpus(self) -> list[dict[str, Any]]:
        base = self._sys("class", "drm")
        if not os.path.isdir(base):
            return []
        gpus: list[dict[str, Any]] = []
        seen_real: set[str] = set()
        try:
            entries = sorted(os.listdir(base), key=_natural_key)
        except OSError:
            return []
        for entry in entries:
            if not re.match(r"^card\d+$", entry):
                continue
            card_path = os.path.join(base, entry)
            device_path = os.path.join(card_path, "device")
            if not os.path.exists(device_path):
                continue
            try:
                real_device = os.path.realpath(device_path)
            except OSError:
                real_device = device_path
            dedupe_key = real_device or device_path
            if dedupe_key in seen_real:
                continue
            seen_real.add(dedupe_key)

            vendor_num = self._read_int(os.path.join(device_path, "vendor"))
            if vendor_num is None:
                vendor_num = self._read_int(os.path.join(real_device, "vendor"))
            vendor_num = int(vendor_num or 0)
            hw_type, fallback_label = _GPU_VENDOR_TYPES.get(
                vendor_num, ("Gpu", "GPU")
            )

            slot = ""
            uevent = self._read_text(os.path.join(device_path, "uevent")) or ""
            for line in uevent.splitlines():
                if line.startswith("PCI_SLOT_NAME="):
                    slot = line.split("=", 1)[1].strip()
                    break
            if not slot:
                candidate = os.path.basename(real_device.rstrip(os.sep))
                if _PCI_SLOT_RE.match(candidate):
                    slot = candidate
                else:
                    candidate2 = os.path.basename(device_path.rstrip(os.sep))
                    if _PCI_SLOT_RE.match(candidate2):
                        slot = candidate2

            model = (self._read_text(os.path.join(device_path, "model"))
                     or self._read_text(os.path.join(real_device, "model"))
                     or "").strip()
            if not model and slot:
                model = self._lspci_model(slot)
            if not model:
                model = fallback_label
                if slot:
                    model = f"{fallback_label} ({slot})"

            identifier = f"/gpu/{slot}" if slot else f"/gpu/{entry}"
            hwmon_dirs = self._hwmon_dirs_for_device(device_path, real_device)
            gpus.append({
                "card": entry,
                "path": card_path,
                "device_path": device_path,
                "real_device": real_device,
                "slot": slot,
                "vendor": vendor_num,
                "hardware_type": hw_type,
                "name": model,
                "identifier": identifier,
                "hwmons": hwmon_dirs,
            })
        return gpus

    def _hwmon_dirs_for_device(
        self, device_path: str, real_device: str | None = None
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        candidate_dirs: list[str] = []
        for base in (device_path, real_device):
            if not base:
                continue
            hwmon_root = os.path.join(base, "hwmon")
            if os.path.isdir(hwmon_root):
                try:
                    for entry in sorted(os.listdir(hwmon_root), key=_natural_key):
                        candidate_dirs.append(os.path.join(hwmon_root, entry))
                except OSError:
                    pass
        # Fallback: global hwmon entries whose device symlink resolves under
        # the physical device (covers sysfs layouts without a device/hwmon dir).
        target = os.path.realpath(real_device or device_path)
        for entry in self._discovered_hwmons_cache():
            real = entry.get("real") or entry.get("path") or ""
            if target and (real == target or real.startswith(target + os.sep)):
                candidate_dirs.append(entry["path"])
        for path in candidate_dirs:
            key = os.path.realpath(path) if os.path.exists(path) else path
            if key in seen:
                continue
            seen.add(key)
            name = self._read_text(os.path.join(path, "name")) or ""
            found.append({"path": path, "real": key, "name": name})
        return found

    def _discovered_hwmons_cache(self) -> list[dict[str, Any]]:
        cache = getattr(self, "_hwmon_cache", None)
        if cache is None:
            cache = self._discover_hwmons()
            self._hwmon_cache = cache
        return cache

    def _discover_storage(self) -> list[dict[str, Any]]:
        base = self._sys("class", "block")
        if not os.path.isdir(base):
            base = self._sys("block")
        if not os.path.isdir(base):
            return []
        try:
            entries = sorted(os.listdir(base), key=_natural_key)
        except OSError:
            return []
        disks: list[dict[str, Any]] = []
        for entry in entries:
            if entry.startswith(_SKIP_BLOCK_PREFIXES):
                continue
            path = os.path.join(base, entry)
            device_path = os.path.join(path, "device")
            if os.path.exists(os.path.join(path, "partition")):
                continue
            if not os.path.exists(device_path) and not _STORAGE_DEVICE_RE.match(entry):
                continue
            if not os.path.exists(device_path) and not os.path.exists(os.path.join(path, "stat")):
                continue
            model = (self._read_text(os.path.join(device_path, "model")) or "").strip()
            if not model:
                model = (self._read_text(os.path.join(path, "device", "model")) or "").strip()
            if not model:
                model = f"Disk {entry}"
            try:
                real_device = os.path.realpath(device_path)
            except OSError:
                real_device = device_path
            hwmons = self._hwmon_dirs_for_device(device_path, real_device)
            disks.append({
                "name": entry,
                "path": path,
                "base": base,
                "device_path": device_path,
                "real_device": real_device,
                "model": model,
                "identifier": f"/disk/{entry}",
                "hwmons": hwmons,
            })
        return disks

    def _is_virtual_iface(self, name: str) -> bool:
        low = str(name or "").strip().casefold()
        if not low or low in _VIRTUAL_NET_EXACT:
            return True
        return any(low.startswith(prefix) for prefix in _VIRTUAL_NET_PREFIXES)

    def _discover_network(self) -> list[dict[str, Any]]:
        base = self._sys("class", "net")
        if not os.path.isdir(base):
            return []
        try:
            entries = sorted(os.listdir(base), key=_natural_key)
        except OSError:
            return []
        interfaces: list[dict[str, Any]] = []
        for iface in entries:
            if self._is_virtual_iface(iface):
                continue
            path = os.path.join(base, iface)
            if not os.path.isdir(path):
                continue
            interfaces.append({
                "name": iface,
                "path": path,
                "identifier": f"/network/{iface}",
            })
        return interfaces

    def _discover_board(self, hwmons: list[dict[str, Any]]) -> dict[str, Any]:
        dmi_root = self._sys("class", "dmi", "id")
        board_vendor = self._read_text(os.path.join(dmi_root, "board_vendor")) or ""
        board_name = self._read_text(os.path.join(dmi_root, "board_name")) or ""
        product_name = self._read_text(os.path.join(dmi_root, "product_name")) or ""
        if board_vendor and board_name:
            board_label = f"{board_vendor} {board_name}".strip()
        elif board_name:
            board_label = board_name
        elif product_name:
            board_label = product_name
        else:
            board_label = "Motherboard"
        has_dmi = any(
            self._read_text(os.path.join(dmi_root, name))
            for name in ("board_vendor", "board_name", "product_name", "sys_vendor")
        )
        chips = []
        for entry in hwmons:
            name = entry.get("name", "").strip()
            if not name or not _FAN_CHIP_RE.match(name):
                continue
            chips.append(entry)
        chips.sort(key=lambda entry: _natural_key(entry["path"]))
        diagnostics: list[str] = []
        return {
            "name": board_label,
            "has_dmi": bool(has_dmi),
            "chips": chips,
            "diagnostics": diagnostics,
        }

    def _board_chip_label(self, chip_name: str) -> str:
        key = str(chip_name or "").strip().casefold()
        if key in _BOARD_CHIP_LABELS:
            return _BOARD_CHIP_LABELS[key]
        return str(chip_name or "").strip() or "SuperIO"

    # --------------------------------------------------------------- collectors
    def _collect_cpu(self, ctx: _CollectionContext, timestamp: float) -> None:
        info = self._discovered.get("cpu") or {}
        if not info:
            return
        model = info.get("model") or "CPU"
        hw_id = ctx.register(model, "Cpu", "/cpu/0")

        # CPU package temperatures from k10temp/coretemp/zenpower.
        for hwmon in info.get("hwmons") or []:
            self._add_hwmon_temperatures(
                ctx, hw_id, hwmon,
                prefix=f"temperature/{_safe_fslug(hwmon['name'])}",
                short_namer=lambda label, index, _chip: (
                    label if label else f"Temperature #{index}"
                ),
            )

        # Physical core clocks (scaling_cur_freq in kHz; proc cpu MHz fallback).
        cpu_dirs = info.get("cpu_dirs") or {}
        cpuinfo_mhz = (info.get("cpuinfo") or {}).get("mhz") or {}
        for core in info.get("cores") or []:
            freqs: list[float] = []
            for cpu_num in core.get("cpus") or []:
                cpu_dir = cpu_dirs.get(cpu_num)
                mhz_value: float | None = None
                if cpu_dir:
                    for rel in ("cpufreq/scaling_cur_freq",
                                "cpufreq/cpuinfo_cur_freq"):
                        raw = self._read_float(os.path.join(cpu_dir, rel))
                        if raw is not None and raw > 0:
                            mhz_value = raw / 1000.0
                            break
                if mhz_value is None:
                    fallback = _clean_number(cpuinfo_mhz.get(cpu_num))
                    if fallback is not None and fallback > 0:
                        mhz_value = fallback
                if mhz_value is not None and mhz_value > 0:
                    freqs.append(mhz_value)
            if freqs:
                ctx.add(
                    hw_id,
                    f"clock/core_{core['number']}",
                    f"Core #{core['number']}",
                    round(sum(freqs) / len(freqs), 1),
                    "MHz",
                    "Clock",
                )

        # Logical processor loads from /proc/stat deltas.
        current = self._read_proc_stat()
        previous = self._cpu_stats.get("counters") or {}
        if current:
            if previous:
                for core in info.get("cores") or []:
                    for cpu_num in core.get("cpus") or []:
                        cur = current.get(cpu_num)
                        prev = previous.get(cpu_num)
                        if cur is None:
                            continue
                        thread_num = (core.get("threads") or {}).get(cpu_num, 1)
                        if prev is None:
                            usage = 0.0
                        else:
                            delta_total = cur[0] - prev[0]
                            delta_idle = cur[1] - prev[1]
                            if delta_total > 0:
                                usage = _clamp(
                                    (delta_total - delta_idle) * 100.0 / delta_total,
                                    0.0, 100.0,
                                )
                            else:
                                usage = 0.0
                        ctx.add(
                            hw_id,
                            f"load/cpu_{cpu_num}",
                            f"CPU Core #{core['number']} Thread #{thread_num}",
                            round(usage, 1),
                            "%",
                            "Load",
                        )
            self._cpu_stats = {"time": timestamp, "counters": current}

        # RAPL package power (optional; permission denied is tolerated).
        self._collect_cpu_power(ctx, hw_id, timestamp)

    def _read_proc_stat(self) -> dict[int, tuple[float, float]]:
        text = self._read_text(self._proc("stat"))
        if not text:
            return {}
        result: dict[int, tuple[float, float]] = {}
        for line in text.splitlines():
            match = re.match(r"^cpu(\d+)\s+(.+)$", line.strip())
            if not match:
                continue
            try:
                fields = [float(value) for value in match.group(2).split()[:8]]
            except ValueError:
                continue
            if len(fields) < 4:
                continue
            # user nice system idle iowait irq softirq steal
            user = fields[0] if len(fields) > 0 else 0.0
            nice = fields[1] if len(fields) > 1 else 0.0
            system = fields[2] if len(fields) > 2 else 0.0
            idle = fields[3] if len(fields) > 3 else 0.0
            iowait = fields[4] if len(fields) > 4 else 0.0
            irq = fields[5] if len(fields) > 5 else 0.0
            softirq = fields[6] if len(fields) > 6 else 0.0
            steal = fields[7] if len(fields) > 7 else 0.0
            total = user + nice + system + idle + iowait + irq + softirq + steal
            idle_total = idle + iowait
            result[int(match.group(1))] = (total, idle_total)
        return result

    def _rapl_zones(self) -> list[dict[str, Any]]:
        cache = self._discovered.get("_rapl_zones")
        if cache is not None:
            return cache
        zones: list[dict[str, Any]] = []
        base = self._sys("class", "powercap")
        if not os.path.isdir(base):
            self._discovered["_rapl_zones"] = zones
            return zones
        seen_dirs: set[str] = {os.path.realpath(base)}
        seen_energy: set[str] = set()

        def visit(path: str, depth: int) -> None:
            if depth > 2:
                return
            real_path = os.path.realpath(path)
            if real_path in seen_dirs:
                return
            seen_dirs.add(real_path)
            entry = os.path.basename(path.rstrip(os.sep))
            energy_path = os.path.join(path, "energy_uj")
            if os.path.isfile(energy_path):
                # Subzonas têm mais de um ":" (ex.: intel-rapl:0:0); só as
                # zonas de topo (package) são usadas para evitar duplicar.
                if entry.count(":") > 1:
                    return
                energy_real = os.path.realpath(energy_path)
                if energy_real in seen_energy:
                    return
                seen_energy.add(energy_real)
                name = self._read_text(os.path.join(path, "name")) or entry
                label = name.casefold()
                if "package" in label or entry.count(":") == 1:
                    zones.append({
                        "path": path,
                        "name": name,
                        "label": label,
                        "energy_path": energy_path,
                        "max_path": os.path.join(path, "max_energy_range_uj"),
                    })
                return
            if depth >= 2:
                return
            try:
                children = sorted(os.listdir(path), key=_natural_key)
            except OSError:
                return
            for child in children:
                if child in {"subsystem", "device", "power"}:
                    continue
                child_path = os.path.join(path, child)
                if os.path.isdir(child_path):
                    visit(child_path, depth + 1)

        try:
            names = sorted(os.listdir(base), key=_natural_key)
        except OSError:
            names = []
        for entry in names:
            path = os.path.join(base, entry)
            if os.path.isdir(path):
                visit(path, 0)
        self._discovered["_rapl_zones"] = zones
        return zones

    def _collect_cpu_power(
        self, ctx: _CollectionContext, hw_id: str, timestamp: float
    ) -> None:
        zones = self._rapl_zones()
        if not zones:
            return
        energies: dict[str, float] = {}
        max_ranges: dict[str, float] = {}
        for zone in zones:
            value = self._read_float(zone["energy_path"])
            if value is None:
                continue
            energies[zone["path"]] = value
            max_range = self._read_float(zone["max_path"])
            if max_range is not None and max_range > 0:
                max_ranges[zone["path"]] = max_range
        previous_time = self._rapl_stats.get("time")
        previous = self._rapl_stats.get("energies") or {}
        if energies and previous_time is not None and previous and timestamp > previous_time:
            dt = timestamp - previous_time
            if dt > 0:
                total_joules = 0.0
                any_delta = False
                for path, energy in energies.items():
                    old = previous.get(path)
                    if old is None:
                        continue
                    delta = energy - old
                    if delta < 0:
                        max_range = max_ranges.get(path)
                        if max_range:
                            delta += max_range
                        else:
                            continue
                    total_joules += max(0.0, delta)
                    any_delta = True
                if any_delta:
                    watts = total_joules / 1_000_000.0 / dt
                    ctx.add(
                        hw_id,
                        "power/cpu_package",
                        "CPU Package",
                        round(watts, 2),
                        "W",
                        "Power",
                    )
        self._rapl_stats = {"time": timestamp, "energies": energies}

    def _add_hwmon_temperatures(
        self,
        ctx: _CollectionContext,
        hw_id: str,
        hwmon: dict[str, Any],
        *,
        prefix: str,
        short_namer: Callable[[str, int, str], str] | None = None,
    ) -> None:
        path = hwmon.get("path") or ""
        chip = str(hwmon.get("name") or "").strip()
        if not path or not os.path.isdir(path):
            return
        try:
            files = os.listdir(path)
        except OSError:
            return
        inputs: list[tuple[int, str]] = []
        for name in files:
            match = re.match(r"^temp(\d+)_input$", name)
            if match:
                inputs.append((int(match.group(1)), name))
        inputs.sort(key=lambda item: item[0])
        for index, filename in inputs:
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = self._read_text(os.path.join(path, f"temp{index}_label")) or ""
            if short_namer is not None:
                short = short_namer(label, index, chip)
            else:
                short = label or f"Temperature #{index}"
            ctx.add(
                hw_id,
                f"{prefix}/temp{index}",
                short,
                raw / 1000.0,
                "°C",
                "Temperature",
            )

    def _collect_memory(self, ctx: _CollectionContext, timestamp: float) -> None:
        del timestamp
        text = self._read_text(self._proc("meminfo")) or ""
        values: dict[str, float] = {}
        for line in text.splitlines():
            if ":" not in line:
                continue
            key, raw = line.split(":", 1)
            tokens = raw.strip().split()
            if not tokens:
                continue
            numeric = _clean_number(tokens[0])
            if numeric is None:
                continue
            values[key.strip()] = numeric
        total_kb = values.get("MemTotal")
        if total_kb and total_kb > 0:
            available_kb = values.get("MemAvailable")
            if available_kb is None:
                available_kb = ((values.get("MemFree") or 0.0)
                                + (values.get("Buffers") or 0.0)
                                + (values.get("Cached") or 0.0))
            available_kb = max(0.0, min(total_kb, available_kb))
            used_kb = max(0.0, total_kb - available_kb)
            kb_to_gb = 1.0 / (1024.0 ** 2)
            total_gb = total_kb * kb_to_gb
            used_gb = used_kb * kb_to_gb
            available_gb = available_kb * kb_to_gb
            pct = (used_gb * 100.0 / total_gb) if total_gb > 0 else 0.0
            hw_id = ctx.register("Total Memory", "Memory", "/memory/total")
            ctx.add(hw_id, "data/memory_used", "Memory Used",
                    round(used_gb, 2), "GB", "Data")
            ctx.add(hw_id, "data/memory_available", "Memory Available",
                    round(available_gb, 2), "GB", "Data")
            ctx.add(hw_id, "load/memory", "Memory",
                    round(pct, 1), "%", "Load")

        info = self._discovered.get("memory") or {}
        for index, hwmon in enumerate(info.get("hwmons") or [], start=1):
            raw = self._read_float(os.path.join(hwmon["path"], "temp1_input"))
            if raw is None:
                # Some chips expose a different first channel.
                try:
                    candidates = sorted(
                        (name for name in os.listdir(hwmon["path"])
                         if re.match(r"^temp\d+_input$", name)),
                        key=_natural_key,
                    )
                except OSError:
                    candidates = []
                if candidates:
                    raw = self._read_float(os.path.join(hwmon["path"], candidates[0]))
            if raw is None:
                continue
            short = f"DIMM #{index}"
            hw_id = ctx.register(short, "Memory", f"/memory/dimm/{index}")
            ctx.add(hw_id, "temperature/dimm", short,
                    raw / 1000.0, "°C", "Temperature")

    def _collect_gpus(self, ctx: _CollectionContext, timestamp: float) -> None:
        del timestamp
        for gpu in self._discovered.get("gpus") or []:
            hw_id = ctx.register(
                gpu["name"], gpu["hardware_type"], gpu["identifier"]
            )
            device_path = gpu["device_path"]
            real_device = gpu["real_device"]

            busy = self._read_float(os.path.join(device_path, "gpu_busy_percent"))
            if busy is None:
                busy = self._read_float(os.path.join(real_device, "gpu_busy_percent"))
            if busy is not None:
                ctx.add(hw_id, "load/gpu_busy_percent", "GPU Core",
                        _clamp(busy, 0.0, 100.0), "%", "Load")

            used_bytes = self._read_float(
                os.path.join(device_path, "mem_info_vram_used"))
            if used_bytes is None:
                used_bytes = self._read_float(
                    os.path.join(real_device, "mem_info_vram_used"))
            if used_bytes is not None:
                ctx.add(hw_id, "smalldata/vram_used", "GPU Memory Used",
                        round(max(0.0, used_bytes) / (1024.0 ** 2), 2),
                        "MB", "SmallData")
            total_bytes = self._read_float(
                os.path.join(device_path, "mem_info_vram_total"))
            if total_bytes is None:
                total_bytes = self._read_float(
                    os.path.join(real_device, "mem_info_vram_total"))
            if total_bytes is not None:
                ctx.add(hw_id, "smalldata/vram_total", "GPU Memory Total",
                        round(max(0.0, total_bytes) / (1024.0 ** 2), 2),
                        "MB", "SmallData")

            sclk = self._parse_pp_dpm_clock(
                os.path.join(device_path, "pp_dpm_sclk"))
            if sclk is None:
                sclk = self._read_float(
                    os.path.join(device_path, "gt_act_freq_mhz"))
            if sclk is None:
                sclk = self._read_float(
                    os.path.join(device_path, "gt_cur_freq_mhz"))
            if sclk is not None:
                ctx.add(hw_id, "clock/gpu_core", "GPU Core",
                        sclk, "MHz", "Clock")
            mclk = self._parse_pp_dpm_clock(
                os.path.join(device_path, "pp_dpm_mclk"))
            if mclk is not None:
                ctx.add(hw_id, "clock/gpu_memory", "GPU Memory",
                        mclk, "MHz", "Clock")

            for hwmon in gpu.get("hwmons") or []:
                self._collect_gpu_hwmon(ctx, hw_id, hwmon)

    def _parse_pp_dpm_clock(self, path: str) -> float | None:
        text = self._read_text(path)
        if not text:
            return None
        active: float | None = None
        first: float | None = None
        for line in text.splitlines():
            match = re.search(r"(\d+(?:\.\d+)?)\s*mhz", line, re.IGNORECASE)
            if not match:
                continue
            try:
                value = float(match.group(1))
            except ValueError:
                continue
            if first is None:
                first = value
            if "*" in line:
                active = value
                break
        return active if active is not None else first

    def _collect_gpu_hwmon(
        self, ctx: _CollectionContext, hw_id: str, hwmon: dict[str, Any]
    ) -> None:
        path = hwmon.get("path") or ""
        chip = str(hwmon.get("name") or "").strip().casefold()
        if not path or not os.path.isdir(path):
            return
        # A GPU device's own hwmon may include unrelated chips in synthetic
        # fixtures; skip known board/CPU/DIMM chips unless it is a GPU chip.
        if (chip and chip in _CPU_TEMP_CHIPS) or chip in _DIMM_CHIP_NAMES:
            return
        try:
            files = os.listdir(path)
        except OSError:
            return
        temp_inputs: list[tuple[int, str]] = []
        for name in files:
            match = re.match(r"^temp(\d+)_input$", name)
            if match:
                temp_inputs.append((int(match.group(1)), name))
        temp_inputs.sort(key=lambda item: item[0])
        for index, filename in temp_inputs:
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"temp{index}_label")) or "").strip()
            low = label.casefold()
            if "junction" in low or "hot" in low or "hotspot" in low:
                short = "GPU Hot Spot"
            elif "mem" in low or "vram" in low:
                short = "GPU Memory"
            elif "edge" in low or "core" in low or "gpu" in low:
                short = "GPU Core"
            elif index == 1:
                short = "GPU Core"
            elif index == 2:
                short = "GPU Hot Spot"
            elif index == 3:
                short = "GPU Memory"
            else:
                short = f"GPU Temperature #{index}"
            ctx.add(
                hw_id,
                f"temperature/{_safe_fslug(chip or 'gpu')}/temp{index}",
                short,
                raw / 1000.0,
                "°C",
                "Temperature",
            )

        power: float | None = None
        for candidate in ("power1_average", "power1_input"):
            power = self._read_float(os.path.join(path, candidate))
            if power is not None:
                break
        if power is not None:
            ctx.add(hw_id, "power/gpu_package", "GPU Package",
                    round(max(0.0, power) / 1_000_000.0, 2), "W", "Power")

        fan = self._read_float(os.path.join(path, "fan1_input"))
        if fan is not None:
            ctx.add(hw_id, "fan/gpu_fan", "GPU Fan",
                    max(0.0, fan), "RPM", "Fan")

    # --------------------------------------------------------------- storage
    def _mount_points_by_disk(self, disks: list[dict[str, Any]]) -> dict[str, list[str]]:
        mountinfo = self._proc("self", "mountinfo")
        if not os.path.isfile(mountinfo):
            mountinfo = self._proc("mountinfo")
        text = self._read_text(mountinfo) or ""
        if not text:
            return {}
        dev_to_disk: dict[str, str] = {}
        disk_names = [disk["name"] for disk in disks]
        base = self._sys("class", "block")
        if not os.path.isdir(base):
            base = self._sys("block")
        if os.path.isdir(base):
            try:
                entries = os.listdir(base)
            except OSError:
                entries = []
            for entry in entries:
                matched_disk = None
                if entry in disk_names:
                    matched_disk = entry
                else:
                    for disk_name in sorted(disk_names, key=len, reverse=True):
                        if entry.startswith(disk_name):
                            suffix = entry[len(disk_name):]
                            if re.fullmatch(r"p?\d+", suffix or ""):
                                matched_disk = disk_name
                                break
                if not matched_disk:
                    continue
                dev = self._read_text(os.path.join(base, entry, "dev"))
                if dev:
                    dev_to_disk[dev] = matched_disk
        mounts: dict[str, list[str]] = {}
        for line in text.splitlines():
            left, sep, _right = line.partition(" - ")
            if not sep:
                continue
            fields = left.split()
            if len(fields) < 5:
                continue
            dev = fields[2]
            mount_point = self._unescape_mount(fields[4])
            disk_name = dev_to_disk.get(dev)
            if not disk_name:
                continue
            mounts.setdefault(disk_name, []).append(mount_point)
        return mounts

    @staticmethod
    def _unescape_mount(value: str) -> str:
        return re.sub(
            r"\\([0-7]{3})",
            lambda match: chr(int(match.group(1), 8)),
            value,
        )

    def _collect_storage(self, ctx: _CollectionContext, timestamp: float) -> None:
        disks = self._discovered.get("storage") or []
        if not disks:
            return
        try:
            import shutil
        except Exception:  # pragma: no cover
            shutil = None
        mounts = self._mount_points_by_disk(disks)
        for disk in disks:
            hw_id = ctx.register(
                disk["model"], "Storage", disk["identifier"]
            )
            path = disk["path"]
            for hwmon in disk.get("hwmons") or []:
                self._collect_storage_hwmon(ctx, hw_id, hwmon, disk)

            # Space usage for the mounted filesystem belonging to this disk.
            points = mounts.get(disk["name"]) or []
            if points and shutil is not None:
                point = "/" if "/" in points else sorted(points, key=len)[0]
                try:
                    usage = shutil.disk_usage(point)
                except OSError:
                    usage = None
                if usage is not None and usage.total > 0:
                    gb = float(1024 ** 3)
                    used_pct = usage.used * 100.0 / usage.total
                    ctx.add(hw_id, "load/used_space", "Used Space",
                            round(used_pct, 1), "%", "Load")
                    ctx.add(hw_id, "data/free_space", "Free Space",
                            round(usage.free / gb, 2), "GB", "Data")
                    ctx.add(hw_id, "data/total_space", "Total Space",
                            round(usage.total / gb, 2), "GB", "Data")

            stat_text = self._read_text(os.path.join(path, "stat"))
            current = self._parse_block_stat(stat_text)
            previous = self._disk_stats.get(disk["name"])
            if current is not None:
                if previous is not None:
                    dt = timestamp - float(previous.get("time") or 0.0)
                    if dt > 0:
                        delta_read = max(
                            0.0, current["sectors_read"] - previous["sectors_read"]
                        )
                        delta_write = max(
                            0.0, current["sectors_write"] - previous["sectors_write"]
                        )
                        read_rate = delta_read * 512.0 / dt
                        write_rate = delta_write * 512.0 / dt
                        if current.get("io_ticks") is not None and previous.get("io_ticks") is not None:
                            delta_ticks = max(
                                0.0, current["io_ticks"] - previous["io_ticks"]
                            )
                            activity = _clamp(delta_ticks / (dt * 1000.0) * 100.0, 0.0, 100.0)
                        else:
                            ticks = (current["read_ticks"] - previous["read_ticks"]
                                     + current["write_ticks"] - previous["write_ticks"])
                            activity = _clamp(max(0.0, ticks) / (dt * 1000.0) * 100.0, 0.0, 100.0)
                        ctx.add(hw_id, "load/activity", "Total Activity",
                                round(activity, 1), "%", "Load")
                        ctx.add(hw_id, "throughput/read_rate", "Read Rate",
                                round(read_rate, 2), "B/s", "Throughput")
                        ctx.add(hw_id, "throughput/write_rate", "Write Rate",
                                round(write_rate, 2), "B/s", "Throughput")
                self._disk_stats[disk["name"]] = {
                    "time": timestamp,
                    **current,
                }

            life = self._storage_life(disk["name"], timestamp)
            if life is not None:
                ctx.add(hw_id, "level/life", "Life",
                        round(life, 1), "%", "Level")

    def _collect_storage_hwmon(
        self,
        ctx: _CollectionContext,
        hw_id: str,
        hwmon: dict[str, Any],
        disk: dict[str, Any],
    ) -> None:
        path = hwmon.get("path") or ""
        chip = str(hwmon.get("name") or "").strip()
        chip_low = chip.casefold()
        if not path or not os.path.isdir(path):
            return
        if (chip_low and chip_low in _CPU_TEMP_CHIPS) or chip_low in _DIMM_CHIP_NAMES:
            return
        try:
            files = os.listdir(path)
        except OSError:
            return
        inputs: list[tuple[int, str]] = []
        for name in files:
            match = re.match(r"^temp(\d+)_input$", name)
            if match:
                inputs.append((int(match.group(1)), name))
        inputs.sort(key=lambda item: item[0])
        for index, filename in inputs:
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"temp{index}_label")) or "").strip()
            if chip_low == "nvme" or "composite" in label.casefold():
                if label.casefold() == "composite" or (index == 1 and not label):
                    short = "Composite Temperature"
                elif label:
                    short = f"{label} Temperature"
                else:
                    short = f"Temperature #{index}"
            elif chip_low == "drivetemp":
                short = "Temperature"
            else:
                short = label or "Temperature"
            ctx.add(
                hw_id,
                f"temperature/{_safe_fslug(chip or 'storage')}/temp{index}",
                short,
                raw / 1000.0,
                "°C",
                "Temperature",
            )

    def _parse_block_stat(self, text: str | None) -> dict[str, float] | None:
        if not text:
            return None
        try:
            fields = [float(value) for value in text.split()]
        except ValueError:
            return None
        if len(fields) < 7:
            return None
        result = {
            "sectors_read": fields[2],
            "read_ticks": fields[3],
            "sectors_write": fields[6],
            "write_ticks": fields[7] if len(fields) > 7 else 0.0,
            "io_ticks": fields[9] if len(fields) > 9 else None,
        }
        return result

    def _storage_life(self, disk_name: str, timestamp: float) -> float | None:
        cached = self._smart_cache.get(disk_name)
        if cached is not None:
            age = timestamp - float(cached.get("at") or 0.0)
            if cached.get("life") is not None and age < 3600.0:
                return float(cached["life"])
            if cached.get("life") is None and age < self._smartctl_retry:
                return None
        output = self._run(["smartctl", "-j", "-a", f"/dev/{disk_name}"], 1.5)
        life = self._parse_smart_life(output)
        self._smart_cache[disk_name] = {"at": timestamp, "life": life}
        return life

    def _parse_smart_life(self, output: str | None) -> float | None:
        if not output:
            return None
        start = output.find("{")
        if start < 0:
            return None
        try:
            data = json.loads(output[start:])
        except (ValueError, TypeError):
            return None
        if not isinstance(data, dict):
            return None
        nvme = data.get("nvme_smart_health_information_log")
        if isinstance(nvme, dict):
            used = _clean_number(nvme.get("percentage_used"))
            if used is not None:
                return _clamp(100.0 - used, 0.0, 100.0)
        ata = data.get("ata_smart_attributes")
        if isinstance(ata, dict):
            table = ata.get("table")
            if isinstance(table, list):
                for attr in table:
                    if not isinstance(attr, dict):
                        continue
                    try:
                        attr_id = int(attr.get("id") or 0)
                    except (TypeError, ValueError):
                        continue
                    name = str(attr.get("name") or "").casefold()
                    if attr_id not in (202, 177) and "percent_lifetime" not in name \
                            and "wear_leveling" not in name:
                        continue
                    raw = attr.get("raw")
                    value = raw.get("value") if isinstance(raw, dict) else None
                    if value is None:
                        value = attr.get("value")
                    numeric = _clean_number(value)
                    if numeric is not None:
                        return _clamp(numeric, 0.0, 100.0)
        return None

    # --------------------------------------------------------------- network
    def _collect_network(self, ctx: _CollectionContext, timestamp: float) -> None:
        gp = float(1024 ** 3)
        for iface in self._discovered.get("network") or []:
            name = iface["name"]
            path = iface["path"]
            hw_id = ctx.register(name, "Network", iface["identifier"])
            rx = self._read_float(os.path.join(path, "statistics", "rx_bytes"))
            tx = self._read_float(os.path.join(path, "statistics", "tx_bytes"))
            if rx is None or tx is None:
                continue
            rx = max(0.0, rx)
            tx = max(0.0, tx)
            ctx.add(hw_id, "data/downloaded", "Data Downloaded",
                    round(rx / gp, 3), "GB", "Data")
            ctx.add(hw_id, "data/uploaded", "Data Uploaded",
                    round(tx / gp, 3), "GB", "Data")

            previous = self._net_stats.get(name)
            if previous is not None:
                dt = timestamp - float(previous.get("time") or 0.0)
                if dt > 0:
                    down = max(0.0, (rx - previous["rx"]) / dt)
                    up = max(0.0, (tx - previous["tx"]) / dt)
                    ctx.add(hw_id, "throughput/download", "Download Speed",
                            round(down, 2), "B/s", "Throughput")
                    ctx.add(hw_id, "throughput/upload", "Upload Speed",
                            round(up, 2), "B/s", "Throughput")
                    link_speed = self._read_float(os.path.join(path, "speed"))
                    if link_speed is not None and 0 < link_speed <= 1_000_000:
                        capacity_bps = link_speed * 1_000_000.0
                        utilization = ((down + up) * 8.0) * 100.0 / capacity_bps
                        # The speed is in megabits/s; down/up are bytes/s.
                        ctx.add(hw_id, "load/network_utilization",
                                "Network Utilization",
                                round(_clamp(utilization, 0.0, 100.0), 1),
                                "%", "Load")
            self._net_stats[name] = {"time": timestamp, "rx": rx, "tx": tx}

    # ----------------------------------------------------------------- board
    def _collect_board(self, ctx: _CollectionContext, timestamp: float) -> None:
        del timestamp
        board = self._discovered.get("board") or {}
        chips = board.get("chips") or []
        if not board.get("has_dmi") and not chips:
            return
        motherboard_id = ctx.register(
            board.get("name") or "Motherboard",
            "Motherboard",
            "/motherboard/0",
        )
        for index, chip in enumerate(chips, start=1):
            chip_name = str(chip.get("name") or "SuperIO").strip()
            label = self._board_chip_label(chip_name)
            identifier = f"/superio/{chip_name}/{index}"
            superio_id = ctx.register(
                label,
                "SuperIO",
                identifier,
                parent_device_id=motherboard_id,
                related_device_id=motherboard_id,
            )
            self._collect_superio_hwmon(ctx, superio_id, chip)

    def _collect_superio_hwmon(
        self, ctx: _CollectionContext, hw_id: str, chip: dict[str, Any]
    ) -> None:
        path = chip.get("path") or ""
        if not path or not os.path.isdir(path):
            return
        try:
            files = sorted(os.listdir(path), key=_natural_key)
        except OSError:
            return

        def matches(pattern: str) -> list[tuple[int, str]]:
            found: list[tuple[int, str]] = []
            for name in files:
                match = re.match(pattern, name)
                if match:
                    found.append((int(match.group(1)), name))
            found.sort(key=lambda item: item[0])
            return found

        for index, filename in matches(r"^temp(\d+)_input$"):
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"temp{index}_label")) or "").strip()
            short = label or f"Temperature #{index}"
            ctx.add(hw_id, f"temperature/temp{index}", short,
                    raw / 1000.0, "°C", "Temperature")

        for index, filename in matches(r"^fan(\d+)_input$"):
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"fan{index}_label")) or "").strip()
            short = label or f"Fan #{index}"
            ctx.add(hw_id, f"fan/fan{index}", short,
                    max(0.0, raw), "RPM", "Fan")

        for index, filename in matches(r"^pwm(\d+)$"):
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            maximum = self._read_float(os.path.join(path, f"pwm{index}_max"))
            if maximum is None or maximum <= 0:
                maximum = 255.0
            pct = _clamp(raw * 100.0 / maximum, 0.0, 100.0)
            ctx.add(hw_id, f"control/pwm{index}", f"Control #{index}",
                    round(pct, 1), "%", "Control")

        for index, filename in matches(r"^in(\d+)_input$"):
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"in{index}_label")) or "").strip()
            short = label or f"Voltage #{index}"
            ctx.add(hw_id, f"voltage/in{index}", short,
                    round(raw / 1000.0, 3), "V", "Voltage")

        for index, filename in matches(r"^curr(\d+)_input$"):
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"curr{index}_label")) or "").strip()
            short = label or f"Current #{index}"
            ctx.add(hw_id, f"current/curr{index}", short,
                    round(raw / 1000.0, 3), "A", "Current")

        for index, filename in matches(r"^power(\d+)_(?:average|input)$"):
            # Only one channel per power index to avoid duplicate readings.
            if filename.endswith("_input") and f"power{index}_average" in files:
                continue
            raw = self._read_float(os.path.join(path, filename))
            if raw is None:
                continue
            label = (self._read_text(
                os.path.join(path, f"power{index}_label")) or "").strip()
            short = label or f"Power #{index}"
            ctx.add(hw_id, f"power/power{index}", short,
                    round(raw / 1_000_000.0, 2), "W", "Power")
