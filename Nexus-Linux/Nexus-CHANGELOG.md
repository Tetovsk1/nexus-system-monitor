# Nexus Pulse — changelog

All relevant application changes. Newest entries appear at the top.

## 0.1 Pre-Release R21.1

- **Linux packages rebuilt on Ubuntu 22.04 baseline (glibc 2.35)**: the
  AppImage and native packages now bundle Python 3.12 and PySide6 6.12.1 and
  run on Ubuntu 22.04+, Debian 12+, Fedora 36+ and openSUSE Leap 15.5+.
- **Packaged Linux builds**:
  - autostart entry uses the AppImage/binary path instead of a temporary
    `_internal/NexusPulse.pyw` path;
  - the update menu explains that automatic updates are not available in
    packaged builds (use the Releases page or the package manager);
  - `liquidctl` is only used from `PATH` (never `sys.executable -m ...`);
  - the setup wizard autostart label no longer says "Start with Windows".
- **Windows updater**: elevated helper now quotes arguments containing spaces
  (fixes updates when installed in `Program Files`).
- **Windows launcher** (`ABRIR-NEXUS.vbs`): finds Python 3.11-3.15 per-user
  and all-users (`Program Files`) installations, then falls back to `PATH`.
- **Windows installer**: installs `LICENSE`, `THIRD-PARTY-NOTICES.md` and the
  `licenses/` texts; uninstaller now stops the app/bridge, removes the
  `NexusLhmBridge` service without races, deletes the `HKCU\...\Run\Nexus Pulse`
  entry and removes `__pycache__`/update backups.
- **Linux `install.sh`**: validates Python 3.11+, removes the autostart entry on
  `--uninstall` and documents kept configuration/logs.
- **Packaging metadata**: Debian version `0.1.0~r21.1` (correct pre-release
  ordering), single-line RPM summary, sanitized RPM build host, cleaner
  dependencies and `.desktop` categories.
- **Docs**: English third-party notices with full MPL-2.0/LGPL-3.0/GPL-3.0/PSF-2.0
  texts, updated Windows README (134 tests, protocol v2 bridge, R21.1
  validation), updated update manifest example and Linux/Windows READMEs.
- **Validation**: Windows 11 VM (uninstall + clean install + 134 tests + GUI)
  and Linux tests/AppImage/deb/rpm/install.sh re-verified.

## 0.1 Pre-Release R21

- **Card model: summary on Overview + detail in its own tab**:
  - cards added from Sensors show on Overview a summary of
    3–5 indicators per type (Disk/Storage, Network, Motherboard, Fans,
    Memory, etc.); full detail (`SensorExplorer`) only appears in the
    category tab;
  - tabs are now by **type** (`Disco`/`Discos`, `Rede`/`Redes`,
    `Placa-mãe`, `Ventoinhas`, `Outro`, …), in singular/plural in the 5 languages,
    shared by cards of the same type (e.g.: Disk C: + added disk);
  - **Network** and **Disk C:** gain their own tabs with full detail; the Network tab
    shows active physical adapters and the Disk tab shows capacity/usage/free
    + temperature and SMART activity when available;
  - `ui.custom_cards` also stores `category`, compatible with R20 configs
    (missing category is inferred and persisted).
- **Collapse/expand without refresh**: minimizing/expanding a card updates only the
  card itself; when the config changes only in `ui.collapsed`, `_sync_config` does not
  call `apply_config`/`_place_cards`/`_retranslate_shell` nor recreate widgets.
- **Readable and responsive sensors**: internal groups in an adaptive grid
  (1/2/3+ columns, minimum ~220–260 px), names with ellipsis + tooltip, values on the
  right and stable units/badges; device panels in two equal
  columns (one in narrow windows); virtual adapters/filters and NICs without
  activity are filtered out, with a discreet **Other adapters** button.
- **Header without clipping**: navigation calculated via `sizeHint`/`QFontMetrics`;
  the tab bar uses compact padding and wraps when needed, and the brand /
  status pill disappear by priority — tab names are never
  clipped (tested at 700, 900, 1000, 1152, 1280 and 1600 px).
