using System.Diagnostics;
using System.Net.Http.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using MLab.Teacher.Core;

namespace MLab.Teacher;

/// <summary>The program's window: one WebView2 showing the dashboard.</summary>
sealed class MainForm : Form
{
    readonly TeacherSettings _settings;
    readonly Uri _server;
    readonly FileLog _log;
    readonly NavigationPolicy _policy;
    readonly Bridge _bridge;
    readonly WebView2 _web = new() { Dock = DockStyle.Fill };
    CoreWebView2Environment? _environment;
    bool _originsLoaded;

    public MainForm(TeacherSettings settings, FileLog log)
    {
        _settings = settings;
        _server = settings.Server ?? throw new ArgumentException("no server", nameof(settings));
        _log = log;
        _policy = new NavigationPolicy(_server);
        _bridge = new Bridge(_server, new VeyonCli(settings.VeyonCli), Program.Version, log.Write);
        Text = "MLab";
        Icon = Program.Icon;
        Size = new Size(1280, 860);
        MinimumSize = new Size(900, 600);
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(_web);
    }

    protected override async void OnLoad(EventArgs e)
    {
        base.OnLoad(e);
        try
        {
            // Windows sign-in (Kerberos) to the PC server only, as the browser policy does for Edge.
            var options = new CoreWebView2EnvironmentOptions($"--auth-server-allowlist={_server.Host}")
            {
                Language = "tr-TR",
            };
            _environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Program.DataDir, "WebView2"), options);
            await _web.EnsureCoreWebView2Async(_environment);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            MessageBox.Show("Bu program için Microsoft Edge WebView2 gerekli. Windows 11'de kuruludur; " +
                            "Windows Update ile güncelleyin.", "MLab", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
            return;
        }
        var core = _web.CoreWebView2;
        Configure(core);
        core.WebMessageReceived += OnMessage;
        core.DocumentTitleChanged += (_, _) => UpdateTitle();
        core.SourceChanged += (_, _) => UpdateTitle();
        core.NewWindowRequested += OnNewWindow;
        _log.Write($"mlab-teacher {Program.Version} started, server {_server}");
        await LoadOriginsAsync();
        core.Navigate(_server.AbsoluteUri);
    }

    void Configure(CoreWebView2 core)
    {
        core.Settings.AreDevToolsEnabled = _settings.DevTools;
        core.Settings.IsStatusBarEnabled = false;
        core.Settings.IsGeneralAutofillEnabled = false;
        core.Settings.IsPasswordAutosaveEnabled = false; // the PC may be shared: no saved passwords
        core.NavigationStarting += (_, a) =>
        {
            if (!Uri.TryCreate(a.Uri, UriKind.Absolute, out var uri)) { a.Cancel = true; return; }
            switch (_policy.Decide(uri))
            {
                case Navigation.OpenOutside: a.Cancel = true; OpenOutside(uri); break;
                case Navigation.Block: a.Cancel = true; break;
            }
        };
    }

    /// <summary>The sign-in pages the server names (Authelia), which may open in this window.</summary>
    async Task LoadOriginsAsync()
    {
        if (_originsLoaded) return;
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
            var info = await http.GetFromJsonAsync<AppInfo>(new Uri(_server, "api/manage/app"));
            _policy.AllowFromServer(info?.Origins ?? []);
            _originsLoaded = true;
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException or System.Text.Json.JsonException)
        {
            // The server may be out of reach: the page will say so. Tried again when it says hello.
            _log.Write($"Couldn't read {_server}api/manage/app: {e.Message}");
        }
    }

    async void OnMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        var json = e.WebMessageAsJson;
        if (json.Contains("\"hello\"", StringComparison.Ordinal)) await LoadOriginsAsync();
        if (_bridge.Handle(e.Source, json) is { } answer) _web.CoreWebView2.PostWebMessageAsJson(answer);
    }

    /// <summary>window.open: the dashboard's printable slips get a window of this program;
    /// anything else goes to the default browser.</summary>
    async void OnNewWindow(object? sender, CoreWebView2NewWindowRequestedEventArgs e)
    {
        if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri)) { e.Handled = true; return; }
        switch (_policy.Decide(uri))
        {
            case Navigation.Allow:
                using (e.GetDeferral())
                {
                    var popup = new PopupForm();
                    popup.Show(this);
                    await popup.Web.EnsureCoreWebView2Async(_environment);
                    Configure(popup.Web.CoreWebView2);
                    popup.Web.CoreWebView2.WindowCloseRequested += (_, _) => popup.Close();
                    e.NewWindow = popup.Web.CoreWebView2;
                }
                break;
            case Navigation.OpenOutside:
                e.Handled = true;
                OpenOutside(uri);
                break;
            default:
                e.Handled = true;
                break;
        }
    }

    void UpdateTitle()
    {
        var core = _web.CoreWebView2;
        var title = string.IsNullOrWhiteSpace(core.DocumentTitle) ? "MLab" : core.DocumentTitle;
        // Off the dashboard (on the sign-in page), say where: the window has no address bar.
        var origin = Origins.Of(core.Source);
        Text = origin is null || origin == Origins.Of(_server) ? title : $"{title} · {new Uri(core.Source).Host}";
    }

    void OpenOutside(Uri uri)
    {
        _log.Write($"Opened {Origins.Of(uri)} in the default browser");
        try
        {
            Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true })?.Dispose();
        }
        catch (System.ComponentModel.Win32Exception)
        {
        }
    }

    sealed record AppInfo(string[]? Origins);
}

/// <summary>A window the dashboard opens itself: the printable slips.</summary>
sealed class PopupForm : Form
{
    public WebView2 Web { get; } = new() { Dock = DockStyle.Fill };

    public PopupForm()
    {
        Text = "MLab";
        Size = new Size(900, 900);
        StartPosition = FormStartPosition.CenterParent;
        Controls.Add(Web);
    }
}
