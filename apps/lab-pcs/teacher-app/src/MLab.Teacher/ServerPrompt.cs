using MLab.Teacher.Core;

namespace MLab.Teacher;

/// <summary>
/// Asks for the server's address when nothing names it: on a PC without the agent, such as a
/// teacher's own laptop. Filled in when the program was downloaded from the dashboard, or with the
/// saved address when it stopped answering. Closes only on an address that answers as an MLab server.
/// </summary>
sealed class ServerPrompt : Form
{
    readonly HttpClient _http;
    readonly TextBox _address = new() { Dock = DockStyle.Fill, PlaceholderText = "panel.okul.example" };
    readonly Label _error = new() { AutoSize = true, ForeColor = Color.Firebrick, Visible = false, MaximumSize = new Size(340, 0) };
    readonly Button _connect = new() { Text = "Bağlan", AutoSize = true };
    readonly Button _cancel = new() { Text = "Vazgeç", AutoSize = true, DialogResult = DialogResult.Cancel };

    public Uri? Server { get; private set; }

    public ServerPrompt(HttpClient http, string? address, string? problem)
    {
        _http = http;
        Text = "MLab";
        Icon = Program.Icon;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Padding = new Padding(12);

        var layout = new TableLayoutPanel { AutoSize = true, ColumnCount = 1, Width = 340 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 340));
        layout.Controls.Add(new Label { Text = "Sunucu adresi", AutoSize = true, Margin = new Padding(3, 3, 3, 6) });
        layout.Controls.Add(_address);
        layout.Controls.Add(_error);
        var buttons = new FlowLayoutPanel { FlowDirection = FlowDirection.RightToLeft, AutoSize = true, Dock = DockStyle.Fill,
                                            Margin = new Padding(0, 12, 0, 0) };
        buttons.Controls.Add(_cancel);
        buttons.Controls.Add(_connect);
        layout.Controls.Add(buttons);
        Controls.Add(layout);

        AcceptButton = _connect;
        CancelButton = _cancel;
        _address.Text = address ?? "";
        ShowError(problem);
        _connect.Click += async (_, _) => await ConnectAsync();
        Shown += (_, _) => (_address.Text.Length > 0 ? (Control)_connect : _address).Focus();
    }

    async Task ConnectAsync()
    {
        _connect.Enabled = _address.Enabled = false;
        ShowError(null);
        UseWaitCursor = true;
        try
        {
            var (server, result) = await ServerAddress.FindAsync(_http, _address.Text);
            if (server is not null)
            {
                Server = server;
                DialogResult = DialogResult.OK;
                return;
            }
            ShowError(ServerAddress.Message(result));
        }
        finally
        {
            UseWaitCursor = false;
            _connect.Enabled = _address.Enabled = true;
        }
        _address.Focus();
        _address.SelectAll();
    }

    void ShowError(string? text)
    {
        _error.Text = text ?? "";
        _error.Visible = !string.IsNullOrEmpty(text);
    }
}
