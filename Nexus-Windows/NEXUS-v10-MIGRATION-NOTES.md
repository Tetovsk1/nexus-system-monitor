# Nexus Pulse — v10.0 migration notes

## Baseline and release line

- Reference build: `NexusSystemMonitor-v9.0-Beta4.1.pyw`.
- v9.0 Beta 4.1 remains the rollback/reference build and has not been modified.
- Alpha 1 introduced the provider-independent sensor contract and a temporary legacy adapter (removed in Alpha 3.1).
- Alpha 2 added the Nexus-managed LibreHardwareMonitor process provider and .NET bridge.
- Alpha 3 adds hardware inventory, capability and sensor-quality models, parent-device relationships, stronger bridge diagnostics and a privacy-conscious diagnostic report.
- Alpha 3.1 completes the migration: the Nexus engine is the only dashboard source, and the splash covers the whole hardware detection and first reading.
- The visual layout is unchanged; the data acquisition path is now 100% engine-driven.

## Alpha 1 — sensor foundation

1. Added `nexus_sensor_engine.py`, independent from Qt and hardware vendors.
2. Defined normalized readings, snapshots, provider status and provider orchestration.
3. Added `snapshot_from_legacy_data` to adapt the Beta 4.1 payload without changing the dashboard contract. This adapter and its tests were removed in Alpha 3.1.

## Alpha 2 — autonomous LHM acquisition

1. Added `LibreHardwareMonitorProcessProvider` and a headless .NET bridge using `LibreHardwareMonitorLib` 0.9.6.
2. Added JSON Lines snapshots and background stdout acquisition.
3. Added helper lifecycle handling and raw LHM observations alongside the established HWiNFO64 path.
4. Kept the current dashboard payload and widget layout unchanged.
5. On a Ryzen 7 5800X test PC, installing PawnIO enabled additional CPU readings that previously returned zero. This is a result for that machine, not a universal requirement for all computers.

## Alpha 3 — universal hardware inventory and normalized capability model

1. Added `HardwareDevice`, an inventory record independent of sensor readings. Devices with zero sensors are retained.
2. Added `CapabilityStatus` and `CapabilityManager`, with observed states for CPU, GPU, motherboard/SuperIO, memory, storage, network, cooling and power-monitor categories.
3. Added explicit sensor states: `AVAILABLE`, `UNAVAILABLE`, `UNSUPPORTED`, `STALE`, `SUSPECT`, `ERROR` and `NOT_DETECTED`.
4. Preserved valid zero readings; missing values remain `None` and unavailable. Stale readings retain the last numeric value but are not marked usable.
5. Added conservative plausibility checks for generic measurement ranges. No motherboard-specific sensor labels are inferred.
6. Changed ambiguous LHM `Factor` units to `native`; a sensor explicitly named with FPS receives `FPS`. Existing `Data` and `SmallData` unit handling was retained.
7. Added bridge protocol v2 `parentIdentifier` so the hardware tree can be reconstructed and SuperIO/LPC devices can be associated with their parent motherboard. Python continues to accept protocol v1.
8. Added independent stderr capture, first-snapshot readiness, provider health reporting, stale-state handling and inventory-change diagnostics.
9. Added a privacy-conscious JSON diagnostic report function that omits raw hardware identifiers and raw sensor values.
10. Expanded automated coverage for inventory, relationships, statuses, units, diagnostics, process lifecycle, stderr capture, stale snapshots, v1 compatibility and provider isolation.

## Alpha 3.1 — engine-only dashboard and covered startup

1. `BackendRuntime._read_and_emit` builds the dashboard payload exclusively from the engine snapshot: `lhm_dashboard_values`, `lhm_core_frequencies`, `lhm_core_usage`, `lhm_gpu_values_by_device`/`lhm_gpu_values` and `lhm_ram_values`, plus the liquidctl Kraken status.
2. Removed from the runtime path: HWiNFO shared-memory reads, `_detect_hwinfo`, DXGI adapter VRAM queries, `Get-CimInstance Win32_PhysicalMemory` slot labels and the physical-core/dimm WMI probes.
3. Removed `NEXUS_DASHBOARD_SOURCE` and `NEXUS_LHM_COMPARE`. The engine is the default and the comparison CSV writers were deleted. `snapshot_from_legacy_data` and `_add_legacy_reading` were removed from the engine.
4. CPU/GPU names and the physical core count now come from the engine hardware inventory. RAM totals come from the LHM "Total Memory" device; DIMM labels keep the LHM numbering (`DIMM #n`).
5. Startup: `NexusPreview` is constructed while the splash is visible and stays hidden until the first `bridge_readings` payload. The splash receives engine progress (`engine_connecting`, `detecting_sensors`, `engine_inventory`, `engine_ready`). A 60 s timeout and a backend error both reveal the window as a safety net.
6. Opening the app: `ABRIR-NEXUS.vbs` (or the `Nexus Pulse.lnk` shortcut created by the installer) launches `pythonw.exe` directly with no console window and no environment variables. The legacy `ABRIR-NEXUS-LHM.bat` launchers were removed.
7. `sensor_snapshot` now carries the engine snapshot itself (inventory, capabilities and normalized readings) instead of the legacy adaptation.

### Bridge binary and rebuild requirement

The package retains the previously built self-contained `NexusLhmBridge.exe` (protocol v1) for backward-compatible startup. The updated C# source and build script implement protocol v2. The build environment used for this Alpha 3 package does not have the .NET SDK, so the updated C# helper could not be compiled here. To enable parent-device relationships, rebuild the helper on Windows with the .NET 10 SDK by running:

