namespace MLab.Teacher.Core;

public static class Origins
{
    /// <summary>scheme://host:port, lowercase, with the port always written; null for anything but http(s).</summary>
    public static string? Of(Uri? uri) =>
        uri is { IsAbsoluteUri: true } && (uri.Scheme == Uri.UriSchemeHttps || uri.Scheme == Uri.UriSchemeHttp)
            ? $"{uri.Scheme}://{uri.IdnHost.ToLowerInvariant()}:{uri.Port}"
            : null;

    public static string? Of(string? url) => Uri.TryCreate(url, UriKind.Absolute, out var uri) ? Of(uri) : null;
}
