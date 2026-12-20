namespace MLab.Teacher.Core;

public enum Navigation
{
    /// <summary>Load it in the program's window.</summary>
    Allow,
    /// <summary>Not ours: open it in the default browser instead.</summary>
    OpenOutside,
    /// <summary>Neither: a scheme the program has no business opening.</summary>
    Block,
}

/// <summary>
/// The program's window shows the dashboard and the sign-in pages the server names
/// (<c>/api/manage/app</c>: Authelia, for password sign-in), nothing else. The window has no address
/// bar, so any other site goes to the default browser, where its address is visible.
/// </summary>
public sealed class NavigationPolicy
{
    readonly HashSet<string> _allowed = new(StringComparer.Ordinal);

    public NavigationPolicy(Uri server) => _allowed.Add(Origins.Of(server)!);

    /// <summary>Origins from the server's <c>/api/manage/app</c>; anything not https is ignored.</summary>
    public void AllowFromServer(IEnumerable<string> origins)
    {
        foreach (var o in origins)
            if (Uri.TryCreate(o, UriKind.Absolute, out var uri) && uri.Scheme == Uri.UriSchemeHttps
                && uri.AbsolutePath == "/" && string.IsNullOrEmpty(uri.Query) && string.IsNullOrEmpty(uri.UserInfo))
                _allowed.Add(Origins.Of(uri)!);
    }

    public Navigation Decide(Uri target)
    {
        if (target.AbsoluteUri == "about:blank") return Navigation.Allow;
        if (target.Scheme == Uri.UriSchemeHttps && _allowed.Contains(Origins.Of(target)!)) return Navigation.Allow;
        // The dashboard's printable slips: blob:https://server/… URLs, which only a page of that
        // origin can make. They hold new passwords, so they stay in the program.
        if (target.Scheme == "blob" && Origins.Of(target.AbsolutePath) is { } inner && inner.StartsWith("https:", StringComparison.Ordinal)
            && _allowed.Contains(inner))
            return Navigation.Allow;
        return target.Scheme == Uri.UriSchemeHttps || target.Scheme == Uri.UriSchemeHttp ? Navigation.OpenOutside : Navigation.Block;
    }
}
