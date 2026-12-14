using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// The wallpaper at a fixed path, which the lab PC GPO's Desktop Wallpaper policy names. Everyone
/// can read it; only SYSTEM and Administrators can change it.
/// </summary>
internal sealed class WinWallpaper : IWallpaper
{
    public static string Dir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Wallpaper");

    static string Target => Path.Combine(Dir, "wallpaper.jpg");

    public void Install(byte[] jpeg) => Replace(jpeg);

    public void InstallDefault() =>
        Replace(File.ReadAllBytes(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "Web", "Wallpaper", "Windows", "img0.jpg")));

    static void Replace(byte[] image)
    {
        EnsureDir();
        // Written next to it and moved over it, so a sign-in never reads half a file. Both inherit
        // the folder's permissions.
        var temp = Target + ".new";
        File.WriteAllBytes(temp, image);
        File.Move(temp, Target, overwrite: true);
    }

    static void EnsureDir() => ProtectedFolder.Ensure(Dir, usersRead: true);
}
