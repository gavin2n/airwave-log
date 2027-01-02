using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Security;
using System.Text;
using System.Threading.Channels;

namespace AirwaveLog.Server;

/// <summary>
/// AOT-safe Cursor-on-Target (CoT 2.0) XML formatter for ATAK / WinTAK / iTAK.
/// </summary>
internal static class CotEventFormatter
{
    public static string MapTelemetryType(string source) => source.ToUpperInvariant() switch
    {
        "ADSB" or "ADS-B" => "a-n-A-C-F",
        "AIS" => "a-n-S",
        "APRS" => "a-n-G-U-C",
        "CLOSE_CALL" or "CLOSECALL" => "b-m-p-s-p-loc",
        "TPMS" => "b-m-p-s-m",
        "ACARS" or "VDL2" => "a-n-A-C-F",
        _ => "a-u-G"
    };

    public static string MapTransmissionType(TransmissionDto tx)
    {
        if (string.Equals(tx.Urgency, "EMERGENCY", StringComparison.OrdinalIgnoreCase))
            return "b-a-o-tbl";
        var mode = (tx.Mode ?? "").ToUpperInvariant();
        if (mode is "ADSB" or "ADS-B") return "a-n-A-C-F";
        if (mode == "AIS") return "a-n-S";
        if (mode == "APRS") return "a-n-G-U-C";
        return "b-m-p-s-p-loc";
    }

    public static string MapTransmissionType(TransmissionPayload tx, string urgency)
    {
        if (string.Equals(urgency, "EMERGENCY", StringComparison.OrdinalIgnoreCase))
            return "b-a-o-tbl";
        var mode = (tx.Mode ?? "").ToUpperInvariant();
        if (mode is "ADSB" or "ADS-B") return "a-n-A-C-F";
        if (mode == "AIS") return "a-n-S";
        if (mode == "APRS") return "a-n-G-U-C";
        return "b-m-p-s-p-loc";
    }

    internal static string EscapeXml(string? value, bool singleLine = true)
    {
        if (string.IsNullOrEmpty(value)) return "";
        var sb = new StringBuilder(value.Length);
        foreach (var ch in value)
        {
            if (ch is '\r' or '\n' or '\t')
            {
                sb.Append(singleLine ? ' ' : ch);
            }
            else if (ch < 0x20 || ch == 0x7F)
            {
                continue;
            }
            else
            {
                sb.Append(ch);
            }
        }
        return SecurityElement.Escape(sb.ToString()) ?? "";
    }

    private static string Esc(string? value) => EscapeXml(value, singleLine: true);

    private static string Truncate(string? value, int maxLen)
    {
        var s = (value ?? "").Trim();
        if (s.Length <= maxLen) return s;
        if (maxLen < 4) return s[..Math.Max(0, maxLen)];
        var end = maxLen - 3;
        if (end > 0 && char.IsHighSurrogate(s[end - 1])) end--;
        return s[..end] + "...";
    }

    private static string BuildEvent(
        string uid,
        string cotType,
        string observedUtc,
        int staleSeconds,
        double lat,
        double lon,
        double? altM,
        double? headingDeg,
        double? speedMps,
        string callsign,
        string remarks)
    {
        var start = Analyzer.ParseUtc(observedUtc);
        var stale = start.AddSeconds(Math.Clamp(staleSeconds, 30, 86400));
        var hae = (altM.HasValue && double.IsFinite(altM.Value) ? altM.Value : 0.0).ToString("F1", CultureInfo.InvariantCulture);
        var latStr = lat.ToString("F6", CultureInfo.InvariantCulture);
        var lonStr = lon.ToString("F6", CultureInfo.InvariantCulture);
        var timeStr = Analyzer.FormatUtc(start);
        var staleStr = Analyzer.FormatUtc(stale);

        var track = "";
        if ((headingDeg.HasValue && double.IsFinite(headingDeg.Value)) || (speedMps.HasValue && double.IsFinite(speedMps.Value)))
        {
            var course = (headingDeg.HasValue && double.IsFinite(headingDeg.Value) ? headingDeg.Value : 0.0).ToString("F1", CultureInfo.InvariantCulture);
            var speed = (speedMps.HasValue && double.IsFinite(speedMps.Value) ? speedMps.Value : 0.0).ToString("F1", CultureInfo.InvariantCulture);
            track = $"<track course=\"{course}\" speed=\"{speed}\"/>";
        }

        return $"<event version=\"2.0\" uid=\"{Esc(uid)}\" type=\"{Esc(cotType)}\" time=\"{timeStr}\" start=\"{timeStr}\" stale=\"{staleStr}\" how=\"m-g\">"
             + $"<point lat=\"{latStr}\" lon=\"{lonStr}\" hae=\"{hae}\" ce=\"9999999.0\" le=\"9999999.0\"/>"
             + $"<detail><contact callsign=\"{Esc(callsign)}\"/>{track}<remarks>{Esc(remarks)}</remarks></detail>"
             + "</event>";
    }

