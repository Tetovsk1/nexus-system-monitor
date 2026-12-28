using System.Runtime.InteropServices;
using System.Threading;

namespace NexusLhmBridge;

/// <summary>
/// Minimal Windows service host (no NuGet dependencies): registers the service
/// control handler, reports status and keeps the sampling server alive until
/// the Service Control Manager asks it to stop.
/// </summary>
internal static class ServiceHost
{
    internal const string ServiceName = "NexusLhmBridge";
    internal const string PipeName = "nexus-lhm-bridge";

    private const int ServiceWin32OwnProcess = 0x00000010;
    private const int ServiceAcceptStop = 0x00000001;
    private const int ServiceAcceptShutdown = 0x00000004;
    private const int ServiceControlStop = 0x00000001;
    private const int ServiceControlShutdown = 0x00000005;
    private const int ServiceControlInterrogate = 0x00000004;
    private const int ServiceRunning = 0x00000004;
    private const int ServiceStartPending = 0x00000002;
    private const int ServiceStopPending = 0x00000003;
    private const int ServiceStopped = 0x00000001;

    private static readonly ManualResetEventSlim StopEvent = new(false);
    private static ServiceStatus Status = new()
    {
        dwServiceType = ServiceWin32OwnProcess,
        dwCurrentState = ServiceStopped,
    };

    private static IntPtr _statusHandle = IntPtr.Zero;

    // Kept in static fields so the GC never collects the delegates while the SCM holds them.
    private static ServiceMainDelegate? _serviceMain;
    private static HandlerExDelegate? _handler;

    [StructLayout(LayoutKind.Sequential)]
    private struct ServiceStatus
    {
        public int dwServiceType;
        public int dwCurrentState;
        public int dwControlsAccepted;
        public int dwWin32ExitCode;
        public int dwServiceSpecificExitCode;
        public int dwCheckPoint;
        public int dwWaitHint;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct ServiceTableEntry
    {
        [MarshalAs(UnmanagedType.LPWStr)]
        public string? lpServiceName;
        public IntPtr lpServiceProc;
    }

    private delegate void ServiceMainDelegate(int argc, IntPtr argv);

    private delegate int HandlerExDelegate(int control, int eventType, IntPtr eventData, IntPtr context);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool StartServiceCtrlDispatcherW([In] ServiceTableEntry[] entries);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr RegisterServiceCtrlHandlerExW(
        string serviceName,
        HandlerExDelegate handler,
        IntPtr context);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool SetServiceStatus(IntPtr statusHandle, [In] ref ServiceStatus status);

    internal static int Run()
    {
        _serviceMain = ServiceMain;
        var table = new ServiceTableEntry[2];
        table[0].lpServiceName = ServiceName;
        table[0].lpServiceProc = Marshal.GetFunctionPointerForDelegate(_serviceMain);

        if (!StartServiceCtrlDispatcherW(table))
            return Marshal.GetLastWin32Error();

        return 0;
    }

    private static void ServiceMain(int argc, IntPtr argv)
    {
        _handler = HandleControl;
        _statusHandle = RegisterServiceCtrlHandlerExW(ServiceName, _handler, IntPtr.Zero);
        if (_statusHandle == IntPtr.Zero)
            return;

        ReportStatus(ServiceStartPending, 0, 10_000);

        SnapshotPipeServer? server = null;
        try
        {
            Program.OpenServiceLog();
            server = new SnapshotPipeServer(PipeName);
            server.Start();
            ReportStatus(ServiceRunning, ServiceAcceptStop | ServiceAcceptShutdown, 0);
            Program.Log("Service running.");
            StopEvent.Wait();
            Program.Log("Service stop requested.");
            ReportStatus(ServiceStopPending, 0, 10_000);
        }
        catch (Exception ex)
        {
            Program.Log($"Service failed: {ex}");
            Status.dwWin32ExitCode = 1064; // ERROR_EXCEPTION_IN_SERVICE
        }
        finally
        {
            try { server?.Dispose(); } catch (Exception ex) { Program.Log($"Dispose failed: {ex.Message}"); }
            ReportStatus(ServiceStopped, 0, 0);
            Program.CloseServiceLog();
        }
    }

    private static int HandleControl(int control, int eventType, IntPtr eventData, IntPtr context)
    {
        switch (control)
        {
            case ServiceControlStop:
            case ServiceControlShutdown:
                StopEvent.Set();
                return 0;
            case ServiceControlInterrogate:
                return 0;
            default:
                return 0;
        }
    }

    private static void ReportStatus(int state, int acceptedControls, int waitHint)
    {
        if (_statusHandle == IntPtr.Zero)
            return;

        Status.dwCurrentState = state;
        Status.dwControlsAccepted = acceptedControls;
        Status.dwWin32ExitCode = 0;
        Status.dwWaitHint = waitHint;
        Status.dwCheckPoint = state == ServiceStartPending || state == ServiceStopPending
            ? Status.dwCheckPoint + 1
            : 0;

        SetServiceStatus(_statusHandle, ref Status);
    }
}