```powershell
cd tools\NexusLhmBridge
.\Build-LhmBridge.ps1
```

The script replaces `dependencies\librehardwaremonitor\NexusLhmBridge.exe`. Until rebuilt, the Python provider accepts the v1 executable, but parent-device associations are not available.

## Beta 4 — visual and UX overhaul

1. Design tokens (`BG`, `SURFACE`, `CARD_BG`, `ACCENT`, `ACCENT_2`, `GOOD`, `WARN`, `CRIT`, `RADIUS`) plus a single generated QSS in `NexusPreview._stylesheet()`. The legacy theme names are kept so existing configs and the colour editor keep working.
2. Shell: branded header (`BrandMark`), version chip, live status pill and section navigation with `Ctrl+1`…`Ctrl+5`. `Dashboard.set_focus()` shows one section full width and restores the grid on Overview; the header hides its text at narrow widths.
3. Cards: rounded glass surfaces with a subtle gradient, hover border, drop shadow, accent dot and context menus. Two-column cards stretch to the row height.
4. Data visualisation: `Sparkline` (QPainter, 90 samples ≈ 3 minutes) for CPU temperature, GPU temperature, liquid temperature and RAM usage. `QtStatRow` renders values as rich text (large number + discreet unit) without changing the payload.
5. Menus: quick `…` menu (settings, advanced settings, what's new, back to overview, log folder) and per-card menus; "What's new" opens the advanced dialog on the changelog.
6. Dialogs: `SettingsDialog`, `AdvancedSettingsDialog`, `CardFontDialog`, `CardMetricVisibilityDialog`, `LedColorsDialog` and `FanCurveDialog` use a shared header, sidebar navigation (`_SidebarTabs`) and primary/secondary buttons. The old vertical QTabWidget (rotated, illegible labels) was removed.
7. Splash: translucent rounded panel with brand mark, version chip and an animated gradient bar; the main window fades in over 280 ms.
8. Palette migration: `theme.palette_version = 2`; only values that still match the old defaults are replaced, so user-picked colours survive.

## Current data model

- `SensorReading`: normalized value, unit, source, timestamp, device reference, metadata and explicit state.
- `HardwareDevice`: device identity, type, source, parent relationship, related logical device and sensor count.
- `CapabilityStatus`: whether a category is observed as available, unavailable or not detected, plus device/sensor counts.
- `ProviderStatus`: initialization, health, last successful snapshot, last error and bounded diagnostic messages.
- `SensorSnapshot`: readings, devices, capabilities and provider states in schema version 2.

The raw LHM identifiers remain available in the in-memory snapshot for stable correlation, but the diagnostic export omits them by default.

## Known limitations / not yet migrated

- The dashboard is fully engine-driven. HWiNFO64, DXGI and WMI/PowerShell are no longer read at runtime; the legacy tkinter-era helpers still present in the `.pyw` are dead code and can be deleted in a later cleanup.
- CPU fan RPM and RAM power are not mapped yet: LHM exposes generic SuperIO fan headers, and guessing "Fan #1" as the CPU fan would show the wrong sensor. Those two metrics display N/A until a validated mapping exists.
- Hardware inventory and capabilities are exposed in `sensor_snapshot`; the Beta 4 UI surfaces it through section navigation and sparklines, but there is no dedicated hardware inventory screen yet.
- Protocol-v2 parent relationships require rebuilding the bundled helper as described above.
- The current generic plausibility checks are deliberately conservative; motherboard-specific voltage/fan/temperature labels require validated profiles and must not be guessed from generic sensor names.
- AMD ADLX and NVIDIA NVAPI/NVML are not integrated yet; they remain later provider evaluations.
- Real validation on additional target PCs (laptop and desktop hardware) remains required.

## Verification performed for Alpha 3 / Beta 4

- Python syntax compilation succeeded for the application, engine and tests.
- 72 automated tests passed in the current workspace (`python -m unittest discover -s tests -v`), including subprocess/integration coverage across dashboard migration, network filtering, recovery, sanity rules, sensor engine contracts and service-provider transport.
- Qt smoke test against the real bridge: the window stayed hidden until the first engine payload, then showed 8 cores, CPU temperature/power, RAM usage/DIMM temperatures and only the live RX 6650 XT card.
- Beta 4 UI smoke tests at 700, 1000 and 1280 px: section navigation and visibility, live pill, sparklines, card context menus, quick menu (texts asserted), settings/advanced/card/LED dialogs rendered and the changelog tab opened.
- Palette migration verified against an existing configuration: old defaults replaced, `palette_version` written, custom colours untouched.
- C# protocol-v2 source was reviewed but not recompiled in this pass; rebuild with `tools\NexusLhmBridge\Build-LhmBridge.ps1` when bridge changes are required.
- GUI launch on the desktop and validation on the other target PCs remain required.

## Licensing and dependencies

- `LibreHardwareMonitorLib` NuGet dependency: `0.9.6`.
- Upstream tag: `v0.9.6`.
- License: MPL-2.0. Before public distribution of the compiled bridge, include the exact `LICENSE` and `THIRD-PARTY-NOTICES.txt` from the pinned tag and preserve notices for bundled dependencies.
- Upstream: https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/tree/v0.9.6
- NuGet: https://www.nuget.org/packages/LibreHardwareMonitorLib/0.9.6
