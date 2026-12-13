using System.Text;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public class OfflineCodeTests
{
    [Theory]
    [InlineData(59, "94287082")]
    [InlineData(1111111109, "07081804")]
    [InlineData(1234567890, "89005924")]
    [InlineData(2000000000, "69279037")]
    public void Matches_rfc6238_sha1_vectors(long unix, string expected)
    {
        var secret = Encoding.ASCII.GetBytes("12345678901234567890");
        var step = OfflineCode.StepOf(DateTimeOffset.FromUnixTimeSeconds(unix), 30);
        Assert.Equal(expected, OfflineCode.Digits(secret, step, 8));
    }

    // Shared with the server's tests (apps/lab-pcs/server/tests): both sides must agree.
    [Theory]
    [InlineData(1765000000, "Lab791072")]
    [InlineData(1765000599, "Lab543398")]
    [InlineData(1765000800, "Lab969798")]
    public void Matches_the_server_with_a_ten_minute_step(long unix, string expected)
    {
        var secret = OfflineCode.DecodeSecret("JBSWY3DPEHPK3PXP");
        var step = OfflineCode.StepOf(DateTimeOffset.FromUnixTimeSeconds(unix), 600);
        Assert.Equal(expected, OfflineCode.ForStep(secret, step, 6, "Lab"));
    }

    [Fact]
    public void Steps_and_time_left()
    {
        Assert.Equal(1, OfflineCode.StepOf(DateTimeOffset.FromUnixTimeSeconds(1199), 600));
        Assert.Equal(1, OfflineCode.SecondsLeft(DateTimeOffset.FromUnixTimeSeconds(1199), 600));
        Assert.Equal(2, OfflineCode.StepOf(DateTimeOffset.FromUnixTimeSeconds(1200), 600));
        Assert.Equal(600, OfflineCode.SecondsLeft(DateTimeOffset.FromUnixTimeSeconds(1200), 600));
    }

    [Fact]
    public void Decodes_messy_base32_and_rejects_junk()
    {
        Assert.Equal(OfflineCode.DecodeSecret("JBSWY3DPEHPK3PXP"), OfflineCode.DecodeSecret(" jbsw y3dp ehpk 3pxp== "));
        Assert.Throws<FormatException>(() => OfflineCode.DecodeSecret("JBSWY3DP1"));
        Assert.Throws<FormatException>(() => OfflineCode.DecodeSecret(""));
    }
}

public class OfflineModeTests
{
    static readonly DateTimeOffset T0 = DateTimeOffset.FromUnixTimeSeconds(1765000000);

    static readonly OfflineSettings Settings = new(
        OfflineCode.DecodeSecret("JBSWY3DPEHPK3PXP"), 600, 6, "Lab", TimeSpan.FromMinutes(2), TimeSpan.FromSeconds(30));

    /// <summary>Feeds a sequence of (seconds after T0, DC reachable, offline session) and collects actions.</summary>
    static (OfflineState State, List<OfflineAction> Actions) Run(OfflineSettings? settings, params (int At, bool Dc, bool Session)[] ticks)
    {
        var state = new OfflineState();
        var all = new List<OfflineAction>();
        foreach (var (at, dc, session) in ticks)
        {
            (state, var actions) = OfflineMode.Decide(state, settings, T0.AddSeconds(at), dc, session);
            all.AddRange(actions);
        }
        return (state, all);
    }

    [Fact]
    public void Disables_the_account_once_at_startup_and_then_stays_quiet()
    {
        var (state, actions) = Run(Settings, (0, true, false), (5, true, false), (600, true, false));
        Assert.Equal([new OfflineAction.Disable()], actions);
        Assert.Equal(OfflinePhase.Online, state.Phase);
    }

    [Fact]
    public void Enables_with_the_current_code_after_two_minutes_without_a_dc()
    {
        var (state, actions) = Run(Settings, (0, true, false), (10, false, false), (129, false, false), (130, false, false));
        Assert.Equal([new OfflineAction.Disable(), new OfflineAction.Enable("Lab791072")], actions);
        Assert.Equal(OfflinePhase.Offline, state.Phase);
    }

    [Fact]
    public void A_short_blip_does_not_open_the_room()
    {
        var (state, actions) = Run(Settings, (0, false, false), (100, true, false), (110, false, false), (200, false, false));
        Assert.Equal([new OfflineAction.Disable()], actions);
        Assert.Equal(OfflinePhase.Online, state.Phase);
    }

    [Fact]
    public void Rotates_the_password_at_each_step()
    {
        var (_, actions) = Run(Settings, (0, false, false), (120, false, false), (300, false, false), (599, false, false), (800, false, false));
        Assert.Equal(
            [new OfflineAction.Disable(), new OfflineAction.Enable("Lab791072"), new OfflineAction.SetPassword("Lab543398"), new OfflineAction.SetPassword("Lab969798")],
            actions);
    }

    [Fact]
    public void Turns_off_once_the_dc_is_back_for_a_while()
    {
        // T0 is 200 s before a step boundary; stay inside the first step.
        var (state, actions) = Run(Settings, (0, false, false), (120, false, false), (150, true, false), (179, true, false), (180, true, false));
        Assert.Equal([new OfflineAction.Disable(), new OfflineAction.Enable("Lab791072"), new OfflineAction.Disable()], actions);
        Assert.Equal(OfflinePhase.Online, state.Phase);
    }

    [Fact]
    public void Never_ends_a_lesson_in_progress()
    {
        var (state, actions) = Run(Settings,
            (0, false, false), (120, false, true), (200, true, true), (599, true, true), (700, true, true));
        Assert.Equal(OfflinePhase.Offline, state.Phase);
        Assert.DoesNotContain(actions.Skip(1), a => a is OfflineAction.Disable);

        (state, var after) = OfflineMode.Decide(state, Settings, T0.AddSeconds(710), true, false);
        Assert.Equal([new OfflineAction.Disable()], after);
        Assert.Equal(OfflinePhase.Online, state.Phase);
    }

    [Fact]
    public void After_a_restart_adopts_a_session_already_in_progress()
    {
        var (state, actions) = Run(Settings, (0, false, true));
        Assert.Equal([new OfflineAction.Enable("Lab791072")], actions);
        Assert.Equal(OfflinePhase.Offline, state.Phase);
    }

    [Fact]
    public void Without_a_secret_the_account_stays_off()
    {
        var (state, actions) = Run(null, (0, false, false), (600, false, false));
        Assert.Equal([new OfflineAction.Disable()], actions);
        Assert.Equal(OfflinePhase.Online, state.Phase);
    }

    [Fact]
    public void Losing_the_secret_mid_lesson_waits_for_the_logoff()
    {
        var (state, _) = Run(Settings, (0, false, false), (120, false, true));
        (state, var during) = OfflineMode.Decide(state, null, T0.AddSeconds(130), false, true);
        Assert.Empty(during);
        (_, var after) = OfflineMode.Decide(state, null, T0.AddSeconds(140), false, false);
        Assert.Equal([new OfflineAction.Disable()], after);
    }
}
