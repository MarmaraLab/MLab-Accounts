namespace MLab.Teacher.Core;

/// <summary>A small log for support: which Veyon windows were opened, what was refused. Never page
/// content. Starts again once it passes 1 MB.</summary>
public sealed class FileLog(string path)
{
    const long MaxBytes = 1024 * 1024;
    readonly Lock _lock = new();

    public void Write(string line)
    {
        lock (_lock)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                if (File.Exists(path) && new FileInfo(path).Length > MaxBytes) File.Delete(path);
                File.AppendAllText(path, $"{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss} {line}{Environment.NewLine}");
            }
            catch (IOException)
            {
                // A log that can't be written mustn't stop the program.
            }
            catch (UnauthorizedAccessException)
            {
            }
        }
    }
}
