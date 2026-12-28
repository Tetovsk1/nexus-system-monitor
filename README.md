# Nexus Pulse — System Monitor

Nexus Pulse is a hardware monitoring application for **Windows** and **Linux**,
built with Python and PySide6. It shows live CPU, GPU, memory, storage, network,
motherboard and cooling readings in a modern dark dashboard.

| Directory | Platform | Sensor source |
| --- | --- | --- |
| [`Nexus-Windows/`](Nexus-Windows/) | Windows 10/11 | `NexusLhmBridge` (LibreHardwareMonitor) + PawnIO |
| [`Nexus-Linux/`](Nexus-Linux/) | Linux | `LinuxSysfsSensorProvider` (sysfs/procfs + optional tools) |

**Current version:** `0.1 Pre-Release R21.1`.

## Downloads

Installers are published on the
[Releases](https://github.com/Tetovsk1/nexus-system-monitor/releases/latest)
page:

| Platform | Asset | Notes |
| --- | --- | --- |
| Windows 10/11 (x64) | `NexusPulse-Installer-0.1-Pre-Release-R21.1.exe` | Inno Setup installer: installs the app, the `NexusLhmBridge` service, shortcuts, license notices and (if needed) Python and PySide6 (PawnIO is downloaded from the official site when selected) |
| Linux x86_64 (universal) | `NexusPulse-0.1-R21.1-x86_64.AppImage` | Single portable file, no root required: `chmod +x` and run |
| Debian / Ubuntu (amd64) | `nexus-pulse_0.1.0.r21.1_amd64.deb` | `sudo apt install ./nexus-pulse_0.1.0.r21.1_amd64.deb` |
| Fedora / RHEL (x86_64) | `nexus-pulse-0.1.0-r21.1.x86_64.rpm` | `sudo dnf install ./nexus-pulse-0.1.0-r21.1.x86_64.rpm` |
| openSUSE (x86_64) | `nexus-pulse-0.1.0-r21.1.x86_64.rpm` | `sudo zypper install ./nexus-pulse-0.1.0-r21.1.x86_64.rpm` |

Linux builds target x86_64 systems with glibc 2.35 or newer (Ubuntu 22.04+,
Debian 12+, Fedora 36+, openSUSE Leap 15.5+). They provide the `nexus-pulse`
command, a desktop menu entry and the application icon, and read sensors
directly from `/sys` and `/proc`.

## Windows — run from source

```powershell
cd Nexus-Windows
python -m pip install -r requirements.txt
pythonw.exe .\NexusPulse.pyw
```

You can also double-click `Nexus-Windows\ABRIR-NEXUS.vbs`. The app talks to
`NexusLhmBridge` (included at
`Nexus-Windows\dependencies\librehardwaremonitor\NexusLhmBridge.exe`). For CPU
temperature, clocks, power and motherboard sensors, install the PawnIO driver
from <https://pawnio.eu>. See [`Nexus-Windows/README.txt`](Nexus-Windows/README.txt)
for details and troubleshooting.

## Linux — run from source

```sh
cd Nexus-Linux
./install.sh          # user-level install: launcher, desktop entry, PySide6 if needed
# or run directly:
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./ABRIR-NEXUS.sh
```

Command-line diagnostic report (JSON):

```sh
python3 NexusPulse.pyw --diagnostico --saida /tmp/nexus-diagnostico.json
```

Configuration and runtime data follow the XDG base directories:
`~/.config/NexusPulse/nexus_config.json` and
`~/.local/share/NexusSystemMonitor/`. See
[`Nexus-Linux/README.md`](Nexus-Linux/README.md) for requirements, optional
tools and removal instructions.

## Tests

Linux (offscreen):

```sh
cd Nexus-Linux
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

Windows (PowerShell, offscreen):

```powershell
cd Nexus-Windows
$env:QT_QPA_PLATFORM = "offscreen"
$env:NEXUS_DISABLE_SYSTEM_INTEGRATION = "1"
$env:LOCALAPPDATA = (New-Item -ItemType Directory -Force "$env:TEMP\nexus-tests").FullName
python -m unittest discover -s tests
```

The Windows installer localization tests are skipped when the private Inno
Setup script is not present in the checkout; the remaining suite runs against
the Windows sources.

## License

MIT — see [`LICENSE`](LICENSE). Third-party notices are in
[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md) and the full license texts
are in [`licenses/`](licenses/).
