using System;
using System.Diagnostics;
using System.Drawing;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class GameWindow : Form
{
    private readonly Uri address;
    private readonly string profile;
    private readonly Process owner;
    private readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill };
    private readonly Panel overlay = new Panel { Dock = DockStyle.Fill, BackColor = Color.FromArgb(24, 30, 45) };
    private readonly Label message = new Label { Dock = DockStyle.Fill, ForeColor = Color.White, TextAlign = ContentAlignment.MiddleCenter };
    private readonly Button retry = new Button { Text = "重试", AutoSize = true, Enabled = false };
    private int navigation;
    private bool initialized;
    private const string Loading = "正在加载对弈页面…";
    private const string ReadyCheck = "Boolean(window.__bandoriChess?.App?.state && " +
        "document.querySelector('#chessboard')?.children.length === 64 && " +
        "document.querySelector('#pieceLayer')?.children.length > 0 && " +
        "document.querySelector('#chessboard').getBoundingClientRect().width > 0)";

    private GameWindow(Uri address, string profile, Process owner)
    {
        this.address = address;
        this.profile = profile;
        this.owner = owner;
        Text = "Bandori Chess · 独立对弈窗口";
        ClientSize = new Size(1360, 860);
        MinimumSize = new Size(780, 570);
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Microsoft YaHei UI", 10);
        var bar = new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = 44, Padding = new Padding(10, 5, 0, 0) };
        bar.Controls.Add(retry);
        var copy = new Button { Text = "复制对弈地址", AutoSize = true };
        copy.Click += delegate { Clipboard.SetText(address.AbsoluteUri); };
        bar.Controls.Add(copy);
        overlay.Controls.Add(message);
        overlay.Controls.Add(bar);
        Controls.Add(web);
        Controls.Add(overlay);
        overlay.BringToFront();
        retry.Click += delegate {
            if (!initialized) { Close(); return; }
            web.CoreWebView2.Navigate(address.AbsoluteUri);
        };
        SetStatus("正在启动独立对弈窗口…", false);
        Shown += async delegate { await Initialize(); };
        var timer = new Timer { Interval = 1000 };
        timer.Tick += delegate { if (this.owner.HasExited) Close(); };
        FormClosed += delegate { timer.Dispose(); this.owner.Dispose(); };
        timer.Start();
    }

    private void SetStatus(string status, bool canRetry)
    {
        if (IsDisposed || Disposing) return;
        message.Text = status + "\n\n" + address.AbsoluteUri;
        retry.Enabled = canRetry;
        overlay.Visible = true;
        overlay.BringToFront();
    }

    private async Task Initialize()
    {
        try
        {
            var options = new CoreWebView2EnvironmentOptions { ExclusiveUserDataFolderAccess = true };
            var env = await CoreWebView2Environment.CreateAsync(null, profile, options);
            if (IsDisposed || Disposing) return;
            await web.EnsureCoreWebView2Async(env);
            if (IsDisposed || Disposing) return;
            var core = web.CoreWebView2;
            initialized = true;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.NewWindowRequested += (_, e) => { e.Handled = true; };
            core.NavigationStarting += (_, e) => {
                if (!String.Equals(e.Uri, address.AbsoluteUri, StringComparison.Ordinal)) { e.Cancel = true; return; }
                int ticket = ++navigation;
                SetStatus(Loading, false);
                WatchTimeout(ticket);
            };
            core.NavigationCompleted += async (_, e) => {
                int ticket = navigation;
                if (!e.IsSuccess)
                {
                    if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                    {
                        ++navigation;
                        SetStatus("无法加载对弈页面：" + e.WebErrorStatus, true);
                    }
                    return;
                }
                await WaitForBoard(ticket);
            };
            core.ProcessFailed += (_, e) => {
                ++navigation;
                initialized = false;
                retry.Text = "关闭窗口";
                SetStatus("对弈页面渲染进程异常退出：" + e.ProcessFailedKind + "。关闭后可重新进入对弈。", true);
            };
            core.Navigate(address.AbsoluteUri);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            SetStatus("未找到 Microsoft WebView2 Runtime。请安装后重新进入对弈。", false);
        }
        catch (Exception e)
        {
            SetStatus("无法启动对弈窗口：" + e.Message, false);
        }
    }

    private async void WatchTimeout(int ticket)
    {
        await Task.Delay(TimeSpan.FromSeconds(25));
        if (IsDisposed || Disposing || ticket != navigation) return;
        ++navigation;
        SetStatus("页面未能在 25 秒内完成对弈初始化。", true);
    }

    private async Task WaitForBoard(int ticket)
    {
        try
        {
            while (!IsDisposed && !Disposing && ticket == navigation)
            {
                if (await web.CoreWebView2.ExecuteScriptAsync(ReadyCheck) == "true")
                {
                    if (!IsDisposed && !Disposing && ticket == navigation)
                    {
                        ++navigation;
                        overlay.Hide();
                    }
                    return;
                }
                await Task.Delay(200);
            }
        }
        catch (Exception e)
        {
            if (!IsDisposed && !Disposing && ticket == navigation)
            {
                ++navigation;
                SetStatus("无法确认棋盘加载：" + e.Message, true);
            }
        }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        Uri address;
        int parent;
        if (args.Length != 3 || !Uri.TryCreate(args[0], UriKind.Absolute, out address) ||
            address.Scheme != Uri.UriSchemeHttp || !address.IsLoopback || address.AbsolutePath != "/" ||
            address.Query.Length != 0 || address.Fragment.Length != 0 || address.UserInfo.Length != 0 ||
            !Int32.TryParse(args[2], out parent)) return;
        try
        {
            Process owner = Process.GetProcessById(parent);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new GameWindow(address, args[1], owner));
        }
        catch (Exception e)
        {
            MessageBox.Show("无法启动独立对弈窗口：" + e.Message, "Bandori Chess", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
