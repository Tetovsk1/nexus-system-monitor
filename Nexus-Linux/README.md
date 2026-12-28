# Nexus Pulse — Linux project

Standalone Linux build of Nexus Pulse. Its sibling
[`../Nexus-Windows/`](../Nexus-Windows/) keeps the Windows behaviour and
binaries. On Linux the application reads sensors directly from `/sys` and
`/proc` (sysfs/procfs), with no background service and no proprietary driver.

## Requirements

- Linux x86_64 with glibc 2.35+ when using the prebuilt packages (Ubuntu 22.04+,
  Debian 12+, Fedora 36+, openSUSE Leap 15.5+).
- Python 3.11+ only when running from source; the AppImage and native packages
  bundle Python 3.12 and PySide6 6.12.
- PySide6: `pyside6-essentials` (see `requirements.txt`). It can be installed
  with `pip` in a `.venv` or from distribution packages as long as the
  `PySide6` module is importable.
- Sensor access: kernel sysfs/procfs (no service or proprietary driver needed).
- Optional tools (the app degrades gracefully when missing or without
  permissions):
  - `lsblk` (util-linux) for disk models/sizes and mount points;
  - `smartctl` (smartmontools) for SMART/NVMe health and lifetime;
  - `liquidctl` for Kraken control/lighting, when applicable;
  - `xdg-open` to open the logs folder;
  - `lspci` (pciutils) as a fallback name source for GPUs without `model` in sysfs;
  - `lm-sensors`/kernel `hwmon` modules for temperatures, fans, PWM, voltages
    and currents.

## Installation and usage

### AppImage (universal)

```sh
chmod +x NexusPulse-0.1-R21.1-x86_64.AppImage
./NexusPulse-0.1-R21.1-x86_64.AppImage
```

### Debian / Ubuntu

```sh
sudo apt install ./nexus-pulse_0.1.0.r21.1_amd64.deb
```

### Fedora / RHEL

```sh
sudo dnf install ./nexus-pulse-0.1.0-r21.1.x86_64.rpm
```

### openSUSE

```sh
sudo zypper install ./nexus-pulse-0.1.0-r21.1.x86_64.rpm
```

The packages install `/opt/nexus-pulse/`, the `nexus-pulse` command (symlink in
`/usr/bin`), a desktop entry and the application icon. Remove them with the
system package manager (`sudo apt remove nexus-pulse` or
`sudo dnf remove nexus-pulse`).

### From source / user-level install

```sh
cd Nexus-Linux
./install.sh
```

`install.sh` copies the application to `~/.local/share/nexus-pulse`, uses the
system Python when PySide6 is already available (otherwise creates a virtual
environment and installs `requirements.txt`), adds the `nexus-pulse` launcher
in `~/.local/bin` and a desktop entry in `~/.local/share/applications`.
Run `./install.sh --uninstall` to remove it (including the autostart entry
created by the app; configuration and logs are kept).

To run directly from the repository:

```sh
cd Nexus-Linux
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./ABRIR-NEXUS.sh
```

Without `.venv`, the launcher uses the system `python3`:

```sh
chmod +x ABRIR-NEXUS.sh
./ABRIR-NEXUS.sh
# or
python3 NexusPulse.pyw
```

The launcher accepts arguments. To force another interpreter:

```sh
NEXUS_PYTHON=/path/to/python ./ABRIR-NEXUS.sh
```

Headless diagnostic (writes JSON to the data folder or the given path):

```sh
python3 NexusPulse.pyw --diagnostico
python3 NexusPulse.pyw --diagnostico --saida /tmp/nexus-diagnostico.json
```

## Where data is stored

By default the app follows the XDG specification:

| Content | Linux path |
| --- | --- |
| Configuration | `${XDG_CONFIG_HOME:-~/.config}/NexusPulse/nexus_config.json` |
| Data / logs | `${XDG_DATA_HOME:-~/.local/share}/NexusSystemMonitor/` |
| Runtime log | `.../NexusSystemMonitor/nexus_runtime.log` |
| Updates / helper | `.../NexusSystemMonitor/updates/apply-update.py` |
| Autostart | `${XDG_CONFIG_HOME:-~/.config}/autostart/nexus-pulse.desktop` |

On first run, if no configuration exists in `~/.config/NexusPulse/`, the
`nexus_config.json` shipped with the project is copied there. The
`LOCALAPPDATA` environment variable is also accepted to isolate tests: when
set, configuration and data go to `$LOCALAPPDATA/NexusSystemMonitor`.
`NEXUS_DISABLE_SYSTEM_INTEGRATION=1` disables autostart and tray integration
during tests.

Automatic in-app updates are only available when running from source; the
AppImage and native packages are updated by downloading a newer release (or
with the system package manager).

## Tests

```sh
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

The suite covers the sensor engine, offscreen UI tests and Linux platform tests
(`tests/test_linux_platform.py`: sysfs/procfs provider with synthetic trees and
Linux helpers for XDG paths, fonts, disk mapping, `.desktop` autostart,
`xdg-open`, NZXT detection via sysfs, PawnIO, update helper and allowlist).
Tests never modify the real configuration, autostart entry or tray.

## Main files

- `NexusPulse.pyw` — PySide6 application and Linux platform integration.
- `nexus_sensor_engine.py` — normalized sensor contract, providers and helper
  functions; on Linux `create_lhm_provider()` returns the sysfs provider.
- `nexus_linux_sensors.py` — `LinuxSysfsSensorProvider` (sysfs/procfs).
- `nexus_update_crypto.py` — Ed25519 update manifest signature verification.
- `ABRIR-NEXUS.sh` — direct launcher.
- `install.sh` — user-level source installer/uninstaller.
- `dependencies/`, `ABRIR-NEXUS.vbs`, `scripts/apply-update.ps1` and
  `tools/NexusLhmBridge/` do not exist in this project: they are Windows-specific
  and live in the sibling project.