    public static string? FormatTransmission(TransmissionDto tx, int staleSeconds = 300)
    {
        if (!tx.Lat.HasValue || !tx.Lon.HasValue || !double.IsFinite(tx.Lat.Value) || !double.IsFinite(tx.Lon.Value)) return null;
        var freqMhz = (tx.FreqHz / 1_000_000.0).ToString("F3", CultureInfo.InvariantCulture);
        var callsign = string.IsNullOrWhiteSpace(tx.ChannelLabel) ? $"{freqMhz} MHz" : tx.ChannelLabel;
        var snrPart = tx.RssiDb.HasValue ? $" RSSI={tx.RssiDb.Value:F1}dB" : "";
        var snippet = Truncate(tx.Transcript, 200);
        var remarks = $"[Airwave {tx.Urgency}] {freqMhz} MHz {tx.Modulation} {tx.Band}{snrPart}"
                    + (snippet.Length > 0 ? $" | {snippet}" : "");
        return BuildEvent(
            uid: $"airwave-tx-{tx.ClientUuid}",
            cotType: MapTransmissionType(tx),
            observedUtc: tx.StartedUtc,
            staleSeconds: staleSeconds,
            lat: tx.Lat.Value,
            lon: tx.Lon.Value,
            altM: tx.AltM,
            headingDeg: tx.HeadingDeg,
            speedMps: tx.SpeedMps,
            callsign: callsign,
            remarks: remarks);
    }

    public static string? FormatTransmission(TransmissionPayload tx, string urgency, int staleSeconds = 300)
    {
        if (!tx.Lat.HasValue || !tx.Lon.HasValue || !double.IsFinite(tx.Lat.Value) || !double.IsFinite(tx.Lon.Value)) return null;
        var freqMhz = (tx.FreqHz / 1_000_000.0).ToString("F3", CultureInfo.InvariantCulture);
        var callsign = string.IsNullOrWhiteSpace(tx.ChannelLabel) ? $"{freqMhz} MHz" : tx.ChannelLabel;
        var snrPart = tx.RssiDb.HasValue ? $" RSSI={tx.RssiDb.Value:F1}dB" : "";
        var snippet = Truncate(tx.Transcript, 200);
        var remarks = $"[Airwave {urgency}] {freqMhz} MHz {tx.Modulation} {tx.Band}{snrPart}"
                    + (snippet.Length > 0 ? $" | {snippet}" : "");
        return BuildEvent(
            uid: $"airwave-tx-{tx.ClientUuid}",
            cotType: MapTransmissionType(tx, urgency),
            observedUtc: tx.StartedUtc,
            staleSeconds: staleSeconds,
            lat: tx.Lat.Value,
            lon: tx.Lon.Value,
            altM: tx.AltM,
            headingDeg: tx.HeadingDeg,
            speedMps: tx.SpeedMps,
            callsign: callsign,
            remarks: remarks);
    }

