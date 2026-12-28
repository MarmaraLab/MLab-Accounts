using System.Diagnostics.Eventing.Reader;
using System.Globalization;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

internal sealed class WinPcLog : IPcLog
{
    public PcLogRead Read(string log, long after, DateTimeOffset since, int max)
    {
        var condition = PcLogEvents.Sources[log];
        if (Newest(log) is not { } newest) return new PcLogRead([], after);
        if (newest == after) return new PcLogRead([], after);
        // A cleared log counts from 1 again.
        var where = after > 0 && newest > after
            ? $"EventRecordID>{after}"
            : $"TimeCreated[@SystemTime>='{since.UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ss.fffZ", CultureInfo.InvariantCulture)}']";
        var entries = new List<PcLogEntry>();
        // The newest ones, if there are too many.
        using (var reader = new EventLogReader(new EventLogQuery(log, PathType.LogName, $"*[System[{condition} and {where}]]") { ReverseDirection = true }))
        {
            while (entries.Count < max && reader.ReadEvent() is { } e)
                using (e) entries.Add(PcLogEntry.Parse(e.ToXml()));
        }
        entries.Reverse();
        // Not past what was there when it was read: an entry written meanwhile comes next time.
        return new PcLogRead(entries, Math.Max(newest, entries.Count > 0 ? entries[^1].Record : 0));
    }

    static long? Newest(string log)
    {
        using var reader = new EventLogReader(new EventLogQuery(log, PathType.LogName) { ReverseDirection = true });
        using var e = reader.ReadEvent();
        return e?.RecordId;
    }
}
