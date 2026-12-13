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
            Domain, new HashSet<string> { KeptAdmin }, Offline);

        Assert.Equal([Student, Teacher, Offline], plan.Delete.Select(p => p.Sid));
        Assert.Equal(0, plan.Busy);
    }

    [Fact]
    public void Loaded_profiles_are_left_and_counted()
    {
        var plan = ProfileWipe.Plan([P(Student, loaded: true), P(Teacher)], Domain, new HashSet<string>(), null);
        Assert.Equal([Teacher], plan.Delete.Select(p => p.Sid));
        Assert.Equal(1, plan.Busy);
    }

    [Theory]
    [InlineData(null)] // not joined, or the SID couldn't be read
    [InlineData("")]
    [InlineData("S-1-5-32")] // not a domain SID
    public void Without_a_domain_only_the_offline_profile_goes(string? domain)
    {
        var plan = ProfileWipe.Plan([P(Student), P(LocalUser), P(Offline)], domain, new HashSet<string>(), Offline);
        Assert.Equal([Offline], plan.Delete.Select(p => p.Sid));
    }
}

public class WifiTests
{
    static readonly Guid If = Guid.NewGuid();
    static readonly DateTimeOffset T0 = DateTimeOffset.FromUnixTimeSeconds(1765000000);
    static readonly WifiConfig School = new() { Ssid = "Okul", Key = "synthetic-pass-123" };

    static WifiInterface I(bool radio = true, bool hw = true, bool connected = true, string? ssid = "Okul") =>
        new(If, "Wi-Fi", radio, hw, connected, ssid);

    [Fact]
    public void Turns_the_radio_back_on_and_reports_once()
    {
        var w = new WifiWatchdog();
        var (a1, e1) = w.Check([I(radio: false, connected: false, ssid: null)], School, T0);
        Assert.Equal([new WifiAction.RadioOn(If)], a1);
        Assert.Equal("radio-off", Assert.Single(e1).Data["condition"]);

        var (a2, e2) = w.Check([I(radio: false, connected: false, ssid: null)], School, T0.AddSeconds(5));
        Assert.Empty(a2);
        Assert.Empty(e2);

        var (a3, _) = w.Check([I(radio: false, connected: false, ssid: null)], School, T0.AddSeconds(15));
        Assert.Equal([new WifiAction.RadioOn(If)], a3);

        var (a4, e4) = w.Check([I()], School, T0.AddSeconds(20));
        Assert.Empty(a4);
        Assert.Equal("ok", Assert.Single(e4).Data["condition"]);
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