- **Installer in 5 languages**: English (fallback), Português, Français, Deutsch
  and Español; all `CustomMessages` and `[Code]` messages (Python, PySide6,
  PawnIO, service) localized, as well as the uninstall shortcut and the startup
  option. `service-install.ps1` reconfigures/recreates the service without getting stuck in
  "marked for deletion" and the silent installer no longer shows blocking
  dialog boxes.
- **Active defaults (new installations and migration with backup)**:
  `start_with_windows`, `ui.tray_enabled`, `ui.tray_temperature` and
  `ui.notify_critical` become `true` (`config_format_version = 4`); the
  user can uncheck them in Settings.
- **Overview layout in “Grid Style”** (integrated into
  R21): two independent vertical columns (`QHBoxLayout` with two
  `QVBoxLayout` columns, `stretch 1/1`, uniform 8 px spacing), cards stacked
  and together, columns always the same width and balanced distribution by
  estimated height (recalculated when adding/removing cards, resizing or
  changing layout; never when minimizing/maximizing). In a narrow window (< 800 px)
  or single-column mode it becomes a single stack; in focused tabs the section stays
  full width + detail panel. The option in Settings/wizard is now
  called Grid Style / Style Grille / Rasterstil / Estilo
  Cuadrícula, keeping the internal value `"2x2"`. Custom cards
  remain per device (not per individual sensor).
- **UI polish (Disks, tabs and collapse)**:
  - each custom disk shows **`Disco X:`** (drive letter obtained via
    `Get-Partition`/`Get-Disk`, with cache) and the **model in small text
    below**; the fixed `Disco C:` card also shows the model of the C: disk;
  - in the **Disks** tab, cards are **side by side** with equal widths and the
    detail panel below spans the full width; the unified
    “Engine sensors” panel now lists all disks (instead of only one
    custom card) and the C: volume panel uses the temperature/activity of the
    physical disk containing C:;
  - in focused tabs (CPU, GPU, Memory, Cooling, Network, Disks, etc.) the
    cards take **full width** and are **always expanded**; minimizing only
    exists on Overview and the state is restored upon returning, putting an end to the CPU
    “stuck” closed and to Memory/Cooling at the wrong size;
  - collapse/expand on Overview shrinks/stretches the card again and makes the
    cards below slide in the same column (without rebuilding the UI); column
    order uses stable weights, so it does not change when moving the window between screens;
  - **Disk C:** now also shows Temperature and Activity on the card; the
    temperature also uses “Composite Temperature” sensors (NVMe) and the
    C: volume details use the physical disk containing C:;
  - the **Disks** tab shows **only the disks added to Overview**, each
    with its **“Volume X: details”** panel below its card
    (side by side when there are 2+), with used/free/total space, temperature,
    activity, remaining life and read/write — instead of the “Engine
    sensors” panel with all disks;
  - **sort cards on Overview** (context menu → *Sort cards*): move
    up/down/top/bottom, move to left/right column and reset automatic
    order; order/columns are saved in `ui.card_order` and
    `ui.card_columns`;
  - **Readable and compact sensors with scroll**: the group grid calculates its
    own geometry/height (no overlap or clipped text), with a minimum group
    width of 220 px and reduced spacing (uses 2–4 columns depending on width),
    device panels in 1/2 columns, and the dashboard grows in height again so
    the QScrollArea can scroll
    at any window size;
  - **custom card font same as fixed ones** (title/model/lines)
    and Disk C with **Remaining life** and **Read / Write** in the details, just
    like Disk F;
  - in the **Disks** tab, each card + its detail panel are in an
    independent column (equal widths), so the detail is always attached to the
    card above with the same spacing (8 px);
  - **edit layout mode**: ✎ button in the header (only on Overview); when
    enabled, the background darkens, a bar appears saying “Edit mode — drag
    the cards…” and cards can be **dragged** to another position/column
    (in addition to context menu actions); the order is saved.
