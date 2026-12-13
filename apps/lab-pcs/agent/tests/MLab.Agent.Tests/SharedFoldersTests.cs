using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public class SharedFoldersTests
{
    const string Domain = "S-1-5-21-900-800-700";
    const string Student = Domain + "-1105";
    const string OtherStudent = Domain + "-1106";
    const string KeptAdmin = Domain + "-1110";
    const string Everyone = "S-1-1-0", AuthUsers = "S-1-5-11", Users = "S-1-5-32-545", Interactive = "S-1-5-4",
        Batch = "S-1-5-3", Service = "S-1-5-6", CreatorOwner = "S-1-3-0", System = "S-1-5-18", Admins = "S-1-5-32-544";
    const AceInheritance OI = AceInheritance.ObjectInherit, CI = AceInheritance.ContainerInherit,
        IO = AceInheritance.InheritOnly, None = AceInheritance.None;
    // Rights as icacls spells them.
    const int F = 0x1F01FF, M = 0x1301BF, RX = 0x1200A9, AD = 0x4, WD = 0x2, WEA = 0x10, WA = 0x100, DC = 0x40;

    static readonly IReadOnlySet<string> Groups = SharedFolders.StudentGroups(Domain);

    static AceInfo A(string sid, int mask, AceInheritance flags = None, bool inherited = false) => new(sid, true, mask, flags, inherited);

    // The access lists of a Windows 11 24H2 install, as icacls showed them on the trial laptop.
    internal static readonly IReadOnlyList<AceInfo> DriveRoot =
        [A(Admins, F, OI | CI), A(System, F, OI | CI), A(Users, RX, OI | CI), A(AuthUsers, M, OI | CI | IO), A(AuthUsers, AD)];
    internal static readonly IReadOnlyList<AceInfo> ProgramData =
        [A(System, F, OI | CI), A(Admins, F, OI | CI), A(CreatorOwner, F, OI | CI | IO), A(Users, RX, OI | CI),
         A(Users, WD | AD | WEA | WA, CI)];
    internal static readonly IReadOnlyList<AceInfo> Public =
        [A(Admins, F, OI | CI), A(CreatorOwner, F, OI | CI | IO), A(System, F, OI | CI),
         A(Interactive, M | DC, OI | CI | IO), A(Interactive, RX | WD | AD),
         A(Service, M | DC, OI | CI | IO), A(Service, RX | WD | AD),
         A(Batch, M | DC, OI | CI | IO), A(Batch, RX | WD | AD)];

    [Fact]
    public void The_drive_root_loses_only_the_right_to_add_folders()
    {
        var closed = SharedFolders.CloseTopLevel(DriveRoot, Groups)!;
        Assert.Equal(DriveRoot.Take(4), closed); // Modify for subfolders stays as it was
        Assert.False(SharedFolders.StudentsCanCreate(closed, Groups));
    }

    [Fact]
    public void ProgramData_keeps_what_its_subfolders_inherit()
    {
        Assert.True(SharedFolders.StudentsCanCreate(ProgramData, Groups));
        var closed = SharedFolders.CloseTopLevel(ProgramData, Groups)!;
        Assert.Equal(A(Users, WD | AD | WEA | WA, CI | IO), closed[^1]);
        Assert.Equal(ProgramData.Count, closed.Count);
        Assert.False(SharedFolders.StudentsCanCreate(closed, Groups));
    }

    [Fact]
    public void Public_stays_readable_and_services_keep_their_rights()
    {
        var closed = SharedFolders.CloseTopLevel(Public, Groups)!;
        Assert.Contains(A(Interactive, RX), closed);
        Assert.Contains(A(Batch, RX), closed);
        Assert.Contains(A(Service, RX | WD | AD), closed);
        Assert.Contains(A(Interactive, M | DC, OI | CI | IO), closed); // Documents and the rest inherit as before
        Assert.False(SharedFolders.StudentsCanCreate(closed, Groups));
    }

    [Fact]
    public void An_inherited_right_with_reading_in_it_becomes_two_entries()
    {
        var closed = SharedFolders.CloseTopLevel([A(Users, M, OI | CI)], Groups)!;
        Assert.Equal([A(Users, M, OI | CI | IO), A(Users, M & ~SharedFolders.WriteRights)], closed);
        Assert.Equal(0, closed[1].Mask & SharedFolders.WriteRights);
        Assert.NotEqual(0, closed[1].Mask & 0x1); // can still list the folder
    }

    [Fact]
    public void Closing_twice_changes_nothing_the_second_time()
    {
        foreach (var acl in new[] { DriveRoot, ProgramData, Public })
            Assert.Null(SharedFolders.CloseTopLevel(SharedFolders.CloseTopLevel(acl, Groups)!, Groups));
    }

    [Fact]
    public void Leaves_admins_inherited_entries_and_denials_alone()
    {
        IReadOnlyList<AceInfo> acl =
            [new(Everyone, false, WD, None, false), A(Admins, F, OI | CI), A(Users, M, OI | CI, inherited: true), A(KeptAdmin, M)];
        Assert.Null(SharedFolders.CloseTopLevel(acl, Groups));
    }

    [Fact]
    public void Generic_write_counts_as_writing()
    {
        const int genericWrite = 0x40000000;
        Assert.True(SharedFolders.StudentsCanCreate([A(Everyone, genericWrite)], Groups));
        Assert.False(SharedFolders.StudentsCanCreate(SharedFolders.CloseTopLevel([A(Everyone, genericWrite)], Groups)!, Groups));
    }

    [Fact]
    public void A_denial_beats_an_allowance_and_inherit_only_entries_do_not_apply_here()
    {
        Assert.False(SharedFolders.StudentsCanCreate([A(Users, M), new(Interactive, false, AD | WD, None, false)], Groups));
        Assert.False(SharedFolders.StudentsCanCreate([A(Users, M, OI | CI | IO)], Groups));
        Assert.False(SharedFolders.StudentsCanCreate([A(Service, M)], Groups));
        Assert.True(SharedFolders.StudentsCanCreate([A(Domain + "-513", AD)], Groups)); // Domain Users
    }

    [Theory]
    [InlineData(@"C:\ProgramData\App", true)]
    [InlineData(@"c:\programdata\app\", true)]
    [InlineData(@"C:\ProgramData\App\Sub", true)]
    [InlineData(@"C:\ProgramData\Apple", false)]
    [InlineData(@"C:\ProgramData", false)]
    public void Paths_compare_without_case_and_by_whole_folder(string path, bool under) =>
        Assert.Equal(under, SharedFolders.IsAtOrUnder(path, [@"C:\ProgramData\App"]));

    // --- The sweep ----------------------------------------------------------------------

    static readonly Func<string?, bool> IsStudent = sid => sid is Student or OtherStudent;

    static SweepResult Sweep(FakeTree fs, string[]? alwaysCheck = null, string[]? skip = null, string[]? roots = null) =>
        SharedSweep.Run(fs, roots ?? [@"C:\"], alwaysCheck ?? [], skip ?? [], Groups, IsStudent, CancellationToken.None);

    [Fact]
    public void Deletes_what_students_own_where_they_can_write()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\ProgramData", FakeTree.Writable)
            .File(@"C:\ProgramData\game.exe", Student)
            .Dir(@"C:\ProgramData\stash", FakeTree.Writable, owner: OtherStudent)
            .File(@"C:\ProgramData\stash\answers.txt", OtherStudent)
            .File(@"C:\ProgramData\app.db", FakeTree.System)
            .File(@"C:\ProgramData\notes.txt", KeptAdmin)
            .Dir(@"C:\ProgramData\Vendor", FakeTree.Writable, owner: FakeTree.Admins)
            .File(@"C:\ProgramData\Vendor\cheat.dll", Student);

        var r = Sweep(fs);
        Assert.Equal([@"C:\ProgramData\game.exe", @"C:\ProgramData\stash", @"C:\ProgramData\Vendor\cheat.dll"], fs.Deleted);
        Assert.Equal((3, 0), (r.Deleted, r.Failed));
        Assert.True(fs.Exists(@"C:\ProgramData\app.db"));
        Assert.True(fs.Exists(@"C:\ProgramData\notes.txt"));
        Assert.DoesNotContain(@"C:\ProgramData\stash", fs.Listed); // deleted whole, not walked
    }

    [Fact]
    public void Leaves_student_files_where_students_cannot_write()
    {
        // Put there by an admin, say, with the student as owner: not ours to judge.
        var fs = new FakeTree().Dir(@"C:\").Dir(@"C:\Program Files").File(@"C:\Program Files\tool.exe", Student);
        Sweep(fs);
        Assert.Empty(fs.Deleted);
        Assert.Contains(@"C:\Program Files", fs.Listed);
    }

    [Fact]
    public void Deletes_a_students_link_without_following_it_and_never_enters_other_links()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\Temp", FakeTree.Writable)
            .Link(@"C:\Temp\windows", Student)           // a junction to C:\Windows, say
            .Link(@"C:\Temp\vendor-link", FakeTree.Admins) // an installer's
            .Dir(@"C:\Users\Public", FakeTree.Writable)
            .Link(@"C:\Users\Public\Libraries", FakeTree.System);

        Sweep(fs, roots: [@"C:\", @"C:\Users\Public"]);
        Assert.Equal([@"C:\Temp\windows"], fs.Deleted);
        Assert.True(fs.Exists(@"C:\Temp\vendor-link"));
        Assert.DoesNotContain(fs.Listed, l => l.EndsWith("link", StringComparison.Ordinal) || l.EndsWith("Libraries", StringComparison.Ordinal));
    }

    [Fact]
    public void Never_enters_skipped_folders()
    {
        var fs = new FakeTree()
            .Dir(@"C:\", FakeTree.Writable)
            .Dir(@"C:\Users")
            .Dir(@"C:\Users\25-1105", owner: Student).File(@"C:\Users\25-1105\ntuser.dat", Student)
            .Dir(@"C:\Windows")
            .Dir(@"C:\Windows\System32")
            .Dir(@"C:\Windows\System32\Tasks", FakeTree.Writable)
            .File(@"C:\Windows\System32\Tasks\StudentTask", Student)
            .Dir(@"C:\keep-me", FakeTree.Writable).File(@"C:\keep-me\data", Student);

        Sweep(fs, skip: [@"C:\Users", @"C:\Windows\System32\Tasks", @"C:\keep-me"]);
        Assert.Empty(fs.Deleted);
        Assert.DoesNotContain(@"C:\Users", fs.Listed);
        Assert.DoesNotContain(@"C:\Windows\System32\Tasks", fs.Listed);
    }

    [Fact]
    public void Walks_a_root_inside_a_skipped_folder_but_not_a_skipped_folder_inside_it()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\Users")
            .Dir(@"C:\Users\25-1105", FakeTree.Writable).File(@"C:\Users\25-1105\notes", Student)
            .Dir(@"C:\Users\Public", FakeTree.Writable)
            .Dir(@"C:\Users\Public\Documents", FakeTree.Writable).File(@"C:\Users\Public\Documents\a.txt", Student)
            .Dir(@"C:\Users\Public\Kept", FakeTree.Writable).File(@"C:\Users\Public\Kept\b.txt", Student);

        Sweep(fs, roots: [@"C:\", @"C:\Users\Public"], skip: [@"C:\Users", @"C:\Users\Public\Kept"]);
        Assert.Equal([@"C:\Users\Public\Documents\a.txt"], fs.Deleted);
    }

    [Fact]
    public void Checks_closed_folders_and_recycle_bins_even_though_students_cannot_add_there_now()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\old-stash", owner: Student)
            .Dir(@"C:\$Recycle.Bin")
            .Dir(@"C:\$Recycle.Bin\" + Student, owner: Student)
            .Dir(@"C:\$Recycle.Bin\S-1-5-21-111-222-333-1001", owner: "S-1-5-21-111-222-333-1001");

        Sweep(fs, alwaysCheck: [@"C:\", @"C:\$Recycle.Bin"]);
        Assert.Equal([@"C:\$Recycle.Bin\" + Student, @"C:\old-stash"], fs.Deleted.Order(StringComparer.Ordinal));
    }

    [Fact]
    public void Counts_what_is_in_use_and_carries_on_past_unreadable_folders()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\Locked", FakeTree.Writable)
            .Dir(@"C:\Temp", FakeTree.Writable)
            .File(@"C:\Temp\open.log", Student, inUse: true)
            .File(@"C:\Temp\old.log", Student);
        fs[@"C:\Locked"].Unreadable = true;

        var r = Sweep(fs);
        Assert.Equal((1, 1), (r.Deleted, r.Failed));
        Assert.True(fs.Exists(@"C:\Temp\open.log"));
    }

    [Fact]
    public void Leaves_what_changed_hands_after_the_sweep_looked()
    {
        var fs = new FakeTree()
            .Dir(@"C:\")
            .Dir(@"C:\Temp", FakeTree.Writable)
            .File(@"C:\Temp\swapped", Student);
        fs[@"C:\Temp\swapped"].SwappedTo = FakeTree.System;

        var r = Sweep(fs);
        Assert.Equal((0, 1), (r.Deleted, r.Failed));
        Assert.True(fs.Exists(@"C:\Temp\swapped"));
    }
}
