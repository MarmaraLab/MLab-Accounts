namespace MLab.Agent.Core;

public static class AppVersions
{
    /// <summary>
    /// Whether <paramref name="installed"/> is an older version than <paramref name="wanted"/>,
    /// comparing dot-separated numbers (26.02 &lt; 26.06, 8.9 &lt; 8.10, 3.0 = 3.0.0). Anything
    /// that isn't plain numbers is not older: an app is never downgraded or reinstalled on a guess.
    /// </summary>
    public static bool IsOlder(string? installed, string wanted)
    {
        if (Parse(installed) is not { } have || Parse(wanted) is not { } want) return false;
        for (var i = 0; i < Math.Max(have.Length, want.Length); i++)
        {
            var a = i < have.Length ? have[i] : 0;
            var b = i < want.Length ? want[i] : 0;
            if (a != b) return a < b;
        }
        return false;
    }

    static long[]? Parse(string? version)
    {
        if (string.IsNullOrWhiteSpace(version)) return null;
        var parts = version.Trim().Split('.');
        var numbers = new long[parts.Length];
        for (var i = 0; i < parts.Length; i++)
            if (!long.TryParse(parts[i], System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out numbers[i]))
                return null;
        return numbers;
    }
}