- **Tests**: 134 tests (new: tabs by category + summary/detail, Network/Disk
  tabs, collapse without rebuilding, NIC filtering and Sensors layout,
  header at target widths, Grid Style (equal columns/balance/collapse
  local/single stack), Disks (letter/model/side by side/per-volume details/
  equal fonts/C: SMART), persistent card sorting + edit mode with
  drag, focused tabs full width/forced collapse, stable order,
  compact Sensors with scroll without clipping, defaults/migration and installer
  localization).

## 0.1 Pre-Release R20

- **Larger typography by default**: global 20% boost (`UI_FONT_BOOST = 1.2`)
  applied to the whole QSS stylesheet and to card/dialog fonts; card action
  buttons and "Add card" resized to accommodate the larger text.
- **Overview — Network and Disk C:** new fixed cards on Overview:
  - **Network**: active adapter (ignores filters/virtual adapters such as VirtualBox NDIS, WAN
    Miniport, Bluetooth and inactive adapters), download/upload speed,
    utilization (bar) and received/sent data; `lhm_network_values()` helper
    in the engine.
  - **Disk C:**: usage (used/total + %, bar), free space and total
    capacity via `shutil.disk_usage`; warning colors ≥85% and critical ≥92%.
  - Both can be hidden (✕), re-enabled in Settings → Cards and are
    included in history/CSV/JSON export.
- **Sensors → Overview cards (fixed and persistent)**: "Add card"
  on any device in the Sensors tab creates a permanent card on Overview,
  with its own tab, filtered by stable `device_id`; the list is saved in
  `ui.custom_cards` and recreated on startup. Hiding removes it from config and the
  "Add card" button reappears in Sensors. Hiding fixed cards also persists in
  `ui.hidden_cards`.
- **Tests**: 112 tests (new: network/Disk C, persistence/restore of custom
  cards, hiding/restoring fixed cards, network helper).

## 0.1 Pre-Release R19

- **History and export**: the app stores session samples (~24 h at a 2 s
  interval) and the `⋯` menu gained "History and export": a table with the last 200
  samples, **Export CSV**, **Export JSON** and **Clear history** buttons.
- **Generalized critical alerts**: in addition to CPU, the tray now notifies for GPU,
  GPU hotspot, liquid and RAM usage when they cross the configured critical
  thresholds, with an independent 10 min cooldown per metric (only with
  `ui.notify_critical` enabled).
- **Mini HUD**: compact always-on-top overlay (`Ctrl+Shift+H` or `⋯` menu) with
  real-time CPU/GPU/liquid/RAM; draggable and closes on double click.
- **Logging with rotation**: `nexus_runtime.log` rotates at 2 MB keeping 3 backups
  (`.log.1` … `.log.3`); several `except Exception: pass` replaced with contextual
  logging (config, liquidctl, UI signals, subprocesses).
- **Tests**: 107 tests (new: history/CSV+JSON export, alerts and cooldown,
  mini HUD, log rotation, window paint smoke test and history dialog).
- **Installer**: `build-installer.ps1` accepts `-SignTool`/`-SignCert`/`-TimestampUrl`
  to sign the setup with `signtool.exe` when a certificate is present.

## 0.1 Pre-Release R18

- **Fix**: restored `BACKGROUND_TEMPLATES` (accidentally removed during the
  dead code cleanup in R16), which caused `NameError` in the dashboard background `paintEvent`.
- **Test**: the offscreen smoke test now shows and paints the window (`grab()`), failing
  if Qt reports `paintEvent`/`NameError` errors.
- **Installer**: the temporary path of `close-apps.ps1` is now quoted
  (it only worked when the username had no spaces), to always close the
  previous app instance before updating.

## 0.1 Pre-Release R17

