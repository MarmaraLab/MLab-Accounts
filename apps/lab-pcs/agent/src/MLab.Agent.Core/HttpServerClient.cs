using System.Net.Http.Json;
using System.Text;
using System.Text.Json;

namespace MLab.Agent.Core;

/// <summary>
/// Checks in with the management server. Authentication is the handler's job: on Windows it
/// sends Kerberos as the computer account (ADR 0006).
/// </summary>
public sealed class HttpServerClient(HttpClient http) : IServerClient
{
    public async Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct)
    {
        // Buffered content: a Negotiate challenge makes the handler send the body a second time.
        using var content = new StringContent(JsonSerializer.Serialize(report, Json.Options), Encoding.UTF8, "application/json");
        try
        {
            using var response = await http.PostAsync("api/agent/checkin", content, ct);
            response.EnsureSuccessStatusCode();
            return await response.Content.ReadFromJsonAsync<CheckInResponse>(Json.Options, ct) ?? new CheckInResponse();
        }
        catch (TaskCanceledException e) when (!ct.IsCancellationRequested)
        {
            // HttpClient reports its own timeout as a cancellation.
            throw new TimeoutException($"no answer from the server within {http.Timeout.TotalSeconds:0} s", e);
        }
    }
}

/// <summary>Used when no server URL is configured: the agent runs on its cached config.</summary>
public sealed class NoServerClient : IServerClient
{
    public Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct) =>
        throw new InvalidOperationException("no server URL is configured");
}
