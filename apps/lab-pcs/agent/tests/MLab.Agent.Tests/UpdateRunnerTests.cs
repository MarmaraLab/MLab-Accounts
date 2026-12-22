using Microsoft.Extensions.Time.Testing;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

/// <summary>The swap and its undo (ADR 0017), against a fake PC.</summary>
public class UpdateRunnerTests
{
    static readonly string Sha = new('a', 64);

    sealed class Host : IUpdateHost
    {
        public UpdatePlan? Plan = new() { Version = "0.2.0", Sha256 = Sha };
        public string Exe = "old";
        public readonly List<string> Done = [];
        public FailedUpdate? Failure;
        public bool Finished;
        public bool NewWorks = true;
        public bool NewStarts = true;
        public int OldFails;
        public Action? OnPoll;

        public UpdatePlan? Load() => Plan;
        public void Save(UpdatePlan plan) => Plan = plan;
        public bool Installed(string sha256) => Exe == "new" && sha256 == Sha;
        public void InstallNew()
        {
            Done.Add("new");
            Exe = "new";
            if (!NewStarts) throw new TimeoutException("the service didn't start");
        }
        public void InstallOld()
        {
            Done.Add("old");
            if (OldFails-- > 0) throw new IOException("in use");
            Exe = "old";
        }
        public bool CheckedIn(string version)
        {
            OnPoll?.Invoke();
            return Exe == "new" && NewWorks && version == "0.2.0";
        }
        public void Finish(FailedUpdate? failure) => (Finished, Failure, Plan) = (true, failure, null);
    }

    /// <summary>Moves the clock on until the runner is done, however far behind its continuations are.</summary>
    static async Task Run(Host host)
    {
        var time = new FakeTimeProvider();
        var run = new UpdateRunner(host, time).RunAsync(CancellationToken.None);
        var giveUp = DateTime.UtcNow.AddSeconds(20);
        while (!run.IsCompleted && DateTime.UtcNow < giveUp)
        {
            time.Advance(TimeSpan.FromSeconds(1));
            await Task.Yield();
        }
        Assert.True(run.IsCompleted, "the runner never finished");
        await run;
    }

    [Fact]
    public async Task Keeps_the_new_version_once_it_checked_in()
    {
        var h = new Host();
        await Run(h);
        Assert.Equal(("new", true, null), (h.Exe, h.Finished, h.Failure));
        Assert.Equal(["new"], h.Done);
    }

    [Theory]
    [InlineData(true, "check in")]
    [InlineData(false, "didn't start")]
    public async Task Puts_the_old_version_back_if_the_new_one_doesnt_work(bool starts, string why)
    {
        var h = new Host { NewWorks = false, NewStarts = starts };
        await Run(h);
        Assert.Equal("old", h.Exe);
        Assert.True(h.Finished);
        Assert.Contains(why, h.Failure!.Error);
        Assert.Equal(("0.2.0", Sha), (h.Failure.Version, h.Failure.Sha256));
    }

    [Fact]
    public async Task Keeps_trying_to_put_the_old_version_back()
    {
        var h = new Host { NewWorks = false, OldFails = 3 };
        await Run(h);
        Assert.Equal("old", h.Exe);
        Assert.NotNull(h.Failure);
    }

    [Fact]
    public async Task After_a_restart_it_watches_the_new_version_again_without_reinstalling_it()
    {
        var h = new Host { Exe = "new" };
        h.Plan = h.Plan! with { Runs = 1 };
        await Run(h);
        Assert.Empty(h.Done);
        Assert.Equal("new", h.Exe);
        Assert.Null(h.Failure);
    }

    [Fact]
    public async Task After_a_restart_while_undoing_it_goes_on_undoing()
    {
        var h = new Host { Exe = "new" };
        h.Plan = h.Plan! with { Runs = 1, Undo = "the new version didn't check in" };
        await Run(h);
        Assert.Equal(["old"], h.Done);
        Assert.Equal("the new version didn't check in", h.Failure!.Error);
    }

    [Fact]
    public async Task Gives_up_when_the_pc_keeps_restarting()
    {
        var h = new Host { Exe = "new" };
        h.Plan = h.Plan! with { Runs = UpdateRunner.MaxRuns };
        await Run(h);
        Assert.Equal("old", h.Exe);
        Assert.Contains("restarting", h.Failure!.Error);
    }

    [Fact]
    public async Task An_install_by_hand_meanwhile_is_left_alone()
    {
        var h = new Host { NewWorks = false };
        h.OnPoll = () => (h.Plan, h.Exe) = (null, "by hand");
        await Run(h);
        Assert.Equal("by hand", h.Exe);
        Assert.Equal(["new"], h.Done);
        Assert.False(h.Finished);
    }

    [Fact]
    public async Task Without_a_plan_it_only_cleans_up()
    {
        var h = new Host { Plan = null };
        await Run(h);
        Assert.Empty(h.Done);
        Assert.True(h.Finished);
    }
}