- **Installer on a clean PC**:
  - Python and PawnIO downloads now use Inno Setup's native HTTPS client
    (`DownloadTemporaryFile` / download page) with **SHA256** verification, instead of
    `certutil.exe -urlcache` (behavior flagged by Windows Defender) and without
    depending on `curl.exe`.
  - Python pinned to **3.14.11 (64-bit)** with SHA256; silent installation
    (`/quiet InstallAllUsers=1 PrependPath=1 Include_pip=1 ...`), accepting code 3010
    (reboot pending). Improved Python detection: records versions 3.11–3.15 in
    HKCU/HKLM (32/64-bit), PATH and common folders, ignoring fake Microsoft Store
    shortcuts and validating that the executable starts (>= 3.11).
  - **PawnIO 2.2.0 installed automatically and silently** (`PawnIO_setup.exe -install
    -silent`, hidden window) also in `/SILENT`/`/VERYSILENT` installations; the
    installation continues even if the driver fails. Version and SHA256 pinned.
  - `SetupLogging=yes` (setup log in `%TEMP%`) and pip logs in
    `C:\ProgramData\NexusLhmBridge\pyside-install-N.log`.
  - `build-installer.ps1` derives the version automatically from `NexusPulse.pyw` when
    `-Version` is not specified.
- **PawnIO task** renamed to make it clear that installation is automatic.

## 0.1 Pre-Release R16

- **Cleanup**: removed dead code from the old tkinter UI, HWiNFO, legacy DXGI/WMI
  and associated helpers (`NexusPulse.pyw`: 14 217 → ~10 700 lines, `except Exception`:
  170 → 64). `KrakenMonitor` kept only the liquidctl/DEBUG backend used by the Qt runtime.
- **Safe updater**: remote manifest over HTTPS only, **Ed25519 signature** mandatory
  (`nexus_update_crypto.py`, pure Python; public key embedded in the app), SHA256
  mandatory (previously could be omitted), asset URL restricted to HTTPS/local folder,
  zip validation (plan, only expected app/docs files) and the elevated helper
  re-checks SHA256 before extracting.
- **Config**: atomic write (`nexus_config.json.writing` + `os.replace`).
- **Publishing**: `publicar-atualizacao.ps1` and `preparar-release.ps1` accept
  `-SigningKey`; installer and delivery scripts now include `nexus_update_crypto.py`.
- **Tests**: 101 tests (new: 4 offscreen smoke tests of the main window with a fake backend;
  11 updater/crypto/zip/atomic-config security tests). CI on GitHub Actions.
- **Repository**: Git initialized, `.gitignore`, `LICENSE` (MIT),
  `THIRD-PARTY-NOTICES.md` and `licenses/MPL-2.0.txt`.

## 0.1 Pre-Release (R1 → R15)

- **Version**: moved from `10.0 Beta 4` to `0.1 Pre-Release R15` (installer name
  follows the version: `NexusPulse-Installer-0.1-Pre-Release-R15.exe`).
- **Autostart**: config is now written to `LOCALAPPDATA\NexusSystemMonitor\nexus_config.json`
  in installations under `Program Files` (previously did not persist); `Run` entry created/verified.
- **Cooling**: 2nd tab; cooler card intact; effects gallery in a separate card
  (only with Kraken); "Quick guide" button removed; air mode only with RPMs.
- **Sensors**: one card per device with sub-groups; "Add card" button per
  device; custom cards on Overview with a tab named after the device.
- **Dynamic tabs**: derived from the cards on Overview; "Overview", "Cooling"
  and "Sensors" always visible; Cooling is a special case (cannot be hidden).
- **Hide** (✕) on Overview cards (permanent, `ui.hidden_cards`); **Edit** (✎)
  on focused tabs to choose metrics.
- **Overview**: 2x2 grid (respects the configuration), custom cards distributed.
- **Sensors layout**: original layout (QHBoxLayout) with reduced spacing (cards
  adjacent with uniform spacing).
- **Stability**: 20 s sticky cache for CPU/RAM; LHM stale threshold 8 s;
  bridge reading every 2 s (`--interval-ms 2000`).
- **Translation**: "Core"/"Cores" in English; custom tab name; empty tab when removed.
- **Installer**: PawnIO task (signed driver for CPU MSR), Python 3.14 and
  PySide6-Essentials automatic; `NexusLhmBridge` service with `--no-controllers`.
- **Cleanup**: `.bak-*` backups, caches, old diagnostic folders and old
  installers removed; Windows reinstall guide.

## 10.0 Beta 4 — in-app updates

- **Elevated helper**: when the app folder is not writable (installation in
  `Program Files`), `apply-update.ps1` relaunches itself with UAC instead of failing with
  access denied.
