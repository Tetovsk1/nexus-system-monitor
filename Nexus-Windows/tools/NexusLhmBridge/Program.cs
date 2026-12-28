using System.Text.Json;
using LibreHardwareMonitor.Hardware;

namespace NexusLhmBridge;

internal static class Program
{
    private const int BridgeProtocolVersion = 2;
    private const int DefaultIntervalMs = 1000;

    internal static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase
    };

    private static TextWriter? _serviceLog;

    internal static bool ControllersEnabled = true;

    private static int Main(string[] args)
    {
        // O HidSharp falha em algumas sessões de serviço (RegisterClass numa
        // thread de fundo). O serviço arranca sem controladores HID; a app
        // continua a ler o Kraken pelo liquidctl. O modo processo mantém-nos.
        if (Array.Exists(args, a => string.Equals(a, "--no-controllers", StringComparison.OrdinalIgnoreCase))
            || string.Equals(Environment.GetEnvironmentVariable("NEXUS_BRIDGE_NO_CONTROLLERS"), "1", StringComparison.Ordinal))
            ControllersEnabled = false;

        if (Array.Exists(args, a => string.Equals(a, "--service", StringComparison.OrdinalIgnoreCase)))
            return ServiceHost.Run();

        if (Array.Exists(args, a => string.Equals(a, "--pipe-only", StringComparison.OrdinalIgnoreCase)))
            return RunPipeOnly(ParseInterval(args));

        Console.OutputEncoding = System.Text.Encoding.UTF8;
        Console.InputEncoding = System.Text.Encoding.UTF8;
        var intervalMs = ParseInterval(args);

        var computer = new Computer
        {
            IsCpuEnabled = true,
            IsGpuEnabled = true,
            IsMemoryEnabled = true,
            IsMotherboardEnabled = true,
            IsControllerEnabled = true,
            IsNetworkEnabled = true,
            IsStorageEnabled = true,
            IsPowerMonitorEnabled = true,
        };

        try
        {
            computer.Open();
            var shutdownTask = Task.Run(() => Console.ReadLine());
            while (!shutdownTask.IsCompleted)
            {
                try
                {
                    computer.Accept(new UpdateVisitor());
                    var payload = Capture(computer);
                    Console.WriteLine(JsonSerializer.Serialize(payload, JsonOptions));
                    Console.Out.Flush();
                }
                catch (Exception ex)
                {
                    // Keep stdout as a strict JSON-lines channel. Diagnostics go to stderr.
                    Console.Error.WriteLine($"Capture error: {ex.GetType().Name}: {ex.Message}");
                }

                if (shutdownTask.Wait(intervalMs))
                    break;
            }
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Bridge startup failed: {ex}");
            return 2;
        }
        finally
        {
            try { computer.Close(); } catch { }
        }
    }

    /// <summary>
    /// Runs the named-pipe publisher without the Service Control Manager.
    /// Used by the installer's self-test and by the automated integration test.
    /// </summary>
    private static int RunPipeOnly(int intervalMs)
    {
        using var server = new SnapshotPipeServer(ServiceHost.PipeName, intervalMs);
        try
        {
            server.Start();
            Console.Error.WriteLine($"NexusLhmBridge listening on \\\\.\\pipe\\{ServiceHost.PipeName}");
            while (true)
                Thread.Sleep(500);
        }
        catch (Exception ex)
        {
            Log($"Pipe-only mode failed: {ex.Message}");
            return 2;
        }
        finally
        {
            CloseServiceLog();
        }
    }

    private static int ParseInterval(string[] args)
    {
        for (var i = 0; i < args.Length - 1; i++)
        {
            if (args[i] == "--interval-ms" && int.TryParse(args[i + 1], out var value))
                return Math.Clamp(value, 500, 10000);
        }
        return DefaultIntervalMs;
    }

    internal static SnapshotDto Capture(Computer computer)
    {
        var hardware = new List<HardwareDto>();
        foreach (var item in computer.Hardware)
            AddHardware(item, hardware, parentIdentifier: null);

        return new SnapshotDto(
            BridgeProtocolVersion,
            DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
            typeof(Computer).Assembly.GetName().Version?.ToString() ?? "unknown",
            hardware);
    }

    private static void AddHardware(
        IHardware hardware,
        List<HardwareDto> output,
        string? parentIdentifier)
    {
        var sensors = new List<SensorDto>();
        foreach (var sensor in hardware.Sensors)
        {
            sensors.Add(new SensorDto(
                sensor.Name,
                sensor.SensorType.ToString(),
                sensor.Identifier.ToString(),
                FiniteOrNull(sensor.Value),
                FiniteOrNull(sensor.Min),
                FiniteOrNull(sensor.Max)));
        }

        output.Add(new HardwareDto(
            hardware.Name,
            hardware.HardwareType.ToString(),
            hardware.Identifier.ToString(),
            parentIdentifier,
            sensors));

        var currentIdentifier = hardware.Identifier.ToString();
        foreach (var child in hardware.SubHardware)
            AddHardware(child, output, currentIdentifier);
    }

    internal sealed class UpdateVisitor : IVisitor
    {
        public void VisitComputer(IComputer computer) => computer.Traverse(this);
        public void VisitHardware(IHardware hardware)
        {
            hardware.Update();
            foreach (var subHardware in hardware.SubHardware)
                subHardware.Accept(this);
        }
        public void VisitSensor(ISensor sensor) { }
        public void VisitParameter(IParameter parameter) { }
    }

    private static float? FiniteOrNull(float? value)
        => value.HasValue && float.IsFinite(value.Value) ? value.Value : null;

    /// <summary>Service mode has no console, so diagnostics go to ProgramData.</summary>
    internal static void OpenServiceLog()
    {
        try
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                "NexusLhmBridge");
            Directory.CreateDirectory(dir);
            _serviceLog = TextWriter.Synchronized(new StreamWriter(
                Path.Combine(dir, "service.log"),
                append: true,
                new System.Text.UTF8Encoding(false))
            {
                AutoFlush = true
            });
        }
        catch
        {
            _serviceLog = null;
        }
    }

    internal static void CloseServiceLog()
    {
        try { _serviceLog?.Flush(); _serviceLog?.Dispose(); } catch { }
        _serviceLog = null;
    }

    internal static void Log(string message)
    {
        var line = $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} {message}";
        if (_serviceLog is not null)
        {
            try { _serviceLog.WriteLine(line); return; } catch { }
        }

        try { Console.Error.WriteLine(message); } catch { }
    }

    internal sealed record SnapshotDto(
        int BridgeVersion,
        double CapturedAt,
        string LhmVersion,
        List<HardwareDto> Hardware);

    internal sealed record HardwareDto(
        string Name,
        string HardwareType,
        string Identifier,
        string? ParentIdentifier,
        List<SensorDto> Sensors);

    internal sealed record SensorDto(
        string Name,
        string SensorType,
        string Identifier,
        float? Value,
        float? Min,
        float? Max);
}
