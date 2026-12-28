# Nexus LHM Bridge

Internal, headless sensor worker for Nexus Pulse. It uses
`LibreHardwareMonitorLib` pinned to **0.9.6**.

## Build on Windows

Requirements: Windows x64 and the .NET 10 SDK. From PowerShell:

```powershell
cd tools\NexusLhmBridge
.\Build-LhmBridge.ps1
```

The script publishes a self-contained `NexusLhmBridge.exe` to:

```text
dependencies\librehardwaremonitor\NexusLhmBridge.exe
```

The end user does not need to install the .NET runtime. Nexus starts, reads
and stops the helper; it has no user-facing GUI. The process emits one UTF-8
JSON snapshot per line on stdout. `shutdown` on stdin requests a clean exit.

## Protocol v2

Each JSON line contains `bridgeVersion`, `capturedAt`, `lhmVersion`, and a
`hardware` array. Each hardware item contains its name, type, identifier,
`parentIdentifier` (null for root devices), and direct sensors. Parent identifiers
preserve the original LibreHardwareMonitor hardware tree after flattening it for
JSON Lines transport. Nexus can use this relation to associate SuperIO/LPC
controllers with a detected motherboard without hardcoding a specific board.

The Python provider accepts protocol v1 and v2. Protocol v1 has no parent links;
protocol v2 is required for reliable generic parent/child association.

## Licensing

LibreHardwareMonitor is licensed under MPL-2.0. The upstream project also
contains additional third-party notices and licenses. Before redistributing a
compiled helper, include the exact `LICENSE` and `THIRD-PARTY-NOTICES.txt` from
the pinned upstream tag `v0.9.6`, as well as the corresponding NuGet package
license files. Upstream sources:

- https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/tree/v0.9.6
- https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/blob/v0.9.6/LICENSE
- https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/blob/v0.9.6/THIRD-PARTY-NOTICES.txt
