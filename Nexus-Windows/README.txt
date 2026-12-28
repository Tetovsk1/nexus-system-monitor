Nexus Pulse — v0.1 Pre-Release R21.1
=====================================

Windows hardware monitor built with Python and PySide6.

QUICK START
  1. Install Python 3.11-3.15 and PySide6:
       python -m pip install -r requirements.txt
  2. Run the app with no console window using ABRIR-NEXUS.vbs, or:
       pythonw.exe NexusPulse.pyw
  3. For CPU temperature, per-core clocks, CPU package power and motherboard
     sensors, install PawnIO 2.2.0 from https://pawnio.eu and restart the
     NexusLhmBridge service if it is running. VBS/HVCI may stay enabled.

  The Windows installer (NexusPulse-Installer-<version>.exe) is published on
  the GitHub Releases page. It installs the app, the NexusLhmBridge service,
  shortcuts and, when missing, Python, PySide6 and PawnIO.

Main application:
  NexusPulse.pyw

Python sensor engine:
  nexus_sensor_engine.py

Update manifest signing / verification (Ed25519, stdlib only):
  nexus_update_crypto.py

Direct launcher (no console, no environment variables):
  ABRIR-NEXUS.vbs

Automated tests:
  tests\test_sensor_engine.py (unittest discover in tests\)

Installer languages (R21): English (fallback), Português, Français, Deutsch,
Español — all custom messages and [Code] messages are localised.

Internal LibreHardwareMonitor bridge source:
  tools\NexusLhmBridge\NexusLhmBridge.csproj
  tools\NexusLhmBridge\Program.cs
  tools\NexusLhmBridge\Build-LhmBridge.ps1

Keep the .pyw and nexus_sensor_engine.py in the same folder.

SENSOR SOURCE
  The Nexus engine is the only dashboard source. HWiNFO64, DXGI adapter
  queries and WMI/PowerShell detection were removed from the runtime path.
  The engine talks to NexusLhmBridge (Windows service pipe, or an elevated
  process fallback) and exposes the normalized snapshot consumed by the
  dashboard. There are no NEXUS_DASHBOARD_SOURCE/NEXUS_LHM_COMPARE switches.

USER INTERFACE (Beta 4)
  The app uses a dark "glass" design system built entirely with Qt Style
  Sheets and QPainter; there are no new dependencies.
    - Branded header with version, live status pill and section navigation:
      Overview / Cooling / CPU / GPU / Memory / Network / Disk / category tabs
      (Redes, Discos, Placa-mãe, Ventoinhas, Outros) / Sensors. At narrow
      widths the brand text and pill hide first and the tabs wrap instead of
      clipping their labels (R21).
    - Choosing a section shows that card full width + its detail panel;
      Overview restores the "Grid Style" layout (two independent vertical
      columns, equal widths, balanced by estimated height, uniform 8 px
      spacing). Narrow windows (< 800 px) or the single-column option use a
      single stack. The visible option is Grid Style / Estilo Grelha / Style
      Grille / Rasterstil / Estilo Cuadrícula while the internal value stays
      "2x2". Collapsing/expanding a card is local and never rebuilds the
      dashboard or reapplies settings (R21).
    - Overview cards show concise type-specific summaries; the full sensor
      detail appears only in the device/category tab. Built-in Network and
      Disk C: tabs show the complete NIC/storage detail (R21).
    - Sensors uses an adaptive group grid (1/2/3+ columns, 220-260 px minimum),
      elided sensor names with full tooltips, equal device columns (single
      column on narrow windows) and hides virtual/inactive adapters behind a
      discreet "Other adapters" toggle (R21).
    - Sparklines (~3 minutes) for CPU temperature, GPU temperature, liquid
      temperature and RAM usage.
    - Quick "…" menu (settings, advanced settings, tour, updates, log folder)
      and per-card context menus.
    - First-run tour (repeatable from the "…" menu) and accent-colour presets;
      numeric values use the chosen accent, turning amber/red only as alerts.
    - Sensor panels in two columns with category chips and search; the Memory tab
      shows a compact summary instead of raw SPD timings.
    - The Cooling tab keeps the watercooler card and adds a separate lighting
      card below it: 20 effect cards with thumbnails; opening one shows an
      animated preview, description, colour rules and the current
      zone/speed/direction, with Apply and Colours actions. The gallery only
      appears in the Cooling tab, and only when a Kraken is detected.
    - Sensors tab: "Adicionar card" button opens a list of selectable
      devices (network NICs, disks); choosing one adds a card to the overview
      showing that device's sensors. Devices appear grouped together.
    - GPU/Memory sections show one card per device/part (GPU cards stay
      separate, matching their real hardware), and the Sensors tab lists
      every reading with device grouping, search and category chips.
    - With air cooling, the Cooling tab hides pump/liquid/effects and lists the
      motherboard fan RPMs; fan-curve control stays unavailable unless a
      supported controller is present.
    - Settings and all dialogs use a sidebar navigation with consistent
      primary/secondary buttons.
  Existing configurations keep their custom colours; only the old default
  palette is migrated to the new one.