- `-NoRestart` in the helper, to apply updates without reopening the app (tests and
  maintenance).
- **Local source**: `update.json` + zip in the app folder or in
  `%LOCALAPPDATA%\NexusSystemMonitor`; the manifest URL can be just the zip name.
- Application validated in a temporary copy: files replaced with the zip's hash,
  `nexus_config.json` preserved, backup created and logged in `update.log`.

## 10.0 Beta 4 — card adjustments (RAM and GPU)

- **RAM**: `Tipo de RAM` and `Velocidade da RAM` are now on **separate lines**
  (`DDR4` and `2400 MT/s`), with the value in the same size as the label and not bold —
  usage keeps the emphasis. Module rows no longer show a progress
  bar; in the Memory section, the details panel and modules are immediately
  below the card (previously pushed to the bottom).
- **GPU**: in the GPU section, each card now has its **own sensor panel**
  right below it (compact, no header/search/filters), instead of a single panel with
  all GPUs. GPUs without sensors in the engine (e.g.: synthetic Intel iGPU) show no
  panel, instead of an empty area.

### Tests
- **86/86**; offscreen verification of positions (alternating card/panel), equal
  fonts and hidden bars.

## 10.0 Beta 4 — RAM type and modules on the memory card

### Memory
- The RAM card now shows the **type and speed** (`DDR4-2400`) and one line
  per **installed module** with the actual capacity (`ChannelA-DIMM0` 16 GB,
  `ChannelB-DIMM0` 8 GB), even on laptops where SPD/SMBus does not expose temperatures.
- Source: `Win32_PhysicalMemory` via CIM, queried once and cached for
  one hour; DIMM temperature is added on the same line when available.
- Custom DIMM names (Settings → Components) still apply.
- Type and modules appear **on the Overview card** (not only in the Memory
  section): a `Tipo de RAM` line and one line per module with the capacity; the metric
  is now named “RAM Modules”.

## 10.0 Beta 4 — initial setup wizard

> Supplement to the previous entries (same version).

### Initial experience
- **5-step wizard** after the tour: language, theme (background + accent), GPUs to
  show, layout/scale/units, visible cards, tray/notifications and start with
  Windows. The last step shows CPU, RAM, GPUs and PawnIO status, with
  shortcuts to install the driver and open the sensors.
- The wizard can be reopened in Settings; skipping it marks it as seen.
- **GPU filtering by `device_id`**: hiding the integrated GPU no longer creates
  "GPU not detected" cards, and the choice persists when GPUs return. The id used is the
  `identifier` from the readings (`/gpu-nvidia/0`), not the inventory slug.
- **GPU list in the wizard taken from the device inventory** (stable even
  before readings exist), with a *Refresh* button and an automatic retry every
  2.5 s while it is empty; the fallback no longer resurrects a hidden GPU.
- **Visible cards** (`ui.hidden_cards`) applied on Overview.
- **System tray**: icon with Open/Exit, CPU temperature in the tooltip and a warning
  when the CPU crosses the critical threshold (at most once every 10 minutes); the icon is
  recreated on every startup (previously it only appeared after saving the wizard).
- **Start with Windows** via the user Run key (no services).
- **GPUs that LHM does not expose** (e.g.: Intel UHD 630/Gen9): now appear with their
  own card, with **usage** (`GPU Engine` counters) and **shared memory**
  (`GPU Adapter Memory`), mapped by LUID via DXGI. Temperature, clock and power
  stay `N/D` because there is no public API for this generation. The id
  is stable (`/gpu-windows/<name>`), so hiding it in the wizard works the same way.
- **Separate VRAM**: for iGPUs, memory now has two rows — *Shared VRAM*
  (system memory, e.g.: 0.25/11.92 GB) and *Dedicated VRAM* (reserved by BIOS, e.g.:
  0.00/0.12 GB) — instead of showing 12 GB as if it were the card's VRAM.
- **Memory in MB below 1 GB**: VRAM rows format each part independently
  (`288 MB / 11.92 GB`, `0 MB / 123 MB`, `89 MB / 4 GB`), instead of
  `0.2 / 11.9 GB`.