    public static string? FormatTelemetry(TelemetryDto tp, int staleSeconds = 180)
    {
        if (!tp.Lat.HasValue || !tp.Lon.HasValue || !double.IsFinite(tp.Lat.Value) || !double.IsFinite(tp.Lon.Value)) return null;
        var callsign = string.IsNullOrWhiteSpace(tp.CallsignOrName) ? $"{tp.Source}:{tp.TargetId}" : tp.CallsignOrName;
        var remarks = $"[Airwave {tp.Source}] id={tp.TargetId}";
        return BuildEvent(
            uid: $"airwave-tel-{tp.Source.ToLowerInvariant()}-{tp.TargetId}",
            cotType: MapTelemetryType(tp.Source),
            observedUtc: tp.ObservedUtc,
            staleSeconds: staleSeconds,
            lat: tp.Lat.Value,
            lon: tp.Lon.Value,
            altM: tp.AltM,
            headingDeg: tp.HeadingDeg,
            speedMps: tp.SpeedMps,
            callsign: callsign,
            remarks: remarks);
    }

    public static string? FormatTelemetry(TelemetryPayload tp, int staleSeconds = 180)
    {
        if (!tp.Lat.HasValue || !tp.Lon.HasValue || !double.IsFinite(tp.Lat.Value) || !double.IsFinite(tp.Lon.Value)) return null;
        var src = tp.Source.ToUpperInvariant();
        var callsign = string.IsNullOrWhiteSpace(tp.CallsignOrName) ? $"{src}:{tp.TargetId}" : tp.CallsignOrName;
        var remarks = $"[Airwave {src}] id={tp.TargetId}";
        return BuildEvent(
            uid: $"airwave-tel-{src.ToLowerInvariant()}-{tp.TargetId}",
            cotType: MapTelemetryType(src),
            observedUtc: tp.ObservedUtc,
            staleSeconds: staleSeconds,
            lat: tp.Lat.Value,
            lon: tp.Lon.Value,
            altM: tp.AltM,
            headingDeg: tp.HeadingDeg,
            speedMps: tp.SpeedMps,
            callsign: callsign,
            remarks: remarks);
    }

    public static string FormatEventsDocument(IEnumerable<string> events)
    {
        var sb = new StringBuilder();
        sb.AppendLine("<?xml version=\"1.0\" encoding=\"UTF-8\"?>");
        sb.AppendLine("<events>");
        foreach (var evt in events)
        {
            sb.Append("  ").AppendLine(evt);
        }
        sb.AppendLine("</events>");
        return sb.ToString();
    }
}

/// <summary>
/// Thread-safe fan-out broadcaster for live CoT XML events to TCP subscribers (ATAK / WinTAK / iTAK).
/// </summary>
internal sealed class CotBroadcaster
{
    public const int MaxSubscribers = 64;
    private readonly object _gate = new();
    private readonly List<Channel<string>> _clients = [];

    public int ClientCount
    {
        get { lock (_gate) return _clients.Count; }
    }

    public bool TrySubscribe(out Channel<string> channel, out ChannelReader<string> reader)
    {
        lock (_gate)
        {
            if (_clients.Count >= MaxSubscribers)
            {
                channel = null!;
                reader = null!;
                return false;
            }
            channel = Channel.CreateBounded<string>(new BoundedChannelOptions(128)
            {
                FullMode = BoundedChannelFullMode.DropOldest,
                SingleReader = true
            });
            _clients.Add(channel);
            reader = channel.Reader;
            return true;
        }
    }

    public void Unsubscribe(Channel<string> channel)
    {
        lock (_gate) _clients.Remove(channel);
        channel.Writer.TryComplete();
    }

    public void Broadcast(string singleLineEventXml)
    {
        if (string.IsNullOrWhiteSpace(singleLineEventXml)) return;
        var line = singleLineEventXml.EndsWith('\n') ? singleLineEventXml : singleLineEventXml + "\n";
        lock (_gate)
        {
            foreach (var ch in _clients) ch.Writer.TryWrite(line);
        }
    }

    public void BroadcastMany(IEnumerable<string> events)
    {
        var lines = new List<string>();
        foreach (var evt in events)
        {
            if (!string.IsNullOrWhiteSpace(evt))
                lines.Add(evt.EndsWith('\n') ? evt : evt + "\n");
        }
        if (lines.Count == 0) return;
        lock (_gate)
        {
            if (_clients.Count == 0) return;
            foreach (var line in lines)
                foreach (var ch in _clients) ch.Writer.TryWrite(line);
        }
    }
}

