using OtpNet;

namespace MLab.Agent.Core;

/// <summary>
/// ADR 0005's classroom code: TOTP (RFC 6238, HMAC-SHA1) with a long step, behind a fixed prefix
/// so the password passes the domain's complexity rules. TOTP for step <c>T</c> is HOTP with
/// counter <c>T</c>, so any authenticator app with the same secret and period shows the same digits.
/// </summary>
public static class OfflineCode
{
    public static long StepOf(DateTimeOffset time, int stepSeconds) =>
        Math.DivRem(time.ToUnixTimeSeconds(), stepSeconds, out var rem) - (rem < 0 ? 1 : 0);

    public static string Digits(byte[] secret, long step, int digits) =>
        new Hotp(secret, OtpHashMode.Sha1, digits).ComputeHOTP(step);

    public static string ForStep(byte[] secret, long step, int digits, string prefix) =>
        prefix + Digits(secret, step, digits);

    public static int SecondsLeft(DateTimeOffset time, int stepSeconds) =>
        stepSeconds - (int)(time.ToUnixTimeSeconds() - StepOf(time, stepSeconds) * stepSeconds);

    /// <summary>Decodes a base32 secret, ignoring case, spaces and padding.</summary>
    public static byte[] DecodeSecret(string base32)
    {
        var clean = new string(base32.Where(c => !char.IsWhiteSpace(c) && c != '=').ToArray()).ToUpperInvariant();
        if (clean.Length == 0 || clean.Any(c => !(c is >= 'A' and <= 'Z' or >= '2' and <= '7')))
            throw new FormatException("not base32");
        return Base32Encoding.ToBytes(clean);
    }
}
