"""Nexus Pulse - normalized sensor contract and provider orchestration.

This module is deliberately independent of Qt and of any hardware vendor SDK.
Hardware providers can be implemented and tested without coupling them to the UI.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import math
import os
import re
import shutil
import ctypes
import subprocess
import sys
import threading
from collections import deque
from enum import Enum
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, runtime_checkable


SENSOR_SCHEMA_VERSION = 2


class SensorState(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNSUPPORTED = "UNSUPPORTED"
    STALE = "STALE"
    SUSPECT = "SUSPECT"
    ERROR = "ERROR"
    NOT_DETECTED = "NOT_DETECTED"


@dataclass(frozen=True, slots=True)
class SensorReading:
    """One normalized measurement, retaining its state and raw provenance."""

    sensor_id: str
    name: str
    value: float | None
    unit: str
    source: str
    available: bool = True
    timestamp: float = field(default_factory=time.time)
    device_id: str | None = None
    error: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    status: SensorState | str = SensorState.AVAILABLE

    def __post_init__(self) -> None:
        if not self.sensor_id or not self.sensor_id.strip():
            raise ValueError("sensor_id cannot be empty")
        if not self.name or not self.name.strip():
            raise ValueError("name cannot be empty")
        if not self.source or not self.source.strip():
            raise ValueError("source cannot be empty")
        if not math.isfinite(float(self.timestamp)):
            raise ValueError("timestamp must be finite")
        try:
            state = self.status if isinstance(self.status, SensorState) else SensorState(str(self.status).upper())
        except ValueError as exc:
            raise ValueError(f"unknown sensor status: {self.status}") from exc
        if self.value is None:
            object.__setattr__(self, "available", False)
            if state == SensorState.AVAILABLE:
                state = SensorState.UNAVAILABLE
        else:
            numeric_value = float(self.value)
            if not math.isfinite(numeric_value):
                raise ValueError("sensor value must be finite")
            object.__setattr__(self, "value", numeric_value)
            if not self.available and state == SensorState.AVAILABLE:
                state = SensorState.UNAVAILABLE
        if state != SensorState.AVAILABLE:
            object.__setattr__(self, "available", False)
        object.__setattr__(self, "status", state)
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "sensor_id": self.sensor_id,
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "source": self.source,
            "available": self.available,
            "status": self.status.value,
            "timestamp": self.timestamp,
            "device_id": self.device_id,
            "error": self.error,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class HardwareDevice:
    """Discovered hardware independent of whether it exposes any sensors."""

    device_id: str
    name: str
    hardware_type: str
    identifier: str
    source: str
    parent_device_id: str | None = None
    related_device_id: str | None = None
    sensor_count: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in ("device_id", "name", "hardware_type", "identifier", "source"):
            if not str(getattr(self, field_name) or "").strip():
                raise ValueError(f"{field_name} cannot be empty")
        if self.sensor_count < 0:
            raise ValueError("sensor_count cannot be negative")
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "hardware_type": self.hardware_type,
            "identifier": self.identifier,
            "source": self.source,
            "parent_device_id": self.parent_device_id,
            "related_device_id": self.related_device_id,
            "sensor_count": self.sensor_count,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class CapabilityStatus:
    """Availability of a hardware capability on the current computer."""

    category: str
    status: SensorState | str
    provider_id: str | None = None
    device_ids: tuple[str, ...] = ()
    sensor_count: int = 0
    available_sensor_count: int = 0
    suspect_sensor_count: int = 0
    stale_sensor_count: int = 0
    error_sensor_count: int = 0
    message: str | None = None

    def __post_init__(self) -> None:
        state = self.status if isinstance(self.status, SensorState) else SensorState(str(self.status).upper())
        object.__setattr__(self, "status", state)
        object.__setattr__(self, "device_ids", tuple(self.device_ids or ()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "status": self.status.value,
            "provider_id": self.provider_id,
            "device_ids": list(self.device_ids),
            "sensor_count": self.sensor_count,
            "available_sensor_count": self.available_sensor_count,
            "suspect_sensor_count": self.suspect_sensor_count,
            "stale_sensor_count": self.stale_sensor_count,
            "error_sensor_count": self.error_sensor_count,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    provider_id: str
    initialized: bool
    available: bool
    last_success: float | None = None
    last_error: str | None = None
    diagnostics: tuple[str, ...] = ()
    transport: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics or ()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "initialized": self.initialized,
            "available": self.available,
            "last_success": self.last_success,
            "last_error": self.last_error,
            "diagnostics": list(self.diagnostics),
            "transport": self.transport,
        }


@dataclass(slots=True)
class SensorSnapshot:
    """Snapshot containing readings, discovered devices, capabilities and providers."""

    readings: dict[str, SensorReading] = field(default_factory=dict)
    providers: dict[str, ProviderStatus] = field(default_factory=dict)
    hardware: dict[str, HardwareDevice] = field(default_factory=dict)
    capabilities: dict[str, CapabilityStatus] = field(default_factory=dict)
    captured_at: float = field(default_factory=time.time)
    schema_version: int = SENSOR_SCHEMA_VERSION

    def add(self, reading: SensorReading) -> None:
        self.readings[reading.sensor_id] = reading

    def add_device(self, device: HardwareDevice) -> None:
        self.hardware[device.device_id] = device

    def get(self, sensor_id: str) -> SensorReading | None:
        return self.readings.get(sensor_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "captured_at": self.captured_at,
            "readings": {key: value.to_dict() for key, value in self.readings.items()},
            "providers": {key: value.to_dict() for key, value in self.providers.items()},
            "hardware": {key: value.to_dict() for key, value in self.hardware.items()},
            "capabilities": {key: value.to_dict() for key, value in self.capabilities.items()},
        }


@runtime_checkable
class SensorProvider(Protocol):
    """Contract implemented by each independent hardware data source."""

    provider_id: str
    priority: int

    def initialize(self) -> None: ...

    def read(self) -> Iterable[SensorReading]: ...

    def close(self) -> None: ...


class SensorEngine:
    """Runs independent providers and builds a unified hardware/sensor snapshot."""

    def __init__(self) -> None:
        self._providers: list[SensorProvider] = []
        self._status: dict[str, ProviderStatus] = {}

    def register_provider(self, provider: SensorProvider) -> None:
        provider_id = str(getattr(provider, "provider_id", "")).strip()
        if not provider_id:
            raise ValueError("provider must define a non-empty provider_id")
        if any(item.provider_id == provider_id for item in self._providers):
            raise ValueError(f"provider already registered: {provider_id}")
        self._providers.append(provider)
        self._providers.sort(key=lambda item: (int(getattr(item, "priority", 100)), item.provider_id))
        self._status[provider_id] = ProviderStatus(provider_id, False, False)

    def initialize(self) -> SensorSnapshot:
        for provider in self._providers:
            try:
                provider.initialize()
                ready_waiter = getattr(provider, "wait_until_ready", None)
                ready = ready_waiter(timeout=5.0) if callable(ready_waiter) else None
                health_reader = getattr(provider, "health", None)
                health = health_reader() if callable(health_reader) else {}
                initialized = True
                available = bool(health.get("available")) if health else (ready is not False)
                last_error = health.get("last_error") if health else None
                if ready is False and not last_error:
                    last_error = "O helper iniciou, mas não recebeu um snapshot válido dentro do prazo."
                diagnostics = tuple(health.get("diagnostics") or ()) if health else ()
                self._status[provider.provider_id] = ProviderStatus(
                    provider.provider_id, initialized, available,
                    last_success=health.get("last_success") if health else None,
                    last_error=last_error, diagnostics=diagnostics,
                    transport=health.get("transport") if health else None,
                )
            except Exception as exc:  # one provider must not block the others
                self._status[provider.provider_id] = ProviderStatus(
                    provider.provider_id, False, False,
                    last_error=f"{type(exc).__name__}: {exc}",
                )
        return SensorSnapshot(providers=dict(self._status))

    def poll(self) -> SensorSnapshot:
        snapshot = SensorSnapshot()
        candidates: dict[str, list[tuple[int, SensorReading]]] = {}
        for provider in self._providers:
            previous = self._status.get(provider.provider_id)
            if previous is None or not previous.initialized:
                continue
            count = 0
            available_count = 0
            read_error: str | None = None
            try:
                readings = provider.read()
                for reading in readings or ():
                    if not isinstance(reading, SensorReading):
                        raise TypeError(
                            f"{provider.provider_id} returned a non-SensorReading item"
                        )
                    candidates.setdefault(reading.sensor_id, []).append(
                        (int(getattr(provider, "priority", 100)), reading)
                    )
                    count += 1
                    available_count += int(reading.status == SensorState.AVAILABLE and reading.value is not None)
            except Exception as exc:  # retain isolation between providers
                read_error = f"{type(exc).__name__}: {exc}"

            inventory_reader = getattr(provider, "hardware_inventory", None)
            if callable(inventory_reader):
                try:
                    for device in inventory_reader() or ():
                        if isinstance(device, HardwareDevice):
                            snapshot.add_device(device)
                except Exception as exc:
                    if not read_error:
                        read_error = f"Inventário: {type(exc).__name__}: {exc}"

            health_reader = getattr(provider, "health", None)
            try:
                health = health_reader() if callable(health_reader) else {}
            except Exception as exc:
                health = {}
                if not read_error:
                    read_error = f"Estado do fornecedor: {type(exc).__name__}: {exc}"
            if read_error:
                available = False
                last_error = read_error
            elif health:
                available = bool(health.get("available"))
                last_error = health.get("last_error")
            else:
                available = available_count > 0
                last_error = None

            last_success = (health.get("last_success") if health else None)
            if last_success is None:
                last_success = time.time() if count else previous.last_success
            diagnostics = tuple(health.get("diagnostics") or ()) if health else previous.diagnostics
            self._status[provider.provider_id] = ProviderStatus(
                provider.provider_id, True, available,
                last_success=last_success,
                last_error=last_error,
                diagnostics=diagnostics,
                transport=(health.get("transport") if health else None) or previous.transport,
            )

        for sensor_id, options in candidates.items():
            options.sort(key=lambda item: item[0])
            usable = [item for item in options if item[1].status == SensorState.AVAILABLE and item[1].value is not None]
            snapshot.readings[sensor_id] = (usable[0] if usable else options[0])[1]

        snapshot.providers = dict(self._status)
        CapabilityManager().evaluate(snapshot)
        return snapshot

    def close(self) -> None:
        for provider in reversed(self._providers):
            try:
                provider.close()
            except Exception:
                pass


_LHM_UNITS = {
    "Temperature": "°C",
    "Fan": "RPM",
    "Voltage": "V",
    "Current": "A",
    "Load": "%",
    "Clock": "MHz",
    "Power": "W",
    "Flow": "L/h",
    "Control": "%",
    "Level": "%",
    "Factor": "native",
    "Data": "GB",
    "SmallData": "MB",
    "Frequency": "Hz",
    "Throughput": "B/s",
    "TimeSpan": "s",
    "Timing": "ns",
    "Energy": "mWh",
    "Noise": "dBA",
    "Conductivity": "µS/cm",
    "Humidity": "%",
}


def _sensor_slug(value: Any) -> str:
    text = str(value or "sensor").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:96] or "sensor"


def _lhm_unit(sensor_type: str, sensor_name: str) -> str:
    """Resolve only unambiguous units; retain native for context-dependent types."""
    if sensor_type == "Factor" and "fps" in sensor_name.casefold():
        return "FPS"
    return _LHM_UNITS.get(sensor_type, "native")


# --- Physical plausibility rules for LibreHardwareMonitor readings ---------
# These exist because LHM does not report errors when it loses low-level access:
# it reports 0 instead. "0 is a valid measurement" stays true in the contract, so
# the decision has to be made per sensor type and per device.
#
# A SuperIO fan header at 0 rpm is *not* flagged as suspect: a stopped fan is a
# real measurement. It only gets an annotation, because the engine cannot tell
# "unused header" from "fan stopped by its curve".
# A 4-pin PC fan/header above this speed is not physically plausible (a pump is
# usually reported on its own sensor).
MAX_PLAUSIBLE_FAN_RPM = 6000.0
# Unlabelled SuperIO temperature channels below this are almost always
# unconnected inputs reading a floating pin.
MIN_PLAUSIBLE_BOARD_TEMPERATURE = 15.0
# Any running component hotter than this is a misread, not a temperature.
MAX_PLAUSIBLE_COMPONENT_TEMPERATURE = 125.0
# Annotation key used when a zero reading is legitimate but ambiguous.
EMPTY_HEADER_NOTE = "empty_or_stopped_header"

_TEMPERATURE_THRESHOLD_TOKENS = (
    "limit", "limite", "resolution", "resolu", "warning", "aviso",
    "critical", "critico", "crítico", "threshold",
)

_UNLABELLED_BOARD_TEMPERATURE = re.compile(r"^temperature\s*#?\s*\d+$", re.IGNORECASE)


def _looks_like_threshold_sensor(name: str) -> bool:
    lowered = str(name or "").casefold()
    return any(token in lowered for token in _TEMPERATURE_THRESHOLD_TOKENS)


def _sanity_warning(
    sensor_type: str,
    sensor_name: str,
    value: float | None,
    hardware_type: str = "",
) -> tuple[str, str] | None:
    """Return ``(code, message)`` when a value cannot be physically true.

    The code is stable and privacy-safe (no values, no identifiers), so it can be
    aggregated in the diagnostic report without leaking hardware details.
    """
    if value is None:
        return None

    kind = str(hardware_type or "").casefold()
    is_board = "superio" in kind or "lpc" in kind or "embedded" in kind

    if sensor_type == "Temperature":
        if _looks_like_threshold_sensor(sensor_name):
            # Limit/resolution channels legitimately report 0, 99 or 109.
            return None
        if value <= 0.0:
            return (
                "temperature_zero",
                "0 °C num componente em funcionamento é implausível; "
                "normalmente significa que o acesso de baixo nível falhou.",
            )
        if value > MAX_PLAUSIBLE_COMPONENT_TEMPERATURE:
            return (
                "temperature_too_high",
                f"{value:.1f} °C excede o máximo plausível "
                f"({MAX_PLAUSIBLE_COMPONENT_TEMPERATURE:.0f} °C) para um componente.",
            )
        if is_board and _UNLABELLED_BOARD_TEMPERATURE.match(str(sensor_name).strip()):
            if value < MIN_PLAUSIBLE_BOARD_TEMPERATURE:
                return (
                    "board_temperature_unconnected",
                    f"Canal sem etiqueta da motherboard a {value:.1f} °C: "
                    "provavelmente uma entrada não ligada.",
                )
        return None

    if sensor_type == "Fan":
        if value > MAX_PLAUSIBLE_FAN_RPM:
            return (
                "fan_rpm_too_high",
                f"{value:.0f} rpm excede o máximo plausível "
                f"({MAX_PLAUSIBLE_FAN_RPM:.0f} rpm) para uma ventoinha.",
            )
        return None

    return None


def _zero_fan_note(sensor_type: str, value: float | None, hardware_type: str) -> bool:
    """True when a 0 rpm board header is ambiguous (unused header or stopped fan)."""
    if sensor_type != "Fan" or value != 0.0:
        return False
    kind = str(hardware_type or "").casefold()
    return "superio" in kind or "lpc" in kind or "embedded" in kind


def _zero_power_note(sensor_type: str, value: float | None, hardware_type: str) -> bool:
    """True quando uma potência de CPU/GPU vem a 0.0 W.

    O LibreHardwareMonitor devolve 0.0 W quando não consegue ler os MSR
    (Hyper-V/VBS activo) ou quando o sensor não existe. Esse zero é o valor
    por omissão, não uma medição, e não pode chegar ao dashboard como "0.0 W".
    """
    if str(sensor_type).casefold() != "power" or value != 0.0:
        return False
    kind = str(hardware_type or "").casefold()
    return kind == "cpu" or kind.startswith("gpu")


def _lhm_value_state(
    sensor_type: str,
    value: float | None,
    *,
    sensor_name: str = "",
    hardware_type: str = "",
) -> tuple[SensorState, str | None]:
    """Apply conservative physical bounds without guessing board-specific sensors."""
    if value is None:
        return SensorState.UNAVAILABLE, None
    if _zero_power_note(sensor_type, value, hardware_type):
        return SensorState.UNAVAILABLE, (
            "Potência a 0.0 W: falta o driver de acesso ao hardware (PawnIO) "
            "ou os MSR estão bloqueados (hypervisor/VBS)."
        )
    bounds: dict[str, tuple[float | None, float | None]] = {
        "Temperature": (-100.0, 200.0),
        "Load": (0.0, 101.0),
        "Control": (0.0, 100.0),
        "Level": (0.0, 100.0),
        "Fan": (0.0, 100000.0),
        "Clock": (0.0, 1000000.0),
        "Data": (0.0, None),
        "SmallData": (0.0, None),
    }
    limits = bounds.get(sensor_type)
    if limits:
        lower, upper = limits
        if (lower is not None and value < lower) or (upper is not None and value > upper):
            return SensorState.SUSPECT, f"Valor fora dos limites genéricos plausíveis para {sensor_type}."

    warning = _sanity_warning(sensor_type, sensor_name, value, hardware_type)
    if warning:
        return SensorState.SUSPECT, warning[1]
    return SensorState.AVAILABLE, None


def _payload_field(mapping: Mapping[str, Any], snake_name: str, camel_name: str) -> Any:
    return mapping.get(snake_name, mapping.get(camel_name))


# --- Network noise filter --------------------------------------------------
# A Windows machine exposes dozens of pseudo-adapters: WFP/Native-WiFi filter
# drivers, QoS packet schedulers and the kernel debug NIC. They report the same
# five counters as a real card and accounted for 210 of 482 sensors on the
# validation machine. They are dropped from the inventory; real NICs and VPN
# adapters are kept.
FILTER_VIRTUAL_NETWORK_DEVICES = True
VIRTUAL_NETWORK_TOKENS = (
    "wfp",
    "qos packet scheduler",
    "native wifi filter",
    "virtual wifi filter",
    "depurador de kernel",
    "kernel debug",
    "wi-fi direct virtual",
)


def _is_virtual_network_adapter(hardware_type: str, name: str) -> bool:
    if not FILTER_VIRTUAL_NETWORK_DEVICES:
        return False
    if str(hardware_type).casefold() != "network":
        return False
    lowered = str(name).casefold()
    return any(token in lowered for token in VIRTUAL_NETWORK_TOKENS)


def inventory_from_lhm_payload(payload: Mapping[str, Any]) -> list[HardwareDevice]:
    """Build a lossless device inventory, including devices with zero sensors.

    Bridge protocol v2 includes ``parentIdentifier``. Protocol v1 remains
    readable, but parent/child associations are unavailable in those snapshots.
    """
    if not isinstance(payload, Mapping):
        raise TypeError("LibreHardwareMonitor payload must be an object")
    hardware_items = payload.get("hardware") or []
    if not isinstance(hardware_items, list):
        raise ValueError("LibreHardwareMonitor payload has invalid hardware list")

    staged: list[dict[str, Any]] = []
    id_by_identifier: dict[str, str] = {}
    used_ids: set[str] = set()
    for hardware in hardware_items:
        if not isinstance(hardware, Mapping):
            continue
        hw_type = str(_payload_field(hardware, "hardware_type", "hardwareType") or "unknown")
        name = str(hardware.get("name") or hw_type)
        if _is_virtual_network_adapter(hw_type, name):
            continue
        identifier = str(hardware.get("identifier") or name)
        base_id = f"lhm.device.{_sensor_slug(hw_type)}.{_sensor_slug(identifier)}"
        device_id = base_id
        suffix = 2
        while device_id in used_ids:
            device_id = f"{base_id}_{suffix}"
            suffix += 1
        used_ids.add(device_id)
        parent_identifier = _payload_field(hardware, "parent_identifier", "parentIdentifier")
        sensor_items = hardware.get("sensors") or []
        if not isinstance(sensor_items, list):
            sensor_items = []
        staged.append({
            "device_id": device_id,
            "name": name,
            "hardware_type": hw_type,
            "identifier": identifier,
            "parent_identifier": str(parent_identifier) if parent_identifier else None,
            "sensor_count": sum(1 for item in sensor_items if isinstance(item, Mapping)),
        })
        id_by_identifier.setdefault(identifier, device_id)

    staged_by_identifier = {item["identifier"]: item for item in staged}
    parent_by_device = {
        item["device_id"]: id_by_identifier.get(item["parent_identifier"])
        for item in staged
    }

    devices: list[HardwareDevice] = []
    for item in staged:
        parent_device_id = parent_by_device.get(item["device_id"])
        related_device_id = None
        kind = item["hardware_type"].casefold()
        if "superio" in kind or "lpc" in kind or "embedded" in kind:
            ancestor_identifier = item["parent_identifier"]
            visited: set[str] = set()
            while ancestor_identifier and ancestor_identifier not in visited:
                visited.add(ancestor_identifier)
                ancestor = staged_by_identifier.get(ancestor_identifier)
                if not ancestor:
                    break
                if "motherboard" in ancestor["hardware_type"].casefold():
                    related_device_id = ancestor["device_id"]
                    break
                ancestor_identifier = ancestor.get("parent_identifier")

        devices.append(HardwareDevice(
            device_id=item["device_id"],
            name=item["name"],
            hardware_type=item["hardware_type"],
            identifier=item["identifier"],
            source="LibreHardwareMonitor",
            parent_device_id=parent_device_id,
            related_device_id=related_device_id,
            sensor_count=item["sensor_count"],
            metadata={
                "bridge_version": _payload_field(payload, "bridge_version", "bridgeVersion"),
                "lhm_version": _payload_field(payload, "lhm_version", "lhmVersion"),
                "parent_identifier": item["parent_identifier"],
            },
        ))
    return devices


def readings_from_lhm_payload(payload: Mapping[str, Any]) -> list[SensorReading]:
    """Convert LHM readings without discarding the hardware/device relationships."""
    devices = inventory_from_lhm_payload(payload)
    if not isinstance(payload, Mapping):
        raise TypeError("LibreHardwareMonitor payload must be an object")
    hardware_items = payload.get("hardware") or []
    if not isinstance(hardware_items, list):
        raise ValueError("LibreHardwareMonitor payload has invalid hardware list")

    captured_at = _payload_field(payload, "captured_at", "capturedAt")
    try:
        timestamp = float(captured_at) if captured_at is not None else time.time()
        if not math.isfinite(timestamp):
            timestamp = time.time()
    except (TypeError, ValueError):
        timestamp = time.time()

    device_by_identifier = {device.identifier: device for device in devices}
    readings: list[SensorReading] = []
    used_ids: set[str] = set()
    for hardware in hardware_items:
        if not isinstance(hardware, Mapping):
            continue
        hw_type = str(_payload_field(hardware, "hardware_type", "hardwareType") or "unknown")
        hw_name = str(hardware.get("name") or hw_type)
        if _is_virtual_network_adapter(hw_type, hw_name):
            continue
        hw_identifier = str(hardware.get("identifier") or hw_name)
        device = device_by_identifier.get(hw_identifier)
        device_id = device.device_id if device else f"lhm.device.{_sensor_slug(hw_type)}.{_sensor_slug(hw_identifier)}"
        logical_device_id = device.related_device_id if device and device.related_device_id else device_id
        for sensor in hardware.get("sensors") or []:
            if not isinstance(sensor, Mapping):
                continue
            sensor_type = str(_payload_field(sensor, "sensor_type", "sensorType") or "Unknown")
            sensor_name = str(sensor.get("name") or sensor_type)
            sensor_identifier = str(sensor.get("identifier") or sensor_name)
            sensor_slug = _sensor_slug(sensor_identifier)
            base_id = f"lhm.{_sensor_slug(hw_type)}.{_sensor_slug(hw_identifier)}.{sensor_slug}"
            sensor_id = base_id
            suffix = 2
            while sensor_id in used_ids:
                sensor_id = f"{base_id}_{suffix}"
                suffix += 1
            used_ids.add(sensor_id)

            raw_value = sensor.get("value")
            try:
                value = None if raw_value is None else float(raw_value)
                if value is not None and not math.isfinite(value):
                    value = None
            except (TypeError, ValueError):
                value = None

            metadata = {
                "hardware_name": hw_name,
                "hardware_type": hw_type,
                "hardware_identifier": hw_identifier,
                "hardware_device_id": device_id,
                "logical_device_id": logical_device_id,
                "parent_device_id": device.parent_device_id if device else None,
                "related_device_id": device.related_device_id if device else None,
                "sensor_type": sensor_type,
                "sensor_identifier": sensor_identifier,
                "bridge_version": _payload_field(payload, "bridge_version", "bridgeVersion"),
                "lhm_version": _payload_field(payload, "lhm_version", "lhmVersion"),
            }
            for source_key, target_key in (("min", "native_min"), ("max", "native_max")):
                raw_bound = sensor.get(source_key)
                try:
                    numeric_bound = None if raw_bound is None else float(raw_bound)
                    if numeric_bound is not None and math.isfinite(numeric_bound):
                        metadata[target_key] = numeric_bound
                except (TypeError, ValueError):
                    pass

            state, validation_warning = _lhm_value_state(
                sensor_type,
                value,
                sensor_name=sensor_name,
                hardware_type=hw_type,
            )
            if _zero_power_note(sensor_type, value, hw_type):
                metadata["validation_code"] = "zero_power_reading"
            sanity = _sanity_warning(sensor_type, sensor_name, value, hw_type)
            if sanity:
                metadata["validation_code"] = sanity[0]
            elif state == SensorState.SUSPECT:
                metadata["validation_code"] = "value_out_of_bounds"
            if _zero_fan_note(sensor_type, value, hw_type):
                metadata[EMPTY_HEADER_NOTE] = True
            if validation_warning:
                metadata["validation_warning"] = validation_warning
            readings.append(SensorReading(
                sensor_id=sensor_id,
                name=f"{hw_name} — {sensor_name}",
                value=value,
                unit=_lhm_unit(sensor_type, sensor_name),
                source="LibreHardwareMonitor",
                available=state == SensorState.AVAILABLE,
                timestamp=timestamp,
                device_id=hw_identifier,
                metadata=metadata,
                status=state,
            ))
    return readings


def build_capability_statuses(
    hardware: Mapping[str, HardwareDevice],
    readings: Mapping[str, SensorReading],
) -> dict[str, CapabilityStatus]:
    """Derive observed capabilities without claiming absent hardware is faulty."""
    categories: dict[str, set[str]] = {
        "cpu": {"cpu"},
        "gpu": {"gpuamd", "gpunvidia", "gpuintel", "gpu"},
        "motherboard": {"motherboard", "superio", "lpc", "embedded"},
        "memory": {"memory"},
        "storage": {"storage"},
        "network": {"network"},
        "cooling": {"cooler", "fancontroller"},
        "power": {"powermonitor"},
    }
    statuses: dict[str, CapabilityStatus] = {}
    device_list = list(hardware.values())
    for category, accepted_types in categories.items():
        matched: list[HardwareDevice] = []
        for device in device_list:
            kind = device.hardware_type.casefold().replace("_", "").replace(" ", "")
            is_motherboard_family = category == "motherboard" and (
                "motherboard" in kind or "superio" in kind or kind.startswith("lpc")
                or "embeddedcontroller" in kind
            )
            if kind in accepted_types or (category == "gpu" and kind.startswith("gpu")) or is_motherboard_family:
                matched.append(device)
        if category == "motherboard":
            board_ids = {d.device_id for d in matched if "motherboard" in d.hardware_type.casefold()}
            superio_ids = {
                d.device_id for d in matched if any(token in d.hardware_type.casefold() for token in ("superio", "lpc", "embedded"))
            }
            target_ids = board_ids | superio_ids
            logical_ids = board_ids | {
                d.related_device_id for d in matched if d.related_device_id
            }
        else:
            target_ids = {d.device_id for d in matched}
            logical_ids = target_ids
        matching_readings = [
            r for r in readings.values()
            if (r.metadata.get("hardware_device_id") in target_ids)
            or (r.metadata.get("logical_device_id") in logical_ids)
        ]
        available_count = sum(1 for r in matching_readings if r.status == SensorState.AVAILABLE and r.value is not None)
        suspect_count = sum(1 for r in matching_readings if r.status == SensorState.SUSPECT)
        stale_count = sum(1 for r in matching_readings if r.status == SensorState.STALE)
        error_count = sum(1 for r in matching_readings if r.status == SensorState.ERROR)
        if not matched:
            state = SensorState.NOT_DETECTED
            message = "Nenhum dispositivo desta categoria foi detetado pelo fornecedor atual."
        elif available_count:
            state = SensorState.AVAILABLE
            message = None
        elif suspect_count:
            state = SensorState.SUSPECT
            message = "Os sensores foram recebidos, mas os respetivos valores requerem validação."
        elif stale_count:
            state = SensorState.STALE
            message = "Só existem leituras antigas para esta categoria."
        elif error_count:
            state = SensorState.ERROR
            message = "O fornecedor reportou erros na aquisição desta categoria."
        elif matching_readings or any(d.sensor_count for d in matched):
            state = SensorState.UNAVAILABLE
            message = "Dispositivo detetado, mas sem leituras utilizáveis neste snapshot."
        else:
            state = SensorState.UNAVAILABLE
            message = "Dispositivo detetado sem sensores expostos pelo fornecedor atual."
        providers = sorted({d.source for d in matched if d.source})
        provider_id = providers[0] if len(providers) == 1 else ("multiple" if providers else None)
        statuses[category] = CapabilityStatus(
            category=category,
            status=state,
            provider_id=provider_id,
            device_ids=tuple(d.device_id for d in matched),
            sensor_count=len(matching_readings),
            available_sensor_count=available_count,
            suspect_sensor_count=suspect_count,
            stale_sensor_count=stale_count,
            error_sensor_count=error_count,
            message=message,
        )
    return statuses


class CapabilityManager:
    """Small policy layer that derives hardware capabilities from observed data."""

    def evaluate(self, snapshot: SensorSnapshot) -> dict[str, CapabilityStatus]:
        snapshot.capabilities = build_capability_statuses(snapshot.hardware, snapshot.readings)
        return snapshot.capabilities


def build_diagnostic_report(
    snapshot: SensorSnapshot,
    *,
    app_version: str = "",
    include_hardware_names: bool = False,
) -> dict[str, Any]:
    """Create a privacy-conscious diagnostic summary.

    Hardware model names are replaced by their type unless
    ``include_hardware_names`` is set: a report that travels by chat should not
    carry "ASRock X570 Steel Legend + Ryzen 7 5800X". Values, sensor identifiers
    and device identifiers are never included.
    """
    sensor_counts: dict[str, int] = {}
    unit_counts: dict[str, int] = {}
    suspect_reasons: dict[str, int] = {}
    annotations: dict[str, int] = {}
    for reading in snapshot.readings.values():
        state = reading.status.value if isinstance(reading.status, SensorState) else str(reading.status)
        sensor_counts[state] = sensor_counts.get(state, 0) + 1
        unit_counts[reading.unit] = unit_counts.get(reading.unit, 0) + 1
        code = reading.metadata.get("validation_code")
        if code and state == SensorState.SUSPECT.value:
            suspect_reasons[str(code)] = suspect_reasons.get(str(code), 0) + 1
        if reading.metadata.get(EMPTY_HEADER_NOTE):
            annotations[EMPTY_HEADER_NOTE] = annotations.get(EMPTY_HEADER_NOTE, 0) + 1
    return {
        "report_schema_version": 1,
        "app_version": app_version or None,
        "captured_at": snapshot.captured_at,
        "sensor_schema_version": snapshot.schema_version,
        "hardware": [
            {
                "name": device.name if include_hardware_names else device.hardware_type,
                "hardware_type": device.hardware_type,
                "source": device.source,
                "sensor_count": device.sensor_count,
                "has_parent": bool(device.parent_device_id),
                "has_related_device": bool(device.related_device_id),
            }
            for device in snapshot.hardware.values()
        ],
        "capabilities": {
            key: {
                "category": value.category,
                "status": value.status.value,
                "device_count": len(value.device_ids),
                "sensor_count": value.sensor_count,
                "available_sensor_count": value.available_sensor_count,
                "suspect_sensor_count": value.suspect_sensor_count,
                "stale_sensor_count": value.stale_sensor_count,
                "error_sensor_count": value.error_sensor_count,
                "message": value.message,
            }
            for key, value in snapshot.capabilities.items()
        },
        "providers": {
            key: {
                "initialized": value.initialized,
                "available": value.available,
                "last_success": value.last_success,
                "has_error": bool(value.last_error),
                "diagnostic_message_count": len(value.diagnostics),
                "transport": value.transport,
            }
            for key, value in snapshot.providers.items()
        },
        "sensor_status_counts": sensor_counts,
        "suspect_reasons": suspect_reasons,
        "annotations": annotations,
        "sensor_unit_counts": unit_counts,
        "sensor_count": len(snapshot.readings),
    }


def write_diagnostic_report(
    snapshot: SensorSnapshot,
    destination: str | os.PathLike[str],
    *,
    app_version: str = "",
    include_hardware_names: bool = False,
) -> Path:
    """Write a compact JSON hardware diagnostic without serial-like identifiers."""
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            build_diagnostic_report(
                snapshot,
                app_version=app_version,
                include_hardware_names=include_hardware_names,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return output


def provider_restart_delay(failures: int, base: float = 5.0, cap: float = 60.0) -> float:
    """Exponential backoff between restarts of a crashing provider.

    A bridge whose driver is broken can crash in a tight loop; retrying every
    second forever would burn CPU and flood the log. Five failures give
    5 → 10 → 20 → 40 → 60 s and stay at the cap.
    """
    base = max(1.0, float(base))
    cap = max(base, float(cap))
    if failures <= 0:
        return base
    return min(cap, base * (2 ** min(int(failures) - 1, 10)))


class LibreHardwareMonitorProcessProvider:
    """Nexus-managed LHM bridge with independent stdout/stderr readers."""

    provider_id = "libre_hardware_monitor"
    priority = 10
    supported_bridge_versions = {1, 2}

    def __init__(
        self,
        app_dir: str | os.PathLike[str],
        bridge_dir: str | os.PathLike[str] | None = None,
        command: list[str] | None = None,
        restart_cooldown: float = 5.0,
        max_snapshot_age: float = 8.0,
    ) -> None:
        self.app_dir = Path(app_dir)
        self.bridge_dir = Path(bridge_dir) if bridge_dir else self.app_dir / "dependencies" / "librehardwaremonitor"
        self._command_override = list(command) if command else None
        self.restart_cooldown = max(1.0, float(restart_cooldown))
        self.max_snapshot_age = max(1.0, float(max_snapshot_age))
        self._process: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._latest_readings: list[SensorReading] = []
        self._latest_hardware: list[HardwareDevice] = []
        self._last_payload_at: float | None = None
        self._last_error: str | None = None
        self._stderr_tail: deque[str] = deque(maxlen=50)
        self._closed = False
        self._last_start_attempt = -self.restart_cooldown
        self._consecutive_failures = 0
        self.max_restart_backoff = 60.0
        self._ready_event = threading.Event()
        self._bridge_version: int | None = None
        self._lhm_version: str | None = None
        self._last_success_timestamp: float | None = None

    def _resolve_command(self) -> list[str]:
        if self._command_override:
            return list(self._command_override)
        exe_candidates = (
            self.bridge_dir / "NexusLhmBridge.exe",
            self.bridge_dir / "NexusLhmBridge",
        )
        for candidate in exe_candidates:
            if candidate.is_file():
                return [str(candidate)]
        dll_candidates = (
            self.bridge_dir / "NexusLhmBridge.dll",
            self.bridge_dir / "publish" / "NexusLhmBridge.dll",
        )
        dotnet = shutil.which("dotnet")
        for candidate in dll_candidates:
            if candidate.is_file() and dotnet:
                return [dotnet, str(candidate)]
        raise FileNotFoundError(
            "NexusLhmBridge não encontrado. Compile o projeto em "
            f"{self.bridge_dir} usando Build-LhmBridge.ps1."
        )

    @staticmethod
    def _hidden_process_options() -> dict[str, Any]:
        if os.name != "nt":
            return {}
        options: dict[str, Any] = {
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
        try:
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            options["startupinfo"] = startup
        except Exception:
            pass
        return options

    def initialize(self) -> None:
        self._closed = False
        self._start_process()

    def wait_until_ready(self, timeout: float = 3.0) -> bool:
        self._ready_event.wait(max(0.0, float(timeout)))
        with self._lock:
            return self._last_payload_at is not None and self._last_error is None

    def _start_process(self) -> None:
        now = time.monotonic()
        with self._lock:
            if self._closed:
                raise RuntimeError("LibreHardwareMonitor provider is closed")
            if self._process is not None and self._process.poll() is None:
                return
            if now - self._last_start_attempt < provider_restart_delay(
                self._consecutive_failures, self.restart_cooldown, self.max_restart_backoff
            ):
                raise RuntimeError(self._last_error or "A aguardar antes de reiniciar o helper LHM")
            self._last_start_attempt = now
            command = self._resolve_command()
            self._latest_readings = []
            self._latest_hardware = []
            self._last_payload_at = None
            self._last_success_timestamp = None
            self._last_error = None
            self._ready_event = threading.Event()
            self._stderr_tail.clear()
            self._bridge_version = None
            self._lhm_version = None
            self._process = subprocess.Popen(
                command,
                cwd=str(self.app_dir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **self._hidden_process_options(),
            )
            process = self._process
            self._reader_thread = threading.Thread(
                target=self._reader_loop,
                args=(process,),
                name="Nexus-LHM-Reader",
                daemon=True,
            )
            self._stderr_thread = threading.Thread(
                target=self._stderr_reader_loop,
                args=(process,),
                name="Nexus-LHM-Stderr",
                daemon=True,
            )
            self._reader_thread.start()
            self._stderr_thread.start()

    def _stderr_reader_loop(self, process: subprocess.Popen[str]) -> None:
        try:
            stderr = process.stderr
            if stderr is None:
                return
            for raw_line in stderr:
                line = raw_line.strip()
                if not line:
                    continue
                with self._lock:
                    if self._process is process:
                        self._stderr_tail.append(line[:1000])
        except Exception as exc:
            with self._lock:
                if self._process is process and not self._closed:
                    self._stderr_tail.append(f"stderr reader: {type(exc).__name__}: {exc}")

    def _reader_loop(self, process: subprocess.Popen[str]) -> None:
        try:
            stdout = process.stdout
            if stdout is None:
                raise RuntimeError("O helper LHM não disponibilizou stdout")
            for raw_line in stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                    if not isinstance(payload, Mapping):
                        raise ValueError("snapshot JSON não é um objeto")
                    version = _payload_field(payload, "bridge_version", "bridgeVersion")
                    if version is not None and int(version) not in self.supported_bridge_versions:
                        raise ValueError(f"versão de protocolo não suportada: {version}")
                    readings = readings_from_lhm_payload(payload)
                    hardware = inventory_from_lhm_payload(payload)
                    captured_at = _payload_field(payload, "captured_at", "capturedAt")
                    try:
                        last_success = float(captured_at) if captured_at is not None else time.time()
                        if not math.isfinite(last_success):
                            last_success = time.time()
                    except (TypeError, ValueError):
                        last_success = time.time()
                    with self._lock:
                        if self._process is process:
                            self._latest_readings = readings
                            self._latest_hardware = hardware
                            self._last_payload_at = time.time()
                            self._bridge_version = int(version) if version is not None else None
                            lhm_version = _payload_field(payload, "lhm_version", "lhmVersion")
                            self._lhm_version = str(lhm_version) if lhm_version is not None else None
                            self._last_success_timestamp = last_success
                            self._last_error = None
                            self._consecutive_failures = 0
                            self._ready_event.set()
                except Exception as exc:
                    with self._lock:
                        if self._process is process:
                            self._last_error = f"Resposta LHM inválida: {type(exc).__name__}: {exc}"
                            self._ready_event.set()
        except Exception as exc:
            with self._lock:
                if self._process is process:
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    self._ready_event.set()
        finally:
            with self._lock:
                if self._process is process and process.poll() is not None and not self._closed:
                    self._consecutive_failures += 1
                    detail = self._stderr_tail[-1] if self._stderr_tail else "sem mensagem stderr"
                    if not self._last_error:
                        self._last_error = f"O helper LHM terminou com código {process.returncode}: {detail}"
                    self._ready_event.set()

    def read(self) -> Iterable[SensorReading]:
        with self._lock:
            process = self._process
            closed = self._closed
            readings = list(self._latest_readings)
            last_error = self._last_error
            payload_at = self._last_payload_at
        if closed:
            return []
        process_dead = process is None or process.poll() is not None
        stale = process_dead or payload_at is None or (time.time() - payload_at) > self.max_snapshot_age
        if process_dead:
            try:
                self._start_process()
            except Exception as exc:
                if not last_error:
                    last_error = str(exc)
        if stale:
            return [replace(item, available=False, status=SensorState.STALE) for item in readings]
        if not readings and last_error:
            raise RuntimeError(last_error)
        return readings

    def hardware_inventory(self) -> list[HardwareDevice]:
        with self._lock:
            return list(self._latest_hardware)

    def health(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            running = process is not None and process.poll() is None
            payload_at = self._last_payload_at
            fresh = payload_at is not None and (time.time() - payload_at) <= self.max_snapshot_age
            diagnostics = tuple(self._stderr_tail)
            error = self._last_error
            if not running and not error:
                error = "O helper LHM não está em execução."
            elif running and payload_at is None and not error:
                error = "O helper ainda não entregou um snapshot válido."
            elif running and payload_at is not None and not fresh and not error:
                error = "O snapshot LHM está desatualizado."
            return {
                "running": running,
                "has_snapshot": payload_at is not None,
                "available": bool(running and fresh and payload_at is not None),
                "last_success": getattr(self, "_last_success_timestamp", None),
                "last_error": error,
                "diagnostics": diagnostics,
                "bridge_version": self._bridge_version,
                "lhm_version": self._lhm_version,
                "hardware_count": len(self._latest_hardware),
                "sensor_count": len(self._latest_readings),
                "consecutive_failures": self._consecutive_failures,
                "restart_backoff_seconds": provider_restart_delay(
                    self._consecutive_failures, self.restart_cooldown, self.max_restart_backoff
                ),
                "transport": "process",
            }

    def diagnostics(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._stderr_tail)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            process = self._process
            self._process = None
        if process is None:
            return
        try:
            if process.stdin:
                try:
                    process.stdin.write("shutdown\n")
                    process.stdin.flush()
                except Exception:
                    pass
                try:
                    process.stdin.close()
                except Exception:
                    pass
            process.wait(timeout=3.0)
        except Exception:
            try:
                process.terminate()
                process.wait(timeout=1.5)
            except Exception:
                try:
                    process.kill()
                    process.wait(timeout=1.0)
                except Exception:
                    pass
        for thread in (self._reader_thread, self._stderr_thread):
            if thread and thread.is_alive():
                thread.join(timeout=1.0)
        for stream in (process.stdout, process.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:
                pass
        with self._lock:
            self._latest_readings = []
            self._latest_hardware = []
            self._last_payload_at = None
            self._ready_event.set()


DEFAULT_LHM_PIPE_PATH = r"\\.\pipe\nexus-lhm-bridge"


class LibreHardwareMonitorServiceProvider:
    """LHM bridge hosted by the NexusLhmBridge Windows service, over a named pipe.

    Identical JSON-lines protocol to :class:`LibreHardwareMonitorProcessProvider`,
    so the parsing path is shared; only the transport and the owner of the
    sampling process differ. The service runs as LocalSystem, which is what gives
    LibreHardwareMonitor its low-level access without asking the user for UAC at
    every launch.
    """

    provider_id = "libre_hardware_monitor"
    priority = 10
    supported_bridge_versions = {1, 2}

    def __init__(
        self,
        pipe_path: str = DEFAULT_LHM_PIPE_PATH,
        *,
        max_snapshot_age: float = 4.0,
        reconnect_delay: float = 2.0,
        opener: Callable[[str], Any] | None = None,
    ) -> None:
        self.pipe_path = str(pipe_path)
        self.max_snapshot_age = max(1.0, float(max_snapshot_age))
        self.reconnect_delay = max(0.1, float(reconnect_delay))
        self._opener = opener or (lambda path: open(path, "rb"))
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._latest_readings: list[SensorReading] = []
        self._latest_hardware: list[HardwareDevice] = []
        self._last_payload_at: float | None = None
        self._last_error: str | None = None
        self._last_success_timestamp: float | None = None
        self._bridge_version: int | None = None
        self._lhm_version: str | None = None
        self._diagnostics: deque[str] = deque(maxlen=20)
        self._ready_event = threading.Event()

    def initialize(self) -> None:
        self._closed = False
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._reader_loop,
            name="Nexus-LHM-Service",
            daemon=True,
        )
        self._thread.start()

    def wait_until_ready(self, timeout: float = 3.0) -> bool:
        self._ready_event.wait(max(0.0, float(timeout)))
        with self._lock:
            return self._last_payload_at is not None and self._last_error is None

    def probe(self, timeout: float = 1.5) -> bool:
        """True when the service pipe accepts a connection right now."""
        del timeout  # opening a pipe is instant; kept for interface symmetry
        try:
            stream = self._opener(self.pipe_path)
        except OSError:
            return False
        try:
            return True
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def _reader_loop(self) -> None:
        while not self._closed:
            try:
                stream = self._opener(self.pipe_path)
            except OSError as exc:
                with self._lock:
                    self._last_error = f"Serviço LHM indisponível: {exc}"
                    self._diagnostics.append(self._last_error[:300])
                    self._ready_event.set()
                time.sleep(self.reconnect_delay)
                continue
            try:
                for raw_line in stream:
                    if self._closed:
                        break
                    text = (
                        raw_line.decode("utf-8", "replace")
                        if isinstance(raw_line, (bytes, bytearray))
                        else str(raw_line)
                    ).strip()
                    if not text:
                        continue
                    self._consume(text)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    self._diagnostics.append(self._last_error[:300])
                    self._ready_event.set()
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
            if not self._closed:
                time.sleep(self.reconnect_delay)

    def _consume(self, line: str) -> None:
        try:
            payload = json.loads(line)
            if not isinstance(payload, Mapping):
                raise ValueError("snapshot JSON não é um objeto")
            version = _payload_field(payload, "bridge_version", "bridgeVersion")
            if version is not None and int(version) not in self.supported_bridge_versions:
                raise ValueError(f"versão de protocolo não suportada: {version}")
            readings = readings_from_lhm_payload(payload)
            hardware = inventory_from_lhm_payload(payload)
            captured_at = _payload_field(payload, "captured_at", "capturedAt")
            try:
                last_success = float(captured_at) if captured_at is not None else time.time()
                if not math.isfinite(last_success):
                    last_success = time.time()
            except (TypeError, ValueError):
                last_success = time.time()
        except Exception as exc:
            with self._lock:
                self._last_error = f"Resposta LHM inválida: {type(exc).__name__}: {exc}"
                self._diagnostics.append(self._last_error[:300])
                self._ready_event.set()
            return

        with self._lock:
            self._latest_readings = readings
            self._latest_hardware = hardware
            self._last_payload_at = time.time()
            self._bridge_version = int(version) if version is not None else None
            lhm_version = _payload_field(payload, "lhm_version", "lhmVersion")
            self._lhm_version = str(lhm_version) if lhm_version is not None else None
            self._last_success_timestamp = last_success
            self._last_error = None
            self._ready_event.set()

    def read(self) -> Iterable[SensorReading]:
        with self._lock:
            readings = list(self._latest_readings)
            payload_at = self._last_payload_at
            last_error = self._last_error
            closed = self._closed
        if closed:
            return []
        stale = payload_at is None or (time.time() - payload_at) > self.max_snapshot_age
        if stale:
            return [replace(item, available=False, status=SensorState.STALE) for item in readings]
        if not readings and last_error:
            raise RuntimeError(last_error)
        return readings

    def hardware_inventory(self) -> list[HardwareDevice]:
        with self._lock:
            return list(self._latest_hardware)

    def health(self) -> dict[str, Any]:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            payload_at = self._last_payload_at
            fresh = payload_at is not None and (time.time() - payload_at) <= self.max_snapshot_age
            error = self._last_error
            if not running and not error:
                error = "O serviço LHM não está em execução."
            elif running and payload_at is None and not error:
                error = "O serviço ainda não entregou um snapshot válido."
            elif running and payload_at is not None and not fresh and not error:
                error = "O snapshot LHM está desatualizado."
            return {
                "running": running,
                "has_snapshot": payload_at is not None,
                "available": bool(running and fresh and payload_at is not None),
                "last_success": self._last_success_timestamp,
                "last_error": error,
                "diagnostics": tuple(self._diagnostics),
                "bridge_version": self._bridge_version,
                "lhm_version": self._lhm_version,
                "hardware_count": len(self._latest_hardware),
                "sensor_count": len(self._latest_readings),
                "transport": "service-pipe",
            }

    def diagnostics(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._diagnostics)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._ready_event.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        with self._lock:
            self._latest_readings = []
            self._latest_hardware = []
            self._last_payload_at = None


def create_lhm_provider(
    app_dir: str | os.PathLike[str],
    *,
    transport: str | None = None,
    log: Callable[..., None] | None = None,
):
    """Build the best available LHM provider: the service first, the process second.

    ``transport`` overrides the ``NEXUS_LHM_TRANSPORT`` environment variable so the
    CLI diagnostic and the GUI share exactly the same selection rules.
    """
    chosen = (transport or os.environ.get("NEXUS_LHM_TRANSPORT", "auto")).strip().lower()
    if chosen not in {"auto", "service", "pipe", "process", "sysfs", "linux"}:
        chosen = "auto"

    if sys.platform.startswith("linux"):
        if chosen in {"service", "pipe", "process"} and log:
            log(f"Transporte LHM Windows ({chosen}) indisponível em Linux; a usar sysfs.")
        from nexus_linux_sensors import LinuxSysfsSensorProvider
        if log:
            log("Sensor provider Linux: sysfs/procfs.")
        return LinuxSysfsSensorProvider()
    if chosen in {"sysfs", "linux"}:
        chosen = "auto"

    if chosen in {"auto", "service", "pipe"}:
        service = None
        try:
            service = LibreHardwareMonitorServiceProvider()
            if service.probe():
                if log:
                    log("Sensor provider LHM: serviço Windows (pipe).")
                return service
        except Exception as exc:
            if log:
                log("Falha ao contactar o serviço LHM", exc)
        if service is not None:
            try:
                service.close()
            except Exception:
                pass
        if chosen in {"service", "pipe"} and log:
            log("Serviço LHM pedido mas indisponível; a usar o processo auxiliar.")

    app_path = Path(app_dir)
    return LibreHardwareMonitorProcessProvider(
        app_dir=app_path,
        bridge_dir=app_path / "dependencies" / "librehardwaremonitor",
    )


_CPU_TEMPERATURE_PRIORITY = (
    "tctl",
    "tdie",
    "ccd",
    "cpu package",
    "package",
)


def lhm_dashboard_values(snapshot: "SensorSnapshot") -> dict[str, float]:
    """Dashboard fields that the new engine can already provide safely (CPU only).

    Only ``AVAILABLE`` readings are considered: a suspect or stale value must never
    replace a working HWiNFO reading. Returns the fields that were actually found,
    so the caller can keep the legacy value for everything else.
    """
    temperatures: list[tuple[int, float]] = []
    package_power: float | None = None

    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "cpu":
            continue
        sensor_type = str(meta.get("sensor_type", "")).casefold()
        short_name = str(reading.name).split(" — ")[-1].casefold()

        if sensor_type == "temperature":
            for rank, token in enumerate(_CPU_TEMPERATURE_PRIORITY):
                if token in short_name:
                    temperatures.append((rank, float(reading.value)))
                    break
        elif sensor_type == "power" and ("package" in short_name or short_name == "cpu package"):
            package_power = float(reading.value)

    values: dict[str, float] = {}
    if temperatures:
        values["cpu_temp"] = min(temperatures, key=lambda item: item[0])[1]
    if package_power is not None:
        values["cpu_power"] = package_power
    return values


def lhm_cpu_fan_rpm(snapshot: "SensorSnapshot") -> float | None:
    """CPU fan speed from motherboard/SuperIO fan readings, when present."""
    candidates: list[tuple[int, str, float]] = []
    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("sensor_type", "")).casefold() != "fan":
            continue
        kind = str(meta.get("hardware_type", "")).casefold()
        if kind not in {"superio", "motherboard", "cooler", "cooling"}:
            continue
        try:
            value = float(reading.value)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        short = str(reading.name or "").split(" — ")[-1].strip()
        priority = 0 if "cpu" in short.casefold() else 1
        candidates.append((priority, short.casefold(), value))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return round(candidates[0][2], 1)


_LHM_PHYSICAL_CORE_CLOCK = re.compile(r"^(?:cpu\s+)?core\s*#?\s*(\d+)$", re.IGNORECASE)


class _ProcessorPowerInformation(ctypes.Structure):
    _fields_ = [
        ("Number", ctypes.c_ulong),
        ("MaxMhz", ctypes.c_ulong),
        ("CurrentMhz", ctypes.c_ulong),
        ("MhzLimit", ctypes.c_ulong),
        ("MaxIdleState", ctypes.c_ulong),
        ("CurrentIdleState", ctypes.c_ulong),
    ]


def windows_logical_clocks() -> list[int]:
    """Frequência atual (MHz) de cada processador lógico, sem driver ring0.

    Usa ``NtPowerInformation(ProcessorInformation)``: é a API que o Gestor de
    Tarefas usa, não precisa de MSR nem de PawnIO.
    """
    if sys.platform != "win32":
        return []
    try:
        count = int(ctypes.windll.kernel32.GetActiveProcessorCount(0xFFFF))
        if count <= 0:
            count = os.cpu_count() or 0
        if count <= 0:
            return []
        buffer = (_ProcessorPowerInformation * count)()
        status = ctypes.windll.powrprof.CallNtPowerInformation(
            11, None, 0, ctypes.byref(buffer), ctypes.sizeof(buffer))
        if status != 0:
            return []
        return [int(item.CurrentMhz) for item in buffer]
    except Exception:
        return []


def _group_logical_clocks(clocks, cores):
    """Média dos threads de cada núcleo físico (ou um relógio por núcleo)."""
    cores = int(cores or 0)
    if cores <= 0 or not clocks:
        return {}
    threads = max(1, len(clocks) // cores)
    agrupado = {}
    for index in range(cores):
        chunk = list(clocks[index * threads:(index + 1) * threads])
        if not chunk:
            break
        agrupado[f"C{index}"] = round(sum(chunk) / len(chunk), 1)
    return agrupado


class _PdhCounterValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]


def _pdh_performance_ratios(count: int) -> list[float | None]:
    """% Processor Performance por processador lógico (PDH), 100 = base."""
    if sys.platform != "win32" or count <= 0:
        return []
    try:
        pdh = ctypes.windll.pdh
        query = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return []
        handles = []
        try:
            for index in range(count):
                handle = ctypes.c_void_p()
                path = f"\\Processor Information(0,{index})\\% Processor Performance"
                if pdh.PdhAddEnglishCounterW(query, path, 0, ctypes.byref(handle)) == 0:
                    handles.append(handle)
            if not handles:
                return []
            pdh.PdhCollectQueryData(query)
            time.sleep(0.15)
            pdh.PdhCollectQueryData(query)
            values: list[float | None] = []
            for handle in handles:
                value = _PdhCounterValue()
                status = pdh.PdhGetFormattedCounterValue(
                    handle, 0x00000200, None, ctypes.byref(value))
                values.append(value.doubleValue if status == 0 else None)
            return values
        finally:
            pdh.PdhCloseQuery(query)
    except Exception:
        return []


def _clocks_from_ratios(ratios, base_mhz):
    """Converte percentagens de desempenho em MHz (100% = frequência base)."""
    base = float(base_mhz or 0)
    if base <= 0:
        return []
    return [int(round(value / 100.0 * base)) for value in ratios if value is not None]


def windows_performance_clocks() -> list[int]:
    """MHz atuais por processador lógico via PDH (sem driver)."""
    if sys.platform != "win32":
        return []
    base = 0
    try:
        count = int(ctypes.windll.kernel32.GetActiveProcessorCount(0xFFFF))
        if count <= 0:
            count = os.cpu_count() or 0
        if count <= 0:
            return []
        buffer = (_ProcessorPowerInformation * count)()
        status = ctypes.windll.powrprof.CallNtPowerInformation(
            11, None, 0, ctypes.byref(buffer), ctypes.sizeof(buffer))
        if status == 0:
            base = max((int(item.MaxMhz) for item in buffer), default=0)
    except Exception:
        base = 0
    if base <= 0:
        return []
    return _clocks_from_ratios(_pdh_performance_ratios(count), base)


def driverless_core_frequencies(physical_cores=None):
    """Frequência por núcleo sem driver (fallback quando o PawnIO falta)."""
    clocks = windows_performance_clocks() or windows_logical_clocks()
    if not clocks:
        return {}
    cores = int(physical_cores or 0) or len(clocks)
    return _group_logical_clocks(clocks, cores)


class _DxgiAdapterDesc(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", ctypes.c_ulong),
        ("DeviceId", ctypes.c_ulong),
        ("SubSysId", ctypes.c_ulong),
        ("Revision", ctypes.c_ulong),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuidLow", ctypes.c_ulong),
        ("AdapterLuidHigh", ctypes.c_long),
        ("Flags", ctypes.c_ulong),
    ]


class _PdhCounterValueItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhCounterValue)]


def _dxgi_adapters() -> list[dict[str, Any]]:
    """Adaptadores de vídeo vistos pelo Windows (inclui iGPUs sem leituras no LHM)."""
    if sys.platform != "win32":
        return []

    class Guid(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    iid_text = "{770AAE78-F26F-4DBA-A829-253C83D1B387}"  # IDXGIFactory1
    iid = Guid()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(iid_text), ctypes.byref(iid))

    factory = ctypes.c_void_p()
    if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
        return []

    def vtable_call(pointer, index, *argtypes):
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
        return proto(table[index])

    adapters: list[dict[str, Any]] = []
    index = 0
    while True:
        adapter = ctypes.c_void_p()
        status = vtable_call(factory, 12, ctypes.c_ulong,
                             ctypes.POINTER(ctypes.c_void_p))(
            factory, index, ctypes.byref(adapter))
        if status != 0:
            break
        desc = _DxgiAdapterDesc()
        vtable_call(adapter, 10, ctypes.POINTER(_DxgiAdapterDesc))(
            adapter, ctypes.byref(desc))
        software = bool(desc.Flags & 2) or desc.VendorId == 0x1414
        if not software and desc.Description:
            luid = f"{desc.AdapterLuidHigh & 0xFFFFFFFF:08x}-{desc.AdapterLuidLow:08x}".lower()
            adapters.append({
                "name": str(desc.Description).strip(),
                "luid": luid,
                "vendor_id": int(desc.VendorId),
                "dedicated_mb": int(desc.DedicatedVideoMemory) // (1024 * 1024),
                "shared_mb": int(desc.SharedSystemMemory) // (1024 * 1024),
            })
        index += 1
    return adapters


def _pdh_counter_array(path: str) -> list[tuple[str, float]]:
    """Lê um contador PDH com wildcard: [(instância, valor)]."""
    if sys.platform != "win32":
        return []
    try:
        pdh = ctypes.windll.pdh
        query = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return []
        try:
            handle = ctypes.c_void_p()
            if pdh.PdhAddEnglishCounterW(query, path, 0, ctypes.byref(handle)) != 0:
                return []
            pdh.PdhCollectQueryData(query)
            time.sleep(0.15)
            pdh.PdhCollectQueryData(query)
            size = ctypes.c_ulong(0)
            count = ctypes.c_ulong(0)
            pdh.PdhGetFormattedCounterArrayW(
                handle, 0x00000200, ctypes.byref(size), ctypes.byref(count), None)
            if size.value == 0:
                return []
            buffer = ctypes.create_string_buffer(size.value)
            status = pdh.PdhGetFormattedCounterArrayW(
                handle, 0x00000200, ctypes.byref(size), ctypes.byref(count), buffer)
            if status != 0:
                return []
            array = ctypes.cast(buffer, ctypes.POINTER(_PdhCounterValueItem))
            return [(str(array[i].szName or ""), float(array[i].FmtValue.doubleValue))
                    for i in range(count.value)]
        finally:
            pdh.PdhCloseQuery(query)
    except Exception:
        return []


_MEMORY_INFO_CACHE: dict[str, Any] = {"at": 0.0, "modules": []}

_SMBIOS_MEMORY_TYPES = {
    20: "DDR", 21: "DDR2", 22: "DDR2", 24: "DDR3", 26: "DDR4",
    27: "LPDDR", 28: "LPDDR2", 29: "LPDDR3", 30: "LPDDR4", 31: "LPDDR4X",
    34: "DDR5", 35: "LPDDR5",
}
_MEMORY_FORM_FACTORS = {8: "DIMM", 9: "DIMM", 12: "SODIMM", 13: "SODIMM"}


def windows_memory_modules(ttl: float = 3600.0) -> list[dict[str, Any]]:
    """Módulos de RAM instalados (tipo, velocidade e capacidade).

    Usa ``Win32_PhysicalMemory`` através do CIM, uma vez por hora (cache): é
    informação estática e não justifica consultas em cada leitura. Funciona em
    portáteis onde o SPD/SMBus não expõe temperaturas dos DIMMs.
    """
    if sys.platform != "win32":
        return []
    agora = time.time()
    if _MEMORY_INFO_CACHE["modules"] and agora - float(_MEMORY_INFO_CACHE["at"]) < ttl:
        return list(_MEMORY_INFO_CACHE["modules"])

    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-CimInstance Win32_PhysicalMemory |"
        "Select-Object DeviceLocator,BankLabel,Capacity,Speed,ConfiguredClockSpeed,"
        "SMBIOSMemoryType,Manufacturer,PartNumber,FormFactor |"
        "ConvertTo-Json -Compress"
    )
    try:
        concluido = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        bruto = (concluido.stdout or b"").decode("utf-8", "replace").strip()
    except Exception:
        return list(_MEMORY_INFO_CACHE["modules"])

    if not bruto:
        return list(_MEMORY_INFO_CACHE["modules"])
    try:
        dados = json.loads(bruto)
    except ValueError:
        return list(_MEMORY_INFO_CACHE["modules"])
    if isinstance(dados, dict):
        dados = [dados]
    if not isinstance(dados, list):
        return list(_MEMORY_INFO_CACHE["modules"])

    modulos: list[dict[str, Any]] = []
    for item in dados:
        if not isinstance(item, dict):
            continue
        capacidade = item.get("Capacity") or 0
        if not capacidade:
            continue
        tipo = _SMBIOS_MEMORY_TYPES.get(int(item.get("SMBIOSMemoryType") or 0), "")
        velocidade = int(item.get("ConfiguredClockSpeed") or 0) or int(item.get("Speed") or 0)
        forma = _MEMORY_FORM_FACTORS.get(int(item.get("FormFactor") or 0), "")
        modulos.append({
            "locator": str(item.get("DeviceLocator") or "").strip(),
            "bank": str(item.get("BankLabel") or "").strip(),
            "capacity_gb": round(float(capacidade) / (1024 ** 3), 1),
            "type": tipo,
            "speed": velocidade,
            "form_factor": forma,
            "manufacturer": str(item.get("Manufacturer") or "").strip(),
            "part": str(item.get("PartNumber") or "").strip(),
        })

    modulos.sort(key=lambda modulo: (modulo["locator"], modulo["bank"]))
    _MEMORY_INFO_CACHE["at"] = agora
    _MEMORY_INFO_CACHE["modules"] = modulos
    return list(modulos)


def windows_gpu_devices(known_names: Iterable[str] = ()) -> list[dict[str, Any]]:
    """GPUs que o LHM não expõe, com utilização e memória do Windows.

    Devolve o mesmo formato de ``lhm_gpu_values_by_device`` (``device_id``,
    ``name``, ``values``), pelo que o dashboard as trata como qualquer GPU.
    A temperatura não existe por via pública e fica ausente (N/D).
    """
    adapters = _dxgi_adapters()
    if not adapters:
        return []

    known = {str(name).strip().casefold() for name in (known_names or ()) if name}
    missing = [item for item in adapters if item["name"].casefold() not in known]
    if not missing:
        return []

    engines: dict[tuple[str, str], float] = {}
    for name, value in _pdh_counter_array(r"\GPU Engine(*)\Utilization Percentage"):
        match = re.search(r"luid_0x([0-9a-fA-F]{8})_0x([0-9a-fA-F]{8})", name)
        if not match:
            continue
        luid = f"{match.group(1).lower()}-{match.group(2).lower()}"
        engine = name.rsplit("engtype_", 1)[-1].lower() if "engtype_" in name else "other"
        engines[(luid, engine)] = engines.get((luid, engine), 0.0) + value

    memory: dict[str, dict[str, float]] = {}
    for key, path in (("dedicated", r"\GPU Adapter Memory(*)\Dedicated Usage"),
                      ("shared", r"\GPU Adapter Memory(*)\Shared Usage")):
        for name, value in _pdh_counter_array(path):
            match = re.search(r"luid_0x([0-9a-fA-F]{8})_0x([0-9a-fA-F]{8})", name)
            if not match:
                continue
            luid = f"{match.group(1).lower()}-{match.group(2).lower()}"
            memory.setdefault(luid, {})[key] = value

    devices = []
    for item in missing:
        luid = item["luid"]
        busiest = max((value for (key, _engine), value in engines.items() if key == luid),
                      default=None)
        usage = round(min(100.0, max(0.0, busiest)), 1) if busiest is not None else None
        used = memory.get(luid, {})
        shared_used = used.get("shared")
        dedicated_used = used.get("dedicated")
        slug = re.sub(r"[^a-z0-9]+", "-", item["name"].casefold()).strip("-") or "gpu"
        values: dict[str, Any] = {}
        if usage is not None:
            values["usage"] = usage
        # Numa iGPU o "VRAM" é maioritariamente memória do sistema: separar as duas
        # leituras evita mostrar 12 GB como se fosse memória dedicada da placa.
        if shared_used is not None and item["shared_mb"]:
            values["vram_shared"] = round(shared_used / (1024 * 1024), 1)
            values["vram_shared_total_gb"] = round(item["shared_mb"] / 1024, 2)
        if dedicated_used is not None and item["dedicated_mb"]:
            values["vram_dedicated"] = round(dedicated_used / (1024 * 1024), 1)
            values["vram_dedicated_total_gb"] = round(item["dedicated_mb"] / 1024, 2)
        devices.append({
            "device_id": f"/gpu-windows/{slug}",
            "name": item["name"],
            "values": values,
            "source": "windows",
        })
    return devices


def lhm_core_frequencies(
    snapshot: "SensorSnapshot",
    existing_keys: Iterable[str] = (),
) -> dict[str, dict[str, float]]:
    """Per-core clock from the new engine, using the key scheme the UI already has.

    LibreHardwareMonitor exposes one plain clock per physical core ("Core #1".."#N")
    plus an "(Effective)" variant, and one *load* per logical processor. HWiNFO names
    physical cores, so using the load sensors would shift every core by one thread.
    Only the plain clock sensors are used, and only when the counts match.
    """
    clocks: dict[int, float] = {}

    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "cpu":
            continue
        if str(meta.get("sensor_type", "")).casefold() != "clock":
            continue
        short_name = str(reading.name).split(" — ")[-1].strip()
        match = _LHM_PHYSICAL_CORE_CLOCK.match(short_name)
        if not match:
            continue
        clocks[int(match.group(1))] = float(reading.value)

    if not clocks or not any(clocks.values()):
        return {}

    indexes = sorted(clocks)
    keys = [str(key) for key in existing_keys]
    if keys:
        ordered_keys = sorted(keys, key=lambda key: int(re.sub(r"\D", "", key) or 0))
        if len(ordered_keys) != len(indexes):
            return {}
    else:
        ordered_keys = [f"C{index - 1}" for index in indexes]

    return {"core_freqs": {key: clocks[index] for key, index in zip(ordered_keys, indexes)}}


def lhm_core_usage(
    snapshot: "SensorSnapshot",
    existing_keys: Iterable[str] = (),
) -> dict[str, dict[str, Any]]:
    """Per-core utilisation from LHM logical-processor loads.

    Returns averaged ``core_usage`` per physical core (backward compatible) and,
    when thread pairing is known, ``core_thread_usage`` with both logical-thread
    loads per core so the UI can render split bars: ``{key: [t0, t1]}``.
    """
    plain_loads: dict[int, float] = {}
    thread_loads: dict[int, list[tuple[int, float]]] = {}

    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "cpu":
            continue
        if str(meta.get("sensor_type", "")).casefold() != "load":
            continue
        short_name = str(reading.name).split(" — ")[-1].strip()
        match = re.match(
            r"^cpu\s+core\s*#?\s*(\d+)(?:\s+thread\s*#?\s*(\d+))?$",
            short_name,
            re.IGNORECASE,
        )
        if not match:
            continue
        value = float(reading.value)
        if match.group(2) is None:
            plain_loads[int(match.group(1))] = value
        else:
            thread_loads.setdefault(int(match.group(1)), []).append(
                (int(match.group(2)), value)
            )

    if thread_loads:
        # Intel Hyper-Threading: o LHM chama a cada processador logico
        # "CPU Core #1 Thread #2", por isso agrupamos por core e promediamos.
        cores = sorted(thread_loads)
        keys = [str(key) for key in existing_keys]
        if keys:
            ordered_keys = sorted(keys, key=lambda key: int(re.sub(r"\D", "", key) or 0))
        else:
            ordered_keys = [f"C{i}" for i in range(len(cores))]
        if len(ordered_keys) != len(cores):
            return {}
        values: list[float] = []
        grouped_usage: dict[str, list[float]] = {}
        for key, core_index in zip(ordered_keys, cores):
            per_thread = [value for _, value in sorted(thread_loads[core_index])]
            grouped_usage[key] = per_thread
            values.append(sum(per_thread) / len(per_thread))
        return {
            "core_usage": {key: value for key, value in zip(ordered_keys, values)},
            "core_thread_usage": grouped_usage,
        }

    loads = plain_loads

    if not loads:
        return {}

    indexes = sorted(loads)
    keys = [str(key) for key in existing_keys]
    if keys:
        ordered_keys = sorted(keys, key=lambda key: int(re.sub(r"\D", "", key) or 0))
    else:
        ordered_keys = [f"C{i}" for i in range(max(1, len(indexes) // 2))]

    thread_usage: dict[str, list[float]] = {}
    if len(indexes) == 2 * len(ordered_keys):
        # Threads of one core are adjacent: (1,2) -> core 0, (3,4) -> core 1, ...
        values = []
        for i, key in enumerate(ordered_keys):
            t0 = loads[indexes[2 * i]]
            t1 = loads[indexes[2 * i + 1]]
            thread_usage[key] = [t0, t1]
            values.append((t0 + t1) / 2.0)
    elif len(indexes) == len(ordered_keys):
        values = [loads[index] for index in indexes]
        for key, index in zip(ordered_keys, indexes):
            thread_usage[key] = [loads[index]]
    else:
        return {}

    result: dict[str, dict[str, Any]] = {
        "core_usage": {key: value for key, value in zip(ordered_keys, values)}
    }
    if thread_usage:
        result["core_thread_usage"] = thread_usage
    return result


_GPU_KEYS_BY_SENSOR = {
    ("temperature", "gpu core"): "temp",
    ("temperature", "gpu hot spot"): "hotspot",
    ("temperature", "gpu hotspot"): "hotspot",
    ("temperature", "gpu junction"): "hotspot",
    ("temperature", "gpu memory"): "vram_temp",
    ("temperature", "gpu memory junction"): "vram_temp",
    ("temperature", "gpu vram"): "vram_temp",
    ("load", "gpu core"): "usage",
    ("clock", "gpu core"): "clock",
    ("clock", "gpu clock"): "clock",
    ("clock", "gpu soc"): "clock",
    ("clock", "gpu shader"): "clock",
    ("clock", "gpu memory"): "vram_clock",
    ("power", "gpu package"): "power",
    ("power", "gpu core"): "power",
    ("smalldata", "gpu memory used"): "vram_usage",
    ("smalldata", "gpu memory total"): "vram_total_mb",
    ("data", "gpu memory used"): "vram_usage",
    ("data", "gpu memory total"): "vram_total_mb",
}


def _classify_gpu_reading(sensor_type: str, short_name: str) -> str | None:
    key = _GPU_KEYS_BY_SENSOR.get((sensor_type, short_name))
    if key:
        return key
    name = short_name
    if sensor_type == "temperature":
        if "hot" in name or "junction" in name:
            return "hotspot"
        if "vram" in name or ("memory" in name and "core" not in name):
            return "vram_temp"
        if "core" in name or name in {"gpu", "edge", "gpu temperature"}:
            return "temp"
        return "temp"
    if sensor_type == "load":
        if "memory" in name or "vram" in name:
            return None
        if "core" in name or name in {"gpu", "gpu total", "gpu d3d"}:
            return "usage"
        return "usage"
    if sensor_type == "clock":
        if "memory" in name or "vram" in name:
            return "vram_clock"
        if "core" in name or "shader" in name or "soc" in name or "graphics" in name or name in {"gpu", "gpu clock"}:
            return "clock"
        return "clock"
    if sensor_type == "power":
        if "total" in name or "package" in name or "board" in name or "core" in name or name == "gpu power":
            return "power"
        return "power"
    if sensor_type in {"smalldata", "data"}:
        if "memory" in name and "used" in name:
            return "vram_usage"
        if "memory" in name and "total" in name:
            return "vram_total_mb"
        if "vram" in name and "used" in name:
            return "vram_usage"
        if "vram" in name and "total" in name:
            return "vram_total_mb"
    if sensor_type == "load" and "controller" in name:
        return None
    return None


def _gpu_values_from_readings(readings: list["SensorReading"]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    fallback: dict[str, float] = {}
    candidates: dict[str, list[tuple[str, float]]] = {}

    for reading in readings:
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        sensor_type = str(meta.get("sensor_type", "")).casefold()
        raw_name = str(reading.name)
        short_name = raw_name
        for sep in (" — ", " – ", " - ", "/"):
            if sep in short_name:
                short_name = short_name.split(sep)[-1]
        short_name = short_name.strip().casefold()
        key = _classify_gpu_reading(sensor_type, short_name)
        if key is None:
            fallback.setdefault(sensor_type, float(reading.value))
            continue
        candidates.setdefault(key, []).append((short_name, float(reading.value)))

    # Prefer more specific names when multiple sensors map to same key
    priority = {
        "temp": ("gpu core", "edge", "gpu temperature", "gpu"),
        "hotspot": ("gpu hot spot", "gpu hotspot", "hot spot", "junction", "gpu junction"),
        "vram_temp": ("gpu memory junction", "gpu memory", "vram", "memory"),
        "usage": ("gpu core", "gpu d3d", "gpu total", "gpu"),
        "clock": ("gpu core", "gpu clock", "graphics", "shader", "soc"),
        "vram_clock": ("gpu memory", "memory", "vram"),
        "power": ("gpu package", "gpu total", "board", "gpu core", "gpu power"),
        "vram_usage": ("gpu memory used", "memory used", "vram used"),
        "vram_total_mb": ("gpu memory total", "memory total", "vram total"),
    }
    for key, items in candidates.items():
        prefs = priority.get(key, ())
        chosen = None
        for pref in prefs:
            for name, val in items:
                if pref in name:
                    chosen = val
                    break
            if chosen is not None:
                break
        if chosen is None:
            chosen = items[0][1]
        values[key] = chosen

    # Generic fallbacks only if nothing specific found
    if "temp" not in values and "temperature" in fallback:
        values["temp"] = fallback["temperature"]
    if "usage" not in values and "load" in fallback:
        values["usage"] = fallback["load"]
    if "clock" not in values and "clock" in fallback:
        values["clock"] = fallback["clock"]

    if "vram_usage" in values:
        # LHM usually reports SmallData in MB for GPU memory
        values["vram_unit"] = "MB"
    total_mb = values.pop("vram_total_mb", None)
    if total_mb:
        values["vram_total_gb"] = total_mb / 1024.0
    return values


_GPU_LIVE_KEYS = ("temp", "hotspot", "vram_temp", "clock", "vram_clock", "power")


def gpu_values_are_live(values: Mapping[str, Any]) -> bool:
    """True when a GPU still reports at least one physical sensor.

    A card disabled in the Windows Device Manager remains enumerated by LHM
    but loses its temperature, clock, fan, voltage and power channels. Load
    and memory channels keep answering with zeros, so checking "any value"
    kept a ghost card alive. Only a positive physical reading counts.
    """
    for key in _GPU_LIVE_KEYS:
        value = values.get(key)
        if value is None:
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(numeric) and numeric > 0:
            return True
    return False


def lhm_gpu_values(snapshot: "SensorSnapshot") -> dict[str, Any]:
    """GPU fields for the primary GPU (backward compatible)."""
    all_gpus = lhm_gpu_values_by_device(snapshot)
    if not all_gpus:
        return {}
    return dict(all_gpus[0].get("values") or {})


def lhm_gpu_values_by_device(snapshot: "SensorSnapshot") -> list[dict[str, Any]]:
    """Per-GPU dashboard fields, grouped by hardware device.

    Returns a list ordered by device identifier/name, each item containing
    ``device_id``, ``name`` and ``values``. Used to support systems with
    multiple GPUs while keeping ``lhm_gpu_values()`` as primary-GPU compat.
    """
    grouped: dict[str, dict[str, Any]] = {}
    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if not str(meta.get("hardware_type", "")).casefold().startswith("gpu"):
            continue
        device_id = str(reading.device_id or meta.get("hardware_identifier") or "").strip()
        if not device_id:
            continue
        entry = grouped.setdefault(device_id, {
            "device_id": device_id,
            "name": str(meta.get("hardware_name") or reading.device_id or device_id),
            "_readings": [],
        })
        entry["_readings"].append(reading)

    results: list[dict[str, Any]] = []
    for device_id in sorted(grouped):
        entry = grouped[device_id]
        values = _gpu_values_from_readings(entry.pop("_readings"))
        if not values or not gpu_values_are_live(values):
            # Disabled/removed GPU: LHM keeps the device but the physical
            # channels are gone. Do not report it as a detected card.
            continue
        entry["values"] = values
        results.append(entry)
    return results


_DIMM_TEMPERATURE = re.compile(r"^dimm\s*#?\s*(\d+)$", re.IGNORECASE)


def lhm_ram_values(snapshot: "SensorSnapshot") -> dict[str, Any]:
    """DIMM temperatures from the new engine, in the shape the dashboard expects.

    The dashboard consumes ``ram_temps`` as a list of ``(name, value)`` tuples.
    Usage and total already come from the Windows API, so only the temperatures
    need migrating.
    """
    dimms: list[tuple[int, str, float]] = []

    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "memory":
            continue
        if str(meta.get("sensor_type", "")).casefold() != "temperature":
            continue
        short_name = str(reading.name).split(" — ")[-1].strip()
        match = _DIMM_TEMPERATURE.match(short_name)
        if not match:
            continue  # ignora limites e resolução
        dimms.append((int(match.group(1)), short_name, float(reading.value)))

    # Uso e total vem do dispositivo "Total Memory" (Data em GB, Load em %).
    usage: dict[str, float] = {}
    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "memory":
            continue
        hardware_name = str(meta.get("hardware_name", "")).casefold()
        if "total memory" not in hardware_name:
            continue
        short_name = str(reading.name).split(" — ")[-1].strip().casefold()
        value = float(reading.value)
        if short_name == "memory used":
            usage["ram_used_gb"] = value
        elif short_name == "memory available":
            usage["ram_available_gb"] = value
        elif short_name == "memory":
            usage["ram_usage_pct"] = value

    if "ram_used_gb" in usage and "ram_available_gb" in usage:
        usage["ram_total_gb"] = usage["ram_used_gb"] + usage["ram_available_gb"]
    usage.pop("ram_available_gb", None)

    if not dimms and not usage:
        return {}
    values: dict[str, Any] = {}
    if dimms:
        dimms.sort(key=lambda item: item[0])
        values["ram_temps"] = [(name, value) for _, name, value in dimms]
    values.update(usage)
    return values


_NETWORK_NOISE_TOKENS = (
    "virtualbox", "light-weight", "lightweight", "ndis", "filter",
    "bluetooth", "loopback", "wan miniport", "pseudo", "npcap",
    "vethernet", "hyper-v", "km-test", "tap-windows", "openvpn",
    "zerotier", "tailscale", "wireguard", "tunnel",
)
_NETWORK_SPEED_UNITS = {"b/s": 1.0, "kb/s": 1e3, "mb/s": 1e6, "gb/s": 1e9,
                        "kib/s": 1024.0, "mib/s": 1024.0 ** 2, "gib/s": 1024.0 ** 3}
_NETWORK_DATA_UNITS = {"kb": 1e-6, "mb": 1e-3, "gb": 1.0, "tb": 1e3,
                       "kib": 1.0 / (1024.0 ** 2), "mib": 1.0 / 1024.0,
                       "gib": 1.0, "tib": 1024.0}


def is_virtual_network_name(name: str) -> bool:
    """True para filtros/adaptadores virtuais que o LHM expõe mas não são NICs reais."""
    low = str(name or "").casefold()
    return (any(token in low for token in _NETWORK_NOISE_TOKENS)
            or low.endswith("-0000"))


def _network_reading_number(reading, units):
    try:
        numeric = float(reading.value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    unit = str(reading.unit or "").strip().casefold()
    return numeric * units.get(unit, 1.0)


def lhm_network_values(snapshot: "SensorSnapshot") -> dict[str, Any]:
    """Resumo de rede (velocidades/trafego/utilizacao) a partir do snapshot LHM.

    Ignora adaptadores virtuais/filtros (VirtualBox NDIS, WAN Miniport, etc.) e
    escolhe o adaptador ativo como principal; as velocidades e o trafego sao
    somados entre os adaptadores fisicos restantes.
    """
    adapters: dict[str, dict[str, Any]] = {}
    for reading in snapshot.readings.values():
        if reading.status != SensorState.AVAILABLE or reading.value is None:
            continue
        meta = reading.metadata or {}
        if str(meta.get("hardware_type", "")).casefold() != "network":
            continue
        hardware_name = str(meta.get("hardware_name") or "").strip()
        if not hardware_name:
            continue
        device_id = str(getattr(reading, "device_id", "") or
                        meta.get("hardware_device_id") or hardware_name)
        entry = adapters.setdefault(device_id, {
            "device_id": device_id,
            "name": hardware_name,
            "download_bps": None,
            "upload_bps": None,
            "utilization_pct": None,
            "downloaded_gb": None,
            "uploaded_gb": None,
        })
        short = str(reading.name or "").split(" — ")[-1].strip().casefold()
        if short == "download speed":
            entry["download_bps"] = _network_reading_number(reading, _NETWORK_SPEED_UNITS)
        elif short == "upload speed":
            entry["upload_bps"] = _network_reading_number(reading, _NETWORK_SPEED_UNITS)
        elif short == "network utilization":
            entry["utilization_pct"] = _network_reading_number(reading, {})
        elif short == "data downloaded":
            entry["downloaded_gb"] = _network_reading_number(reading, _NETWORK_DATA_UNITS)
        elif short == "data uploaded":
            entry["uploaded_gb"] = _network_reading_number(reading, _NETWORK_DATA_UNITS)

    def _is_active(entry: dict[str, Any]) -> bool:
        return any(float(entry.get(field) or 0.0) > 0.0 for field in (
            "download_bps", "upload_bps", "utilization_pct",
            "downloaded_gb", "uploaded_gb"))

    all_entries = list(adapters.values())
    physical = [entry for entry in all_entries
                if not is_virtual_network_name(entry["name"]) and _is_active(entry)]
    if not physical:
        physical = [entry for entry in all_entries
                    if not is_virtual_network_name(entry["name"])]
    selected = physical[:1] if physical and not any(_is_active(e) for e in physical) else (physical or all_entries[:1])
    if not selected:
        return {}

    def _score(entry):
        return (
            float(entry.get("download_bps") or 0.0) + float(entry.get("upload_bps") or 0.0),
            float(entry.get("downloaded_gb") or 0.0) + float(entry.get("uploaded_gb") or 0.0),
        )

    primary = max(selected, key=_score)

    def _total(field):
        values = [entry[field] for entry in selected if entry.get(field) is not None]
        return float(sum(values)) if values else None

    utilization_values = [entry["utilization_pct"] for entry in selected
                          if entry.get("utilization_pct") is not None]
    return {
        "name": primary["name"],
        "download_bps": _total("download_bps"),
        "upload_bps": _total("upload_bps"),
        "downloaded_gb": _total("downloaded_gb"),
        "uploaded_gb": _total("uploaded_gb"),
        "utilization_pct": max(utilization_values) if utilization_values else None,
        "adapter_count": len(selected),
        "adapters": [entry["name"] for entry in selected],
    }