- **Card without dead space**: rows whose sensor never delivers a value disappear after
  three readings and the card reflows; this also applies to the dedicated GPU (VRAM
  temperature, power) and the row reappears if the sensor returns.

### Tests
- **86/86**; the wizard was validated offscreen (5 pages, choices and final
  configuration written correctly).

## 10.0 Beta 4 — PawnIO and per-core clocks on Intel

> Supplement to the previous entry (same version).

### Sensors
- LibreHardwareMonitor 0.9.6 now uses the **PawnIO** driver instead of WinRing0;
  without it CPU temperature, clocks and power come up as zero. With PawnIO 2.2.0
  the test laptop went from 147 to **209 sensors**, with CPU at 51 °C, 4.00 GHz per
  core and 13.2 W power — **with VBS enabled**.
- Clocks named `CPU Core #N` (Intel) are now accepted: the regular expression only
  expected `Core #N`, so per-core frequency remained empty on Intel.
- Unavailable reading messages now indicate PawnIO as the likely cause,
  instead of attributing everything to Hyper-V/VBS.

### Installer and app
- The installer detects PawnIO (`{commonpf}\PawnIO\PawnIOLib.dll`) and presents a
  **task checked by default** — "Install the PawnIO driver (required for CPU
  temperature, power and clocks)" — with the reason and consequence of unchecking it
  (readings as `N/D`); at the end it warns that it can be installed later.
- Per-core clocks with **driver-free fallback**: `% Processor Performance` (PDH) ×
  base frequency, the same criterion as Task Manager; without PawnIO frequency
  still appears and only temperature/power stay `N/D`.
- When PawnIO is missing and there are no CPU readings, the CPU card shows
  "PawnIO missing — install from pawnio.eu" with an explanatory tooltip, in the 5 languages.
- Installer recompiled and tested silently on the laptop (PawnIO and
  PySide6 detection without dialogs).

### Tests
- **86/86** (+1 clock case with the `CPU` prefix, +5 for the driver-free fallback).

## 10.0 Beta 4 — sensors: Intel threads, 0 W powers and unavailable readings

> Same version `10.0 Beta 4`; no visual changes.

### Sensors
- `CPU Core #N Thread #M` (Intel Hyper-Threading) is now grouped by physical
  core: `core_usage` is the average of the threads and `core_thread_usage` feeds the
  split bars. Simple names continue to work as before.
- CPU/GPU power `0.0 W` is no longer `AVAILABLE`: it is the default value
  when MSRs are blocked (Hyper-V/VBS). It becomes `UNAVAILABLE` with
  `validation_code = zero_power_reading` and the explanation in `validation_warning`.
- Sensor explorer with status badges (`SUSP`, `STALE`, `N/D`, `N/S`,
  `ERR`) and tooltip with the reason; `AVAILABLE` readings have no badge.

### Dashboard
- Values without a reading change from `N/A`/`0.0 W` to `N/D`, with explanatory tooltip
  in Portuguese, English, French, German and Spanish (includes the Hyper-V/VBS cause).
- The tooltip is cleared when the reading returns; GPU and RAM follow the same rule.

### Installer
- PySide6 verified in `PrepareToInstall` (no longer closes the wizard), with a
  progress page, per-attempt log in `%TEMP%`, two attempts, `ensurepip`
  and `--only-binary=:all:`.
- Installs `pyside6-essentials` (the app only uses QtCore/QtGui/QtWidgets): ~85 MB instead of
  ~250 MB.
- `SetupMutex` prevents two setup instances; the final error message has been
  fixed and indicates the correct manual command.

### Tests
- **80/80** (`python -m unittest discover -s tests -v`), including zero power
  for CPU/GPU and three Intel thread cases.

## 10.0 Beta 4 — visual and UX overhaul

> The application now displays `v10.0 Beta 4` in the title, header and splash (the
> file is still named `NexusPulse.pyw` to avoid
> breaking shortcuts or scripts).

### Design system
- New "dark glass premium" palette: deep gradient background, translucent
  surfaces, violet accent and cyan detail; text and states recalculated
  (`GOOD`/`WARN`/`CRIT` more readable on dark).
