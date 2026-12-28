using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using LibreHardwareMonitor.Hardware;

namespace NexusLhmBridge;

/// <summary>
/// Samples LibreHardwareMonitor on a fixed interval and publishes each JSON-lines
/// snapshot to every connected named-pipe client. Runs inside the service, so the
/// caller never needs elevation.
/// </summary>
internal sealed class SnapshotPipeServer : IDisposable
{
    private const int MaxClients = 8;

    private readonly string _pipeName;
    private readonly int _intervalMs;
    private readonly CancellationTokenSource _cts = new();
    private readonly object _gate = new();

    private Computer? _computer;
    private Thread? _sampler;
    private Task? _acceptor;
    private string _latest = string.Empty;
    private long _version;

    internal SnapshotPipeServer(string pipeName, int intervalMs = 1000)
    {
        _pipeName = pipeName;
        _intervalMs = Math.Clamp(intervalMs, 250, 10_000);
    }

    internal void Start()
    {
        _computer = OpenComputer(includeControllers: true);

        _sampler = new Thread(SampleLoop)
        {
            IsBackground = true,
            Name = "Nexus-LHM-Sampler",
        };
        _sampler.Start();

        _acceptor = Task.Run(AcceptLoopAsync);
    }

    private static Computer CreateComputer(bool includeControllers)
    {
        var controllers = includeControllers && Program.ControllersEnabled;

        return new Computer
        {
            IsCpuEnabled = true,
            IsGpuEnabled = true,
            IsMemoryEnabled = true,
            IsMotherboardEnabled = true,
            IsControllerEnabled = controllers,
            IsNetworkEnabled = true,
            IsStorageEnabled = true,
            IsPowerMonitorEnabled = true,
        };
    }

    private static Computer OpenComputer(bool includeControllers)
    {
        var computer = CreateComputer(includeControllers);
        try
        {
            computer.Open();
            return computer;
        }
        catch (Exception ex)
        {
            Program.Log(
                $"Computer.Open failed (controllers={includeControllers}): " +
                $"{ex.GetType().Name}: {ex.Message}");
            try { computer.Close(); } catch { }
            if (!includeControllers)
                throw;

            // Em sessões de serviço o HidSharp pode não conseguir registar a
            // janela de notificação. Os sensores principais (CPU/GPU/RAM/
            // motherboard/discos/rede) não dependem de HID; o Kraken continua
            // a ser lido pelo liquidctl na aplicação.
            Program.Log("Retrying without controllers/HID.");
            return OpenComputer(includeControllers: false);
        }
    }

    private void SampleLoop()
    {
        while (!_cts.IsCancellationRequested)
        {
            try
            {
                _computer!.Accept(new Program.UpdateVisitor());
                var payload = Program.Capture(_computer);
                var json = System.Text.Json.JsonSerializer.Serialize(payload, Program.JsonOptions);
                Publish(json);
            }
            catch (Exception ex)
            {
                // Never kill the sampler: a single failing sensor cycle must not stop the service.
                Program.Log($"Capture error: {ex.GetType().Name}: {ex.Message}");
            }

            _cts.Token.WaitHandle.WaitOne(_intervalMs);
        }
    }

    private async Task AcceptLoopAsync()
    {
        PipeSecurity security;
        try
        {
            security = BuildPipeSecurity();
        }
        catch (Exception ex)
        {
            Program.Log($"Pipe security setup failed: {ex.GetType().Name}: {ex.Message}");
            return;
        }

        while (!_cts.IsCancellationRequested)
        {
            NamedPipeServerStream pipe;
            try
            {
                pipe = NamedPipeServerStreamAcl.Create(
                    _pipeName,
                    PipeDirection.Out,
                    MaxClients,
                    PipeTransmissionMode.Byte,
                    PipeOptions.Asynchronous,
                    0,
                    0,
                    security);
            }
            catch (Exception ex)
            {
                Program.Log($"Pipe creation failed: {ex.GetType().Name}: {ex.Message}");
                await Task.Delay(1000, _cts.Token).ConfigureAwait(false);
                continue;
            }

            try
            {
                await pipe.WaitForConnectionAsync(_cts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                pipe.Dispose();
                break;
            }
            catch (Exception ex)
            {
                Program.Log($"Pipe accept failed: {ex.GetType().Name}: {ex.Message}");
                pipe.Dispose();
                continue;
            }

            _ = Task.Run(() => ServeClient(pipe));
        }
    }

    private void ServeClient(NamedPipeServerStream pipe)
    {
        using (pipe)
        {
            var writer = new StreamWriter(pipe, new UTF8Encoding(false))
            {
                AutoFlush = true,
                NewLine = "\n",
            };
            long seen = 0;
            try
            {
                while (!_cts.IsCancellationRequested)
                {
                    var (version, json) = WaitForNewer(seen, 2000);
                    if (version <= seen || json.Length == 0)
                        continue;

                    writer.WriteLine(json);
                    seen = version;
                }
            }
            catch (IOException)
            {
                // Client closed the pipe: normal.
            }
            catch (ObjectDisposedException)
            {
            }
            catch (Exception ex)
            {
                Program.Log($"Client write failed: {ex.GetType().Name}: {ex.Message}");
            }
        }
    }

    private (long version, string json) WaitForNewer(long lastVersion, int timeoutMs)
    {
        lock (_gate)
        {
            if (_version <= lastVersion)
                Monitor.Wait(_gate, timeoutMs);

            return (_version, _latest);
        }
    }

    private void Publish(string json)
    {
        lock (_gate)
        {
            _latest = json;
            _version++;
            Monitor.PulseAll(_gate);
        }
    }

    private static PipeSecurity BuildPipeSecurity()
    {
        var security = new PipeSecurity();
        security.AddAccessRule(new PipeAccessRule(
            new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
            PipeAccessRights.FullControl,
            AccessControlType.Allow));
        // Interactive users only ever read from the pipe (it is created Out-only);
        // ReadWrite is required because GENERIC_READ also asks for attribute rights.
        security.AddAccessRule(new PipeAccessRule(
            new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
            PipeAccessRights.ReadWrite | PipeAccessRights.Synchronize,
            AccessControlType.Allow));
        return security;
    }

    public void Dispose()
    {
        try { _cts.Cancel(); } catch { }

        try { _computer?.Close(); } catch { }

        try
        {
            _sampler?.Join(3000);
        }
        catch { }

        try
        {
            _acceptor?.Wait(3000);
        }
        catch { }

        _cts.Dispose();
    }
}
