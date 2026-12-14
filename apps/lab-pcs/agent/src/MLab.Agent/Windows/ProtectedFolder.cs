using System.Security.AccessControl;
using System.Security.Principal;

namespace MLab.Agent.Windows;

/// <summary>A folder only SYSTEM and Administrators can change, owned by Administrators, with
/// none of its parent's permissions.</summary>
internal static class ProtectedFolder
{
    /// <summary>Creates the folder or resets its permissions. <paramref name="usersRead"/> lets
    /// everyone read it too.</summary>
    public static void Ensure(string path, bool usersRead)
    {
        var security = new DirectorySecurity();
        security.SetOwner(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null));
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        const InheritanceFlags inherit = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;
        foreach (var sid in new[] { WellKnownSidType.LocalSystemSid, WellKnownSidType.BuiltinAdministratorsSid })
            security.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid, null), FileSystemRights.FullControl,
                inherit, PropagationFlags.None, AccessControlType.Allow));
        if (usersRead)
            security.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinUsersSid, null),
                FileSystemRights.ReadAndExecute, inherit, PropagationFlags.None, AccessControlType.Allow));
        var dir = new DirectoryInfo(path);
        if (!dir.Exists) dir.Create(security);
        else dir.SetAccessControl(security);
    }
}
