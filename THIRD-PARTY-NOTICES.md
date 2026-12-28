# Nexus Pulse — third-party notices

The original Nexus Pulse code (UI, sensor engine, `NexusLhmBridge`, scripts and
installer) is distributed under the MIT License (see `LICENSE`).

This product uses or interacts with the third-party components listed below.
Large packages (Python, PySide6, liquidctl) are not stored in the source
repository: the Windows installer downloads/installs them on the user's PC, and
the Linux AppImage and native packages bundle Python and PySide6.

## LibreHardwareMonitor / LibreHardwareMonitorLib 0.9.6

- **License:** Mozilla Public License 2.0 (MPL-2.0) — full text in
  `licenses/MPL-2.0.txt`.
- **Source:** https://github.com/LibreHardwareMonitor/LibreHardwareMonitor
- **Usage:** library included in `NexusLhmBridge` (self-contained publish).
  Nexus uses the library's public API and does **not modify** any
  LibreHardwareMonitor files. Any future modifications must be published under
  MPL-2.0, as required by section 3.2 of the license.
- **Disclaimer:** the software is provided "as is", without warranty of any kind.

## PawnIO

- **Source:** https://pawnio.eu / https://github.com/namazso/PawnIO.Setup
- **Usage:** optional signed kernel driver required for MSR readings (CPU
  temperature, power and clocks) through LibreHardwareMonitor.
- **Important:** PawnIO is **not bundled or licensed** with Nexus Pulse. The
  Windows installer offers to download it from the official website (checked by
  default; the task can be unchecked) and the user can install or remove it
  separately. Check PawnIO's own terms before redistributing it.

## Python 3.11+

- **License:** Python Software Foundation License Version 2 —
  `licenses/PSF-2.0.txt` and https://docs.python.org/3/license.html
- **Usage:** interpreter installed on the user's PC on Windows; bundled in the
  Linux AppImage and native packages (PyInstaller build).

## pip

- **License:** MIT — https://github.com/pypa/pip/blob/main/LICENSE.txt
- **Usage:** installed with Python on Windows to install PySide6/liquidctl;
  not bundled in the Linux packages.

## .NET 10 runtime

- **License:** MIT — https://github.com/dotnet/runtime/blob/main/LICENSE.TXT
- **Usage:** included in the self-contained `NexusLhmBridge` executable.

## PySide6-Essentials / Qt for Python (Qt 6)

- **License:** GNU Lesser General Public License v3 (LGPL-3.0) — texts in
  `licenses/LGPL-3.0.txt` and `licenses/GPL-3.0.txt`
  (https://www.gnu.org/licenses/lgpl-3.0.txt).
- **Source:** https://doc.qt.io/qtforpython-6/
- **Usage:** installed with `pip` on Windows; bundled as dynamically linked
  shared libraries in the Linux AppImage and native packages. Nexus Pulse does
  not statically link or obfuscate PySide6/Qt, and users may replace the
  bundled libraries with compatible versions.

## liquidctl

- **License:** GNU General Public License v3.0 (GPL-3.0) — text in
  `licenses/GPL-3.0.txt`; https://github.com/liquidctl/liquidctl/blob/main/LICENSE.txt
- **Usage:** optional tool installed locally when an NZXT Kraken watercooler is
  detected (or available from `PATH`). It is not bundled with the installers.

## Optional hardware SDKs and drivers

- **NVAPI / ADLX / vendor SDKs:** not included. Any future integration must be
  reviewed for licensing before distribution.

---

Last updated: 28/12/2026 (R21.1). Full license texts included in `licenses/`:
MPL-2.0, LGPL-3.0, GPL-3.0 and PSF-2.0.
