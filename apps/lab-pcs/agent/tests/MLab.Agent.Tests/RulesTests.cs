using System.Xml.Linq;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public class ProfileWipeTests
{
    const string Machine = "S-1-5-21-111-222-333";
    const string Domain = "S-1-5-21-900-800-700";
    const string Student = "S-1-5-21-900-800-700-1105";
    const string Teacher = "S-1-5-21-900-800-700-1106";
    const string KeptAdmin = "S-1-5-21-900-800-700-1110";
    const string DomainAdministrator = "S-1-5-21-900-800-700-500";
    const string LocalUser = Machine + "-1001";
    const string Offline = Machine + "-1002";
    // A profile left by another domain, or by an earlier Windows install with another machine SID.
    const string Foreign = "S-1-5-21-555-666-777-1105";

    static ProfileInfo P(string sid, bool loaded = false, bool special = false) => new(sid, @"C:\Users\" + sid[^4..], loaded, special);

    [Fact]
    public void Deletes_domain_and_offline_profiles_only()
    {
        var plan = ProfileWipe.Plan(
            [P(Student), P(Teacher), P(KeptAdmin), P(DomainAdministrator), P(LocalUser), P(Offline), P(Foreign),
             P("S-1-5-18", special: true), P("S-1-5-19"), P("S-1-12-1-5-6-7-8"), P(Machine + "-500")],
            new StudentFilter(Domain, new HashSet<string> { KeptAdmin }, Offline));

        Assert.Equal([Student, Teacher, Offline], plan.Delete.Select(p => p.Sid));
        Assert.Equal(0, plan.Busy);
    }

    [Fact]
    public void Loaded_profiles_are_left_and_counted()
    {
        var plan = ProfileWipe.Plan([P(Student, loaded: true), P(Teacher)], new StudentFilter(Domain, new HashSet<string>(), null));
        Assert.Equal([Teacher], plan.Delete.Select(p => p.Sid));
        Assert.Equal(1, plan.Busy);
    }

    [Theory]
    [InlineData(null)] // not joined, or the SID couldn't be read
    [InlineData("")]
    [InlineData("S-1-5-32")] // not a domain SID
    public void Without_a_domain_only_the_offline_profile_goes(string? domain)
    {
        var plan = ProfileWipe.Plan([P(Student), P(LocalUser), P(Offline)], new StudentFilter(domain, new HashSet<string>(), Offline));
        Assert.Equal([Offline], plan.Delete.Select(p => p.Sid));
    }

    [Theory]
    [InlineData(Domain + "-513")]  // Domain Users: a file can be owned by a group
    [InlineData(Domain + "-512")]  // Domain Admins
    [InlineData(Domain + "-501")]  // Guest
    [InlineData(Domain + "-1105-7")] // not a user SID of this domain
    [InlineData(Domain + "-x")]
    [InlineData(Domain)]
    [InlineData(null)]
    public void The_domain_s_own_accounts_and_groups_are_not_students(string? sid) =>
        Assert.False(new StudentFilter(Domain, new HashSet<string>(), Offline).Matches(sid));
}

public class WifiTests
{
    static readonly Guid If = Guid.NewGuid();
    static readonly DateTimeOffset T0 = DateTimeOffset.FromUnixTimeSeconds(1765000000);
    static readonly WifiConfig School = new() { Ssid = "Okul", Key = "synthetic-pass-123" };

    static WifiInterface I(bool radio = true, bool hw = true, bool connected = true, string? ssid = "Okul") =>
        new(If, "Wi-Fi", radio, hw, connected, ssid);

    static readonly WifiInterface RadioOff = I(radio: false, connected: false, ssid: null);
    static readonly WifiInterface Disconnected = I(connected: false, ssid: null);

    static IReadOnlyList<WifiAction> At(WifiWatchdog w, WifiInterface i, double seconds) =>
        w.Check([i], School, T0.AddSeconds(seconds)).Actions;

    [Fact]
    public void Turns_the_radio_back_on_at_once_and_reports_once()
    {
        var w = new WifiWatchdog();
        var (a1, e1) = w.Check([RadioOff], School, T0);
        Assert.Equal([new WifiAction.RadioOn(If)], a1);
        Assert.Equal("radio-off", Assert.Single(e1).Data["condition"]);

        var (a2, e2) = w.Check([RadioOff], School, T0.AddSeconds(1));
        Assert.Empty(a2); // the radio is coming back: give it a moment
        Assert.Empty(e2);

        var (a3, e3) = w.Check([I()], School, T0.AddSeconds(2));
        Assert.Empty(a3);
        Assert.Equal("ok", Assert.Single(e3).Data["condition"]);
    }

    [Fact]
    public void Retries_a_lasting_problem_with_a_growing_wait()
    {
        var w = new WifiWatchdog();
        double[] attempts = [0, 2, 6, 14, 29, 44]; // waits 2, 4, 8, then 15 s at most
        var tried = Enumerable.Range(0, 45).Where(t => At(w, RadioOff, t).Count > 0).Select(t => (double)t);
        Assert.Equal(attempts, tried);
    }

    [Fact]
    public void Lets_windows_reconnect_by_itself_after_the_radio_comes_back()
    {
        var w = new WifiWatchdog();
        Assert.Equal([new WifiAction.RadioOn(If)], At(w, RadioOff, 0));
        Assert.Empty(At(w, Disconnected, 1)); // Windows is connecting on its own
        Assert.Equal([new WifiAction.Connect(If, "Okul")], At(w, Disconnected, 2));
    }

    [Fact]
    public void Reconnects_at_once_and_handles_a_radio_switched_off_straight_after()
    {
        var w = new WifiWatchdog();
        Assert.Empty(At(w, I(), 0));
        Assert.Equal([new WifiAction.Connect(If, "Okul")], At(w, Disconnected, 1));
        Assert.Equal([new WifiAction.RadioOn(If)], At(w, RadioOff, 1.5)); // a new action: no waiting
    }

    [Fact]
    public void Moves_the_pc_back_from_another_network()
    {
        var (actions, events) = new WifiWatchdog().Check([I(ssid: "Telefon")], School, T0);
        Assert.Equal([new WifiAction.Connect(If, "Okul")], actions);
        Assert.Equal("other-network", Assert.Single(events).Data["condition"]);
    }

    [Fact]
    public void A_hardware_switch_is_only_reported()
    {
        var (actions, events) = new WifiWatchdog().Check([I(hw: false, connected: false)], School, T0);
        Assert.Empty(actions);
        Assert.Equal("radio-off-hardware", Assert.Single(events).Data["condition"]);
    }

    [Fact]
    public void A_healthy_start_is_silent()
    {
        var (actions, events) = new WifiWatchdog().Check([I()], School, T0);
        Assert.Empty(actions);
        Assert.Empty(events);
    }

    static XNamespace V1 = "http://www.microsoft.com/networking/WLAN/profile/v1";

    [Fact]
    public void Builds_a_wpa2_profile_with_mac_randomization_off()
    {
        var xml = XDocument.Parse(WlanProfileXml.Build(new WifiConfig { Ssid = "Okul & <Lab> ğ", Key = "synthetic-pass-123", Hidden = true }));
        Assert.Equal("Okul & <Lab> ğ", xml.Descendants(V1 + "name").First().Value);
        Assert.Equal("4F6B756C2026203C4C61623E20C49F", xml.Descendants(V1 + "hex").Single().Value);
        Assert.Equal("true", xml.Descendants(V1 + "nonBroadcast").Single().Value);
        Assert.Equal("WPA2PSK", xml.Descendants(V1 + "authentication").Single().Value);
        Assert.Equal("passPhrase", xml.Descendants(V1 + "keyType").Single().Value);
        Assert.Equal("synthetic-pass-123", xml.Descendants(V1 + "keyMaterial").Single().Value);
        Assert.Equal("false", xml.Descendants().Single(e => e.Name.LocalName == "enableRandomization").Value);
    }

    [Fact]
    public void Builds_open_and_raw_key_profiles()
    {
        var open = XDocument.Parse(WlanProfileXml.Build(new WifiConfig { Ssid = "Misafir", Security = "open" }));
        Assert.Empty(open.Descendants(V1 + "sharedKey"));
        Assert.Equal("open", open.Descendants(V1 + "authentication").Single().Value);

        var raw = XDocument.Parse(WlanProfileXml.Build(new WifiConfig { Ssid = "Okul", Key = new string('a', 64) }));
        Assert.Equal("networkKey", raw.Descendants(V1 + "keyType").Single().Value);
    }
}

public class ConfigRulesTests
{
    static readonly AgentConfig Good = new()
    {
        Version = "1",
        Offline = new OfflineConfig { Secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", Room = "lab-1" },
        Wifi = new WifiConfig { Ssid = "Okul", Key = "synthetic-pass-123", Allowed = ["Okul", "Okul-5G"] },
        Wipe = new WipeConfig { Keep = [@"MLAB\Administrator"] },
    };

    [Fact]
    public void Accepts_a_sane_config() => Assert.Empty(ConfigRules.Validate(Good));

    [Theory]
    [InlineData("Okul\"; netsh")]
    [InlineData("")]
    [InlineData("ğğğğğğğğğğğğğğğğğ")] // 17 characters, 34 bytes
    public void Rejects_bad_network_names(string ssid) =>
        Assert.NotEmpty(ConfigRules.Validate(Good with { Wifi = Good.Wifi! with { Ssid = ssid, Allowed = [] } }));

    [Fact]
    public void Allowed_networks_must_include_the_school_network() =>
        Assert.NotEmpty(ConfigRules.Validate(Good with { Wifi = Good.Wifi! with { Allowed = ["Baska"] } }));

    [Theory]
    [InlineData("short")]
    [InlineData(null)]
    public void Rejects_bad_keys(string? key) =>
        Assert.NotEmpty(ConfigRules.Validate(Good with { Wifi = Good.Wifi! with { Key = key } }));

    [Theory]
    [InlineData("secret", "JBSWY3DPEHPK3PXP")] // 80 bits: RFC 4226 wants 128 or more
    [InlineData("secret", "not base32!")]
    [InlineData("account", "bad/name")]
    [InlineData("account", "")]
    [InlineData("prefix", "La b")]
    public void Rejects_bad_offline_settings(string field, string value)
    {
        var o = Good.Offline!;
        o = field switch
        {
            "secret" => o with { Secret = value },
            "account" => o with { Account = value },
            _ => o with { Prefix = value },
        };
        Assert.NotEmpty(ConfigRules.Validate(Good with { Offline = o }));
    }
}

public class PasswordsTests
{
    [Fact]
    public void Random_passwords_have_every_character_class()
    {
        for (var i = 0; i < 200; i++)
        {
            var p = Passwords.Random();
            Assert.Equal(24, p.Length);
            Assert.Contains(p, char.IsUpper);
            Assert.Contains(p, char.IsLower);
            Assert.Contains(p, char.IsDigit);
            Assert.Contains(p, c => !char.IsLetterOrDigit(c));
        }
    }
}

public class VeyonKeyRulesTests
{
    const string Public = "-----BEGIN PUBLIC KEY-----\nsynthetic\n-----END PUBLIC KEY-----\n";
    const string Private = "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n";

    static IReadOnlyList<string> Check(VeyonConfig v) => ConfigRules.Validate(new AgentConfig { Veyon = v });

    static VeyonConfig Teacher(string? group = "MLab Teachers") => new()
    {
        Version = "v1", Config = "{}", PublicKeys = new Dictionary<string, string> { ["server"] = Public },
        PrivateKeys = new Dictionary<string, string> { ["room-lab-1"] = Private }, KeyGroup = group,
    };

    [Fact]
    public void A_teacher_pcs_room_key_is_accepted()
    {
        Assert.Empty(Check(Teacher()));
        Assert.Empty(Check(Teacher(@"MLAB\Fen Öğretmenleri")));
    }

    [Fact]
    public void Bad_keys_and_groups_are_refused()
    {
        const string group = "veyon.keyGroup must name the group that may read the private keys";
        Assert.Contains(group, Check(Teacher(null)));
        Assert.Contains(group, Check(Teacher("Teachers\" evil")));
        Assert.Contains(group, Check(Teacher(@"MLAB\")));  // would escape its closing quote
        Assert.Contains("veyon key names must be 1-64 letters, digits, - or _",
            Check(Teacher() with { PrivateKeys = new Dictionary<string, string> { ["room lab"] = Private } }));
        Assert.Contains("veyon.privateKeys must be PEM private keys",
            Check(Teacher() with { PrivateKeys = new Dictionary<string, string> { ["room-lab-1"] = Public } }));
        Assert.Contains("veyon.publicKeys must be PEM public keys",
            Check(Teacher() with { PublicKeys = new Dictionary<string, string> { ["server"] = Private } }));
    }
}

public class RoomRulesTests
{
    static readonly VeyonNetworkObject Room = new() { Type = 2, Uid = "{11111111-2222-3333-4444-555555555555}", Name = "lab-1" };
    static readonly VeyonNetworkObject Pc = new()
    {
        Type = 3, Uid = "{11111111-2222-3333-4444-666666666666}", Name = "LAB1-PC01", HostAddress = "lab1-pc01.ad.example.org", ParentUid = Room.Uid,
    };

    static IReadOnlyList<string> Check(params VeyonNetworkObject[] objects) =>
        ConfigRules.Validate(new AgentConfig { VeyonRooms = new VeyonRoomsConfig { Version = "r1", Objects = objects } });

    [Fact]
    public void Accepts_rooms_and_pcs() =>
        Assert.Empty(Check(Room, Pc, Pc with { Uid = "{11111111-2222-3333-4444-777777777777}", HostAddress = "10.0.0.7" }));

    [Fact]
    public void Rejects_bad_entries()
    {
        Assert.Contains("veyonRooms has an invalid Uid", Check(Room with { Uid = "lab-1" }));
        Assert.Contains($"veyonRooms.{Pc.Uid} needs a host name or IP address", Check(Room, Pc with { HostAddress = "pc; rm -rf" }));
        Assert.Contains($"veyonRooms.{Pc.Uid} must be in one of the list's rooms", Check(Pc));
        Assert.Contains($"veyonRooms.{Pc.Uid} must be a room (2) or a PC (3)", Check(Room, Pc with { Type = 5 }));
        Assert.Contains($"veyonRooms.{Room.Uid} has an invalid name", Check(Room with { Name = "a\nb" }));
        Assert.Contains("veyonRooms lists a Uid twice", Check(Room, Room));
    }
}

public class AppRulesTests
{
    static readonly AppConfig Good = new()
    {
        Id = "Example.Zipper", Name = "Zipper", Version = "2.1", Sha256 = new string('a', 64), Type = "msi",
        Args = "ALLUSERS=1", Detect = "{11111111-2222-3333-4444-555555555555}",
    };

    static IReadOnlyList<string> Check(params AppConfig[] apps) => ConfigRules.Validate(new AgentConfig { Apps = apps });

    [Fact]
    public void Accepts_a_good_app() => Assert.Empty(Check(Good, Good with { Id = "Notepad++.Notepad++", Type = "exe", Args = "/S", Detect = null }));

    [Fact]
    public void Rejects_bad_apps()
    {
        Assert.Contains("apps has an invalid id", Check(Good with { Id = "../x" }));
        Assert.Contains("apps.Example.Zipper.sha256 must be 64 lowercase hex digits", Check(Good with { Sha256 = new string('A', 64) }));
        Assert.Contains("apps.Example.Zipper.type must be msi or exe", Check(Good with { Type = "msix" }));
        Assert.Contains("apps.Example.Zipper.args must be at most 1000 characters on one line", Check(Good with { Args = "/S\r\nevil" }));
        Assert.Contains("apps.Example.Zipper.detect is not a registry key name", Check(Good with { Detect = @"..\Run" }));
        Assert.Contains("apps lists an id twice", Check(Good, Good with { Id = "example.zipper" }));
    }
}