/// <summary>
/// Optional TCP streaming server pushing newline-delimited CoT XML to ATAK clients.
/// Enabled by setting AIRWAVE_COT_TCP_PORT (e.g. 8088).
/// </summary>
internal sealed class CotTcpServer : IAsyncDisposable
{
    private readonly TcpListener _listener;
    private readonly CotBroadcaster _broadcaster;
    private readonly Func<IReadOnlyList<string>> _snapshotProvider;
    private readonly CancellationTokenSource _cts = new();
    private readonly ConcurrentDictionary<Task, byte> _clientTasks = new();
    private Task? _acceptLoop;

    public int Port { get; }

    public CotTcpServer(int port, CotBroadcaster broadcaster, Func<IReadOnlyList<string>> snapshotProvider)
    {
        Port = port;
        _broadcaster = broadcaster;
        _snapshotProvider = snapshotProvider;
        _listener = new TcpListener(IPAddress.Any, port);
    }

    public void Start()
    {
        _listener.Start();
        _acceptLoop = Task.Run(() => AcceptLoopAsync(_cts.Token));
    }

    private async Task AcceptLoopAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            TcpClient client;
            try
            {
                client = await _listener.AcceptTcpClientAsync(ct);
            }
            catch (OperationCanceledException) { break; }
            catch (ObjectDisposedException) { break; }
            catch (SocketException) { break; }

            if (_clientTasks.Count >= CotBroadcaster.MaxSubscribers)
            {
                client.Dispose();
                continue;
            }
            // Do not pass ct to Task.Run so ownership of `client` always reaches HandleClientAsync's using block.
            Task? task = null;
            task = Task.Run(async () =>
            {
                try
                {
                    await HandleClientAsync(client, ct);
                }
                finally
                {
                    if (task is not null) _clientTasks.TryRemove(task, out _);
                }
            });
            _clientTasks[task] = 0;
        }
    }

    private async Task HandleClientAsync(TcpClient client, CancellationToken ct)
    {
        using var _ = client;
        if (!_broadcaster.TrySubscribe(out var channel, out var reader)) return;
        try
        {
            client.Client.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.KeepAlive, true);
            await using var stream = client.GetStream();

            // Drain incoming ATAK keepalive/PLI bytes so the OS receive buffer never stalls the socket.
            using var drainCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            var drainTask = Task.Run(async () =>
            {
                var buf = new byte[1024];
                try
                {
                    while (!drainCts.Token.IsCancellationRequested)
                    {
                        var read = await stream.ReadAsync(buf, drainCts.Token);
                        if (read == 0) break;
                    }
                }
                catch { }
            });

            try
            {
                var snapshot = _snapshotProvider();
                if (snapshot.Count > 0)
                {
                    var sb = new StringBuilder();
                    foreach (var evt in snapshot)
                        sb.Append(evt).Append('\n');
                    var bytes = Encoding.UTF8.GetBytes(sb.ToString());
                    using var writeCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
                    writeCts.CancelAfter(TimeSpan.FromSeconds(10));
                    await stream.WriteAsync(bytes, writeCts.Token);
                    await stream.FlushAsync(writeCts.Token);
                }

                await foreach (var line in reader.ReadAllAsync(ct))
                {
                    var bytes = Encoding.UTF8.GetBytes(line);
                    using var writeCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
                    writeCts.CancelAfter(TimeSpan.FromSeconds(10));
                    await stream.WriteAsync(bytes, writeCts.Token);
                    await stream.FlushAsync(writeCts.Token);
                }
            }
            finally
            {
                await drainCts.CancelAsync();
                try { await drainTask; } catch { }
            }
        }
        catch (OperationCanceledException) { }
        catch (IOException) { }
        catch (SocketException) { }
        catch (ObjectDisposedException) { }
        finally
        {
            _broadcaster.Unsubscribe(channel);
        }
    }

    public async ValueTask DisposeAsync()
    {
        await _cts.CancelAsync();
        try { _listener.Stop(); } catch { }
        if (_acceptLoop is not null)
        {
            try { await _acceptLoop; } catch { }
        }
        var tasks = _clientTasks.Keys.ToArray();
        if (tasks.Length > 0)
        {
            try
            {
                await Task.WhenAll(tasks).WaitAsync(TimeSpan.FromSeconds(2));
            }
            catch { }
        }
        _cts.Dispose();
    }
}