- Consistent typography: large numbers for values and discreet units;
  card titles in white, labels in soft gray; clock and frequencies
  in monospace font.
- Rounded corners, subtle borders, soft shadow and `hover` on cards;
  buttons with primary, ghost and danger variants; inputs, combos, sliders,
  checkboxes, tables, scrollbars and tooltips redesigned.

### Navigation and menus
- Header with Nexus brand, version, **section navigation** (Overview /
  CPU / GPU / Cooling / Memory) and a live/connected/disconnected
  status pill.
- `Ctrl+1`…`Ctrl+5` shortcuts for sections; when selecting a section, the card
  takes full width and the others are hidden.
- Quick `⋯` menu (Settings, Advanced settings, What's new, Back to overview,
  Open logs folder) and context menu on each card (configure,
  show only this section, minimize/expand, back to overview).
- Responsive header: in narrow windows hides the brand and pill text,
  keeping all actions accessible.

### Cards and data
- Sparklines of ~3 minutes (90 samples) for CPU temperature, GPU, liquid
  and RAM usage, with gradient fill and color by severity.
- Cards in two columns now fill the row height (no gaps
  between CPU/Memory); in a single column they keep content height.
- Card configuration, metric visibility, LED colors,
  fan curve and advanced settings dialogs rebuilt with readable side navigation
  (replaces the unreadable vertical tabs) and a consistent footer.
- Redesigned splash (brand, version, indeterminate gradient bar) and window
  entrance with a 280 ms fade.

### Compatibility
- Automatic migration from the old palette to the new one, without touching custom
  colors (`theme.palette_version = 2`).
- The configuration now lives in the application folder: if only
  `Downloads\nexus_config.json` exists, it is copied once to
  `Documents\NexusSystemMonitor\nexus_config.json` (the old file remains intact).
- No new dependencies: only PySide6 (QSS + QPainter).
- 72/72 unit tests; smoke tests with the real bridge at 700/1000/1280 px,
  section navigation, menus and dialogs validated.

### Feedback review (still Beta 4)
- **Values in the theme accent color**, with accent presets in Settings;
  amber/red only appear above warning thresholds. Bars and sparklines use the
  same accent color; the Kraken LED preview keeps the effect's real colors.
- **Typography** Segoe UI Variable (Display/Text), weights 500–650 and consistent numbers
  in cards, cores and sensors.
- **Initial tour** of 4 steps, shown once and repeatable in `⋯ → View tour`.
- **Charts**: CPU usage as a line (below the cores) and liquid
  temperature; GPU/RAM charts removed because the value is already on the card.
- **VRAM**: when the GPU does not expose a temperature sensor, the row no longer shows
  `N/A` and the card reflows the remaining values.
- **Sensors in two columns** (compact panels with search). Memory has a
  compact summary and no longer lists SPD/timings.
- **Cooling**: the tab is now the first after Overview and keeps
  the watercooler card intact. Below it appears its own card with the
  gallery of 20 effects (thumbnail + name); clicking opens the detail in that
  card with animated preview, description, color rules
  (automatic/exact/up to N), speed/direction and Apply/Colors buttons. The
  “Quick guide” button was removed — each effect explains itself in the detail.
- **Custom cards**: the Sensors tab has an “Add card” button that
  opens a list of devices (network, disks, etc.); selecting one creates
  a card on Overview with that device's sensors. Each
  device's data appears together in per-device panels in the GPU and
  Sensors tabs.
- **Air mode**: without Kraken detected, the Cooling tab hides pump, fan,
  liquid, preview and effects and lists the motherboard fans. The fan curve only
  appears with a supported controller.
- **More realistic limits**: liquid warning 45 °C / critical 50 °C; CPU 85/95 °C;
  GPU 80/90 °C; hotspot 90/105 °C; VRAM 85/95 °C. Old configurations with the previous
  defaults are migrated without touching custom values.
- **Anti-flicker**: background cached in a `QPixmap` with `WA_OpaquePaintEvent`,
  card re-layout and section switching with `setUpdatesEnabled(False)`, and value
  styles only when they change.