UNAVAILABLE READINGS
  A reading that does not exist is never presented as a measurement:
    - Dashboard rows show "N/D" with a tooltip explaining why; the tooltip is
      cleared when the value returns.
    - Sensor explorer badges: SUSP (suspect), STALE, N/D (unavailable),
      N/S (unsupported) and ERR (error); AVAILABLE readings have no badge.
    - 0.0 W from CPU/GPU power sensors is UNAVAILABLE (validation_code
      "zero_power_reading"): without MSR access, LibreHardwareMonitor returns
      zero instead of a measurement.

PAWNIO (REQUIRED FOR CPU TEMPERATURE, CLOCKS AND POWER)
  LibreHardwareMonitor 0.9.6 replaced WinRing0 with PawnIO, a signed universal
  kernel driver (https://pawnio.eu). LibreHardwareMonitor.exe installs it on
  first run; LibreHardwareMonitorLib (used by NexusLhmBridge) does not, so the
  driver must already be present. Without it every MSR/EC reading is zero:
  CPU temperature, per-core clocks, CPU package power and motherboard sensors.
  Tested with PawnIO 2.2.0 on a test laptop with VBS enabled: 147 -> 209 sensors,
  51 C, 4.00 GHz per core and 13.2 W. Restart the NexusLhmBridge service after
  installing PawnIO. VBS/HVCI do not need to be disabled.
  The installer lists a checked task (checked by default, "Install the PawnIO
  driver - required for CPU temperature, power and clocks") and installs PawnIO
  silently and automatically with the official signed setup (PawnIO_setup.exe
  -install -silent, downloaded over HTTPS by the Inno Setup engine with a pinned
  SHA256). The PawnIO installer window is never shown and setup continues even
  if the driver cannot be installed. When it is missing the CPU card shows
  "PawnIO missing - install from pawnio.eu" (localised in PT/EN/FR/DE/ES).
  Per-core clocks have a driver-free fallback: the Windows performance counter
  "% Processor Performance" multiplied by the base clock (PDH). Temperature and
  package power still require the driver.

INITIAL SETUP (first run, repeatable from Settings)
  A five-step wizard runs after the tour:
    1. Language and appearance (background preset + accent colour).
    2. Graphics cards: untick the ones to hide (e.g. the integrated GPU on a
       laptop with a dedicated card). The list comes from the device inventory
       (stable), with a Refresh button and automatic retry while it is empty;
       choices are stored by the reading device_id, so nothing shifts.
    3. Display: layout, interface scale, C/F and which cards are visible.
    4. System: start with Windows, tray icon (recreated on every launch), tray
       temperature and a warning when the CPU crosses its critical limit (at
       most once every 10 min). Since R21 these four options are enabled by
       default for new installs and migrated configs (with a backup); they can
       be unchecked in Settings.
    5. Quick diagnostics: CPU, RAM, detected GPUs and PawnIO status, with a
       shortcut to install PawnIO and to open the Sensors tab.
  Choices live in ui.hidden_gpus, ui.hidden_cards, ui.tray_enabled,
  ui.tray_temperature, ui.notify_critical and start_with_windows. Skipping the
  wizard marks it as seen, so it does not reappear on every start.

GRAPHICS CARDS THE ENGINE CANNOT READ
  Some iGPUs (e.g. Intel UHD 630 on Gen9) are present in Windows and flagged as
  hybrid, but LibreHardwareMonitor still does not expose them. Nexus Pulse now
  enumerates DXGI adapters and, for any GPU missing from the engine, reads the
  Windows performance counters:
    - usage: busiest GPU engine (%%), aggregated per adapter LUID
    - shared VRAM: used and total (system memory), in its own row
    - dedicated VRAM: used and total (BIOS-reserved), in its own row
    - temperature/clock/power: no public API for these iGPUs, so the rows
      disappear after three readings instead of showing permanent N/D
  The device id is stable (/gpu-windows/<slug>), so hiding it in the wizard works
  like any other GPU. Duplicates are avoided by matching names against the engine
  inventory.
  Memory values below 1 GB are shown in MB (e.g. 288 MB / 11.92 GB, 0 MB / 123 MB),
  with the used and total sides formatted independently.
  Rows whose sensor never delivers a value are hidden after three readings and
  the card reflows, so no space is wasted on permanent N/D (this also applies to
  dedicated cards without VRAM temperature or power sensors).

MEMORY MODULES
  The Memory card shows the RAM type and speed (e.g. DDR4-2400) and one row per
  installed module with its real capacity, even on laptops where the SPD/SMBus
  does not expose DIMM temperatures. Data comes from Win32_PhysicalMemory via CIM
  (one query cached for an hour, so polling stays cheap). When a DIMM temperature
  exists it appears in the same row; otherwise the row shows a dash. Custom names
  from Settings are respected.

SENSORS SECTION
  The "Sensors" tab lists every reading the engine exposes, grouped by device:
  fans (RPM and control %), disks (activity, temperature, used space), network
  throughput, motherboard/SuperIO voltages and temperatures, memory and cooler.
  Category chips and a search box filter the list. The CPU, GPU, Cooling and
  Memory sections show the same table pre-filtered to that category.

INSTALLER
  The Windows installer (Inno Setup 6) is published on the GitHub Releases
  page and its script is not part of this repository. The application can also
  be run directly from the project folder (pythonw.exe NexusPulse.pyw or
  ABRIR-NEXUS.vbs) with Python 3.11+, pyside6-essentials and the
  NexusLhmBridge service.

UPDATES
  To publish an update, create NexusUpdate-<version>.zip + update.json
  (SHA256 + Ed25519 signature) and host them over HTTPS.
  In the app, set update.manifest_url in nexus_config.json (or place update.json
  next to the app for offline tests) and use "…" -> Check for updates. Remote
  manifests must use HTTPS and carry a valid Ed25519 signature (the public key is
  embedded in NexusPulse.pyw); unsigned manifests are only accepted as local
  files for offline tests. The app requires SHA256, validates the zip (flat,
  allowed app/docs files only), downloads, verifies SHA256, closes, writes a
  self-contained update helper (which re-checks SHA256 after elevation) and
  preserves nexus_config.json.
  The helper requests elevation by itself when the app folder is not writable
  (e.g. Program Files), so updates work for both installer and portable layouts.
  Without a server, copy update.json and the zip next to the app, or into
  %LOCALAPPDATA%\NexusSystemMonitor; the manifest URL may be just the zip name.
  The manifest version must be higher than the running app (digits are compared),
  so bump APP_RELEASE_NUMBER and publish again for a real update.

STARTUP
  The splash window stays on screen while the engine connects, reads the
  hardware inventory and delivers the first complete reading. The main window
  is only shown after that payload, so cards never appear with "detecting".
  If the engine fails (or takes longer than 60 s), the window opens anyway
  with the error in the footer and details in nexus_runtime.log.

OPENING THE APP
  1. ABRIR-NEXUS.vbs — double-click, no console window, no shortcut required.
  2. pythonw.exe NexusPulse.pyw — same behaviour from a terminal.
  3. When installed with the Windows installer, use the "Nexus Pulse" shortcut
     created in the Start menu and on the Desktop.

INTERNAL LHM BRIDGE (protocol v2)
  The included NexusLhmBridge.exe is the self-contained protocol-v2 build and
  supports SuperIO-to-motherboard parent relationships. End users do not need a
  separately installed .NET runtime; Nexus starts and manages the bridge
  automatically. To rebuild it from source, install the .NET 10 SDK, open
  PowerShell in tools\NexusLhmBridge and run .\Build-LhmBridge.ps1.

TESTS
  Run the Python unit tests from this folder (offscreen Qt):

    $env:QT_QPA_PLATFORM = "offscreen"
    $env:NEXUS_DISABLE_SYSTEM_INTEGRATION = "1"
    $env:LOCALAPPDATA = (New-Item -ItemType Directory -Force "$env:TEMP\nexus-tests").FullName
    python -m unittest discover -s tests -v

  The R21 suite has 134 tests across 13 files:
    - test_dashboard_migration.py (36)
    - test_network_filter.py (3)
    - test_overview_stats.py (2)
    - test_r21_grid.py (5)
    - test_r21_release.py (7, of which 3 installer localization tests are
      skipped when the private Inno Setup script is not present)
    - test_r21_ui_polish.py (6)
    - test_recovery.py (7)
    - test_sanity_rules.py (12)
    - test_sensor_engine.py (21)
    - test_sensor_explorer_states.py (3)
    - test_service_provider.py (4)
    - test_ui_smoke.py (17, offscreen Qt main window with a fake backend)
    - test_update_security.py (11, Ed25519/SHA256/zip/update rules)

  Validation (R21.1, 28/12/2026): the Windows installer was tested in a clean
  Windows 11 VM (uninstall previous version, silent install with exit code 0,
  installed file hashes matching this repository, NexusLhmBridge service
  running, Start menu/Desktop shortcuts, Python 3.14.11 + PySide6 6.12.1 +
  PawnIO 2.2.0) and the application window launched successfully. The test
  suite ran inside the VM: 134 tests, OK (3 installer tests skipped in the
  public checkout).

Third-party licenses and notices are included in the repository root (LICENSE,
THIRD-PARTY-NOTICES.md and licenses/) and installed next to the application.
