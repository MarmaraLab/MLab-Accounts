using System.Security.Cryptography;

namespace MLab.Agent.Core;

public static class Passwords
{
    const string Upper = "ABCDEFGHJKLMNPQRSTUVWXYZ";
    const string Lower = "abcdefghijkmnopqrstuvwxyz";
    const string Digit = "23456789";
    const string Symbol = "!#%+-.:=?@_";

    /// <summary>
    /// A throwaway password for the disabled offline account: long, random, and with every
    /// character class, so it passes any complexity policy. Nobody ever sees it.
    /// </summary>
    public static string Random(int length = 24)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(length, 8);
        var all = Upper + Lower + Digit + Symbol;
        var chars = new char[length];
        chars[0] = RandomNumberGenerator.GetItems<char>(Upper, 1)[0];
        chars[1] = RandomNumberGenerator.GetItems<char>(Lower, 1)[0];
        chars[2] = RandomNumberGenerator.GetItems<char>(Digit, 1)[0];
        chars[3] = RandomNumberGenerator.GetItems<char>(Symbol, 1)[0];
        RandomNumberGenerator.GetItems<char>(all, length - 4).CopyTo(chars, 4);
        RandomNumberGenerator.Shuffle<char>(chars);
        return new string(chars);
    }
}