- Threads of the same core with more space; cards no longer stretch or show
  empty space when minimized.
- Splash bar enters from the left and exits to the right, with fade at the ends.
- Settings reorganized: Appearance (with accent), Components, Interface (language,
  layout, scale, update) and System (what's new, tour, advanced, logs, updates).
- **Single installer** `NexusPulse-InstallerV1.exe` (Inno Setup) with only 4 files
  installed; installs the service and shortcuts and can install Python/PySide6 by itself.
  The service starts with `--no-controllers` (avoids the HidSharp crash); Kraken
  continues via liquidctl.
- **Integrated updates** (`update.json` manifest + SHA256, embedded helper,
  backup and automatic restart).
- Product renamed to **Nexus Pulse** (file `NexusPulse.pyw`).

## 10.0 Alpha 3.1 — Nexus engine as the single source

> The application now displays `v10.0 Alpha 3.1` in the title and splash (the file
> is still named `NexusPulse.pyw`).

### Startup
- The splash remains visible until hardware is detected and the engine's first full
  reading is available. The main window only appears after
  that, so cards never show "detecting".
- Real progress messages in the splash: engine connection, detection of
  processor/memory/GPU/cooling, inventory reading and "engine ready".
- Safeguards: engine error or 60 seconds without a reading reveals the window with the
  error in the footer; details are saved in `nexus_runtime.log`.

### Sensors
- The dashboard is now fed exclusively by the Nexus engine snapshot:
  CPU temperature and power, per-core frequency and load (with per-thread bars),
  GPUs by `device_id`, DIMM temperatures and RAM usage/total.
- Removed from the execution path: HWiNFO sources (shared memory), DXGI
  (dedicated VRAM) and WMI/PowerShell (memory slots and core count).
- Removed `NEXUS_DASHBOARD_SOURCE` and `NEXUS_LHM_COMPARE`, the
  `snapshot_from_legacy_data` adapter and the comparison CSV writers.
- CPU/GPU names and physical core count come from the engine inventory.
- CPU fan RPM and RAM power stay N/A until there is a validated mapping
  of SuperIO sensors.

### Opening the application
- `ABRIR-NEXUS.vbs`: double-click, no console window, no environment
  variables. The Nexus engine is the default.
- `Nexus Pulse.lnk`: shortcut created by the installer and pointing to
  `pythonw.exe` + `.pyw`.
- Removed `ABRIR-NEXUS-LHM.bat`, `abrir-nexus-lhm.bat` and
  `COMPARAR-FREQUENCIAS.bat` (they depended on HWiNFO and environment variables).

### Tests
- 72/72 unit tests (`python -m unittest discover -s tests -v`).
- Qt offscreen smoke test with the real bridge: window hidden until the first
  payload, 8 cores, CPU/RAM/DIMM and only the RX 6650 XT active.

## 10.0 Alpha 3 — inventory and capability model
- Hardware inventory independent of readings (`HardwareDevice`), with
  devices without sensors preserved.
- `CapabilityStatus` and explicit sensor states (`AVAILABLE`,
  `UNAVAILABLE`, `UNSUPPORTED`, `STALE`, `SUSPECT`, `ERROR`, `NOT_DETECTED`).
- Parent/child relations in the bridge (protocol v2, accepts v1) to associate SuperIO with
  the motherboard.
- Stronger bridge diagnostics and JSON report with attention to privacy.
- Multi-GPU cards with per-slot names/sources and collapse with a warning for a
  disabled GPU; liveness only with a positive physical reading.

## 10.0 Alpha 2 — autonomous LHM acquisition
- `LibreHardwareMonitorProcessProvider` and headless .NET bridge
  (`LibreHardwareMonitorLib` 0.9.6), JSON Lines snapshots and stderr capture.
- The dashboard remained on the old source (HWiNFO64) during the migration.

## 10.0 Alpha 1 — sensor foundation
- Vendor-independent sensor contract, normalized readings and snapshots,
  per-vendor state.
- Temporary adapter for the Beta 4.1 payload (removed in Alpha 3.1).
