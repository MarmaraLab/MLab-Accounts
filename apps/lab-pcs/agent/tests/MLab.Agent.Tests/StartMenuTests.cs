using MLab.Agent.Core;
using Xunit;

namespace MLab.Agent.Tests;

public class StartMenuTests
{
    const string Menu = @"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\";

    static List<StartProgram> Programs(params (string Link, string Target, string Args)[] links) =>
        StartMenu.Programs(links.Select(l => new Shortcut(Menu + l.Link, l.Target, l.Args)), @"C:\Windows").ToList();

    [Fact]
    public void A_shortcut_becomes_a_quoted_command_line()
    {
        Assert.Equal(
            [new StartProgram("Editor", "\"C:\\Edit\\edit.EXE\" --new-window"),
             new StartProgram("Çizim 2.0", "\"C:\\Program Files\\Draw\\draw.exe\"")],
            Programs((@"Edit\Editor.lnk", @"C:\Edit\edit.EXE", " --new-window "), ("Çizim 2.0.lnk", @"C:\Program Files\Draw\draw.exe", "")));
    }

    [Fact]
    public void Leaves_out_documents_uninstallers_and_windows_own_tools()
    {
        Assert.Empty(Programs(
            ("Help.lnk", @"C:\Draw\help.chm", ""),
            ("Uninstall Draw.lnk", @"C:\Draw\remove.exe", ""),
            ("Draw'ı kaldır.lnk", @"C:\Draw\remove.exe", ""),
            ("Draw.lnk", @"C:\Draw\unins000.exe", ""),
            ("Remove.lnk", @"C:\WINDOWS\System32\msiexec.exe", "/x {1}"),
            ("Prompt.lnk", @"C:\Windows\System32\cmd.exe", "/k vars.bat"),
            ("Bad.lnk", "C:\\a\" b\\x.exe", ""),
            (new string('x', 65) + ".lnk", @"C:\Draw\long.exe", "")));
        // Only Windows' own folder, not one that starts like it.
        Assert.Single(Programs(("Old.lnk", @"C:\Windows.old\draw.exe", "")));
    }

    [Fact]
    public void Two_shortcuts_to_the_same_program_count_once()
    {
        Assert.Equal(["Draw"], Programs(("Draw.lnk", @"C:\Draw\draw.exe", ""), (@"Draw\Draw again.lnk", @"c:\draw\DRAW.exe", ""))
            .Select(p => p.Name));
    }

    [Fact]
    public void The_list_is_capped()
    {
        Assert.Equal(StartMenu.Max, Programs(Enumerable.Range(0, StartMenu.Max + 5)
            .Select(i => ($"P{i}.lnk", $@"C:\P\{i}.exe", "")).ToArray()).Count);
    }
}
