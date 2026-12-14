using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace MLab.Agent.Core;

/// <summary>
/// Checks in with the management server. Authentication is the handler's job: on Windows it
/// sends Kerberos as the computer account (ADR 0006). Each call has its own timeout, so the
/// HttpClient's own should be infinite.
/// </summary>
public sealed class HttpServerClient(HttpClient http) : IServerClient
{
    public const int MaxWallpaperBytes = 20 * 1024 * 1024;
    public TimeSpan CheckInTimeout { get; init; } = TimeSpan.FromSeconds(30);
    /// <summary>Generous: a whole room may fetch a new wallpaper at once over Wi-Fi.</summary>
    public TimeSpan DownloadTimeout { get; init; } = TimeSpan.FromMinutes(5);
    /// <summary>Installers can be hundreds of MB, and a room downloads them at once over Wi-Fi.</summary>
    public TimeSpan AppDownloadTimeout { get; init; } = TimeSpan.FromMinutes(60);
    public const long MaxInstallerBytes = 4L * 1024 * 1024 * 1024;

    public Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct) =>
        WithTimeout(CheckInTimeout, ct, async token =>
        {
            // Buffered content: a Negotiate challenge makes the handler send the body a second time.
            using var content = new StringContent(JsonSerializer.Serialize(report, Json.Options), Encoding.UTF8, "application/json");
            using var response = await http.PostAsync("api/agent/checkin", content, token);
            response.EnsureSuccessStatusCode();
            return await response.Content.ReadFromJsonAsync<CheckInResponse>(Json.Options, token) ?? new CheckInResponse();
        });

    public Task<byte[]> GetWallpaperAsync(CancellationToken ct) =>
        WithTimeout(DownloadTimeout, ct, async token =>
        {
            using var response = await http.GetAsync("api/agent/wallpaper", HttpCompletionOption.ResponseHeadersRead, token);
            response.EnsureSuccessStatusCode();
            const string tooLarge = "the wallpaper is larger than 20 MiB";
            if (response.Content.Headers.ContentLength > MaxWallpaperBytes) throw new InvalidDataException(tooLarge);
            await using var stream = await response.Content.ReadAsStreamAsync(token);
            using var image = new MemoryStream();
            var buffer = new byte[81920];
            int read;
            while ((read = await stream.ReadAsync(buffer, token)) > 0)
            {
                if (image.Length + read > MaxWallpaperBytes) throw new InvalidDataException(tooLarge);
                image.Write(buffer, 0, read);
            }
            return image.ToArray();
        });

    public Task<string> DownloadAppAsync(string sha256, string file, CancellationToken ct) =>
        WithTimeout(AppDownloadTimeout, ct, async token =>
        {
            using var response = await http.GetAsync($"api/agent/apps/{Uri.EscapeDataString(sha256)}",
                HttpCompletionOption.ResponseHeadersRead, token);
            response.EnsureSuccessStatusCode();
            const string tooLarge = "the installer is larger than 4 GiB";
            if (response.Content.Headers.ContentLength > MaxInstallerBytes) throw new InvalidDataException(tooLarge);
            await using var stream = await response.Content.ReadAsStreamAsync(token);
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            await using (var output = new FileStream(file, FileMode.Create, FileAccess.Write, FileShare.None, 81920, useAsync: true))
            {
                var buffer = new byte[81920];
                long total = 0;
                int read;
                while ((read = await stream.ReadAsync(buffer, token)) > 0)
                {
                    total += read;
                    if (total > MaxInstallerBytes) throw new InvalidDataException(tooLarge);
                    hash.AppendData(buffer, 0, read);
                    await output.WriteAsync(buffer.AsMemory(0, read), token);
                }
            }
            return Convert.ToHexStringLower(hash.GetHashAndReset());
        });

    static async Task<T> WithTimeout<T>(TimeSpan timeout, CancellationToken ct, Func<CancellationToken, Task<T>> call)
    {
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(timeout);
        try
        {
            return await call(cts.Token);
        }
        catch (OperationCanceledException e) when (!ct.IsCancellationRequested)
        {
            throw new TimeoutException($"no answer from the server within {timeout.TotalSeconds:0} s", e);
        }
    }
}

/// <summary>Used when no server URL is configured: the agent runs on its cached config.</summary>
public sealed class NoServerClient : IServerClient
{
    public Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct) =>
        throw new InvalidOperationException("no server URL is configured");

    public Task<byte[]> GetWallpaperAsync(CancellationToken ct) =>
        throw new InvalidOperationException("no server URL is configured");

    public Task<string> DownloadAppAsync(string sha256, string file, CancellationToken ct) =>
        throw new InvalidOperationException("no server URL is configured");
}
