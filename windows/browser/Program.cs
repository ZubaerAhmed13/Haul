// The window around Haul's browser on Windows. The bar, the tabs and the choices are a page of Haul itself
// (app/browser.html); this program shows the websites below it and tells that page what happens in them.
// Every website goes out through Haul's gate (app/gate.py). There is no other way out.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        // Haul hands over its keys through a pipe. Started any other way, there is nothing to show.
        var input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        var line = input.ReadLine();
        if (string.IsNullOrEmpty(line)) return;
        try { CoreWebView2Environment.GetAvailableBrowserVersionString(); }
        catch (WebView2RuntimeNotFoundException)
        {
            if (MessageBox.Show("Haul's browser needs “Microsoft Edge WebView2”, which is missing on this computer. Open Microsoft's download page?", "Haul", MessageBoxButtons.YesNo) == DialogResult.Yes)
                Process.Start(new ProcessStartInfo("https://go.microsoft.com/fwlink/p/?LinkId=2124703") { UseShellExecute = true });
            return;
        }
        Application.Run(new Window(input, line));
    }
}

sealed class Tab
{
    public string Id = "", Url = "";
    public bool Private, Fetching;
    public WebView2 View = null!;
    public readonly List<CoreWebView2Frame> Frames = new List<CoreWebView2Frame>();  // embedded players
    public Task Ready = Task.CompletedTask;
}

sealed class Window : Form
{
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 50_000_000 };
    // Video calls in a page could tell your real address in spite of a VPN. A browser for downloading does not need them.
    const string NoCalls = "for (const k of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport']) try { Object.defineProperty(window, k, { value: undefined }) } catch {} try { delete window.chrome.webview; if (window.chrome.webview) Object.defineProperty(window.chrome, 'webview', { value: undefined }) } catch {}";
    readonly Dictionary<string, Tab> tabs = new Dictionary<string, Tab>();
    readonly WebView2 shell = new WebView2();
    readonly Dictionary<string, object> start;
    readonly string origin, key, data;
    readonly int gate;
    bool strict;
    CoreWebView2Environment? pages;
    Tab? shown;
    int top = 88, right, left, popups;
    bool ads = true, full;
    FormWindowState before;

    public Window(StreamReader input, string first)
    {
        feeler.Tick += (_, _) => Feel();
        feeler.Start();
        start = Json.Deserialize<Dictionary<string, object>>(first);
        origin = "http://127.0.0.1:" + Convert.ToInt32(start["port"]);
        gate = Convert.ToInt32(start["gate"]);
        key = (string)start["key"];
        data = (string)start["data"];
        strict = Convert.ToBoolean(start["strict"]);
        Text = "Haul";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(LogicalToDeviceUnits(1256), LogicalToDeviceUnits(808));
        MinimumSize = new Size(LogicalToDeviceUnits(780), LogicalToDeviceUnits(500));
        BackColor = Color.FromArgb(0x12, 0x3a, 0x6b);
        shell.Dock = DockStyle.Fill;
        shell.DefaultBackgroundColor = BackColor;
        Controls.Add(shell);
        Padding = new Padding(0, Edge, 0, 0);
        Resize += (_, _) =>
        {
            Padding = new Padding(0, full || WindowState == FormWindowState.Maximized ? 0 : Edge, 0, 0);
            Arrange();
            Tell(new { ev = "window", big = WindowState == FormWindowState.Maximized, full });
        };
        DpiChanged += (_, _) => Arrange();
        Load += async (_, _) =>
        {
            try { await Begin(); }
            catch (Exception e) { Note(e); MessageBox.Show("Haul's browser could not start: " + e.Message, "Haul"); Close(); }
        };
        new Thread(() =>
        {
            try { while (input.ReadLine() is string s) { var m = Json.Deserialize<Dictionary<string, object>>(s); BeginInvoke(new Action(() => FromHaul(m))); } }
            catch (Exception) { }
            try { BeginInvoke(new Action(Close)); } catch (Exception) { }  // Haul has closed
        }) { IsBackground = true }.Start();
    }

    // The tabs are in the title bar, so Windows' own title bar is taken away. The other edges, the shadow and snapping stay.

    [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, uint flags);
    int Edge => LogicalToDeviceUnits(5);

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, 0x27);  // measure the frame again
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x83 && m.WParam != IntPtr.Zero && !full)  // how large is the inside?
        {
            var before = Marshal.PtrToStructure<Rect>(m.LParam).Top;
            base.WndProc(ref m);
            var r = Marshal.PtrToStructure<Rect>(m.LParam);
            r.Top = before + (WindowState == FormWindowState.Maximized || (GetWindowLong(Handle, -16) & 0x01000000) != 0 ? SystemInformation.FrameBorderSize.Height + 4 : 0);
            Marshal.StructureToPtr(r, m.LParam, false);
            m.Result = IntPtr.Zero;
            return;
        }
        base.WndProc(ref m);
        if (m.Msg == 0x84 && m.Result == (IntPtr)1 && !full && WindowState == FormWindowState.Normal)  // the upper edge resizes
        {
            var at = PointToClient(new Point(unchecked((short)(long)m.LParam), unchecked((short)((long)m.LParam >> 16))));
            if (at.Y < Edge) m.Result = (IntPtr)(at.X < 12 ? 13 : at.X > ClientSize.Width - 12 ? 14 : 12);
        }
    }

    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr window, int index);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    readonly System.Windows.Forms.Timer feeler = new System.Windows.Forms.Timer { Interval = 200 };
    DateTime felt = DateTime.MinValue;

    /// Was a mouse button, Enter or the space bar pressed since the last look? The pages run in other processes, so the window does not hear of it.
    void Feel() { foreach (var k in new[] { 1, 4, 13, 32 }) if (GetAsyncKeyState(k) != 0) felt = DateTime.UtcNow; }

    static string Get(Dictionary<string, object> m, string k) => m.TryGetValue(k, out var v) ? Convert.ToString(v) ?? "" : "";
    static bool Is(Dictionary<string, object> m, string k) => m.TryGetValue(k, out var v) && v is bool b && b;

    void FromHaul(Dictionary<string, object> m)
    {
        if (Get(m, "do") == "front")
        {
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            Tell(new { ev = "site", site = Get(m, "site") });
        }
        else if (Get(m, "do") == "clear") _ = Clear();
    }

    async Task<CoreWebView2Environment> Room(string name, string arguments)
    {
        for (var i = 0; ; i++)
        {
            try { return await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, name), new CoreWebView2EnvironmentOptions(arguments)); }
            catch (Exception) when (i < 10) { await Task.Delay(700); }  // the last window is still closing
        }
    }

    async Task Begin()
    {
        Directory.CreateDirectory(data);
        // Two rooms: Haul's own page lives apart from the websites.
        var own = await Room("shell", "");
        var quiet = own.CreateCoreWebView2ControllerOptions();
        quiet.IsInPrivateModeEnabled = true;
        await shell.EnsureCoreWebView2Async(own, quiet);
        Step("shell " + own.BrowserVersionString);
        pages = await Room("pages", $"--proxy-server=http://127.0.0.1:{gate} --proxy-bypass-list=<-loopback> --disable-quic --force-webrtc-ip-handling-policy=disable_non_proxied_udp");
        var core = shell.CoreWebView2;
        core.Settings.AreDevToolsEnabled = core.Settings.AreDefaultContextMenusEnabled = core.Settings.IsStatusBarEnabled = false;
        core.Settings.AreBrowserAcceleratorKeysEnabled = core.Settings.IsZoomControlEnabled = false;
        core.Settings.IsNonClientRegionSupportEnabled = true;  // empty space next to the tabs moves the window
        core.NavigationStarting += (_, e) => e.Cancel = !Mine(e.Uri);
        core.FrameNavigationStarting += (_, e) => e.Cancel = !Mine(e.Uri);
        core.NewWindowRequested += (_, e) => e.Handled = true;
        core.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
        core.WebMessageReceived += async (_, e) =>
        {
            Step("message from " + e.Source + " " + e.WebMessageAsJson);
            if (!Mine(e.Source)) return;
            try { await Do(Json.Deserialize<Dictionary<string, object>>(e.WebMessageAsJson)); }
            catch (Exception x) { Note(x); }
        };
        var site = Get(start, "site");
        core.Navigate($"{origin}/browser#ticket={Uri.EscapeDataString((string)start["ticket"])}" + (site == "" ? "" : "&site=" + Uri.EscapeDataString(site)));
        shell.Focus();
        Step("begun");
        core.NavigationCompleted += (_, e) => Step($"bar {e.IsSuccess} {e.WebErrorStatus} messages {core.Settings.IsWebMessageEnabled}");
    }

    /// <summary>What went wrong, and where in this program. Never which page.</summary>
    void Note(Exception x)
    {
        try { File.AppendAllText(Path.Combine(data, "errors.txt"), $"{DateTime.Now:s} {x.GetType().Name} {x.HResult:x}\r\n{x.StackTrace}\r\n"); } catch (Exception) { }
    }

    void Step(string text)
    {
        if (Environment.GetEnvironmentVariable("HAUL_TRACE") == null) return;
        try { File.AppendAllText(Path.Combine(data, "steps.txt"), $"{DateTime.Now:HH:mm:ss.fff} {text}\r\n"); } catch (Exception) { }
    }

    bool Mine(string uri) => uri == origin || uri.StartsWith(origin + "/", StringComparison.Ordinal);

    void Tell(object m)
    {
        if (!IsDisposed && shell.CoreWebView2 != null) _ = shell.CoreWebView2.ExecuteScriptAsync("window.fromNative && fromNative(" + Json.Serialize(m) + ")");
    }

    // what the bar asks for

    async Task Do(Dictionary<string, object> m)
    {
        var id = Get(m, "tab");
        Step($"do {Get(m, "do")} {id}");
        tabs.TryGetValue(id, out var t);
        if (t != null) await t.Ready;
        switch (Get(m, "do"))
        {
            case "open": t = Make(id, Is(m, "priv")); await t.Ready; break;
            case "go": if (t != null && IsWeb(Get(m, "url"))) { try { t.View.CoreWebView2.Navigate(Get(m, "url")); t.View.Focus(); } catch (ArgumentException) { Tell(new { ev = "fail", tab = id, text = "This is not a valid address." }); } } break;
            case "back": t?.View.CoreWebView2.GoBack(); break;
            case "forward": t?.View.CoreWebView2.GoForward(); break;
            case "reload": t?.View.CoreWebView2.Reload(); break;
            case "stop": t?.View.CoreWebView2.Stop(); break;
            case "close": if (t != null) Drop(t); break;
            case "zoom": if (t != null) t.View.ZoomFactor = Convert.ToDouble(m["by"]); break;
            case "place": top = Convert.ToInt32(m["top"]); right = Convert.ToInt32(m["right"]); left = m.ContainsKey("left") ? Convert.ToInt32(m["left"]) : 0; Show(t); break;
            case "forget": if (t != null) await Forget(t, Get(m, "site")); break;
            case "window":
                switch (Get(m, "what"))
                {
                    case "min": WindowState = FormWindowState.Minimized; break;
                    case "max": WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized; break;
                    case "close": Close(); break;
                    case "color":
                        if (m["rgb"] is System.Collections.IEnumerable rgb) { var c = rgb.Cast<object>().Select(Convert.ToInt32).ToArray(); if (c.Length == 3) BackColor = Color.FromArgb(c[0] & 255, c[1] & 255, c[2] & 255); }
                        break;
                }
                break;
            case "run":
                var answers = new List<object?>();
                if (t != null)
                {
                    var code = Get(m, "code");
                    async Task Ask(Func<Task<string>> f) { try { var r = Json.DeserializeObject(await f()); if (r is string || r is int || r is bool) answers.Add(r); } catch (Exception x) { Step("run " + x.GetType().Name); } }
                    await Ask(() => t.View.CoreWebView2.ExecuteScriptAsync(code));
                    if (Is(m, "frames")) foreach (var f in t.Frames.ToArray()) if (f.IsDestroyed() == 0) await Ask(() => f.ExecuteScriptAsync(code));
                }
                Tell(new { ev = "ran", id = Get(m, "id"), list = answers });
                break;
            case "shot":
                var shot = "";
                if (t != null) try
                {
                    using var s = new MemoryStream();
                    await t.View.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Jpeg, s);
                    shot = "data:image/jpeg;base64," + Convert.ToBase64String(s.ToArray());
                }
                catch (Exception x) { Step("shot " + x.GetType().Name); }
                Tell(new { ev = "shot", id = Get(m, "id"), data = shot });
                break;
            case "strict":
                strict = Is(m, "on");
                foreach (var x in tabs.Values) if (x.View.CoreWebView2 != null) x.View.CoreWebView2.Settings.IsReputationCheckingRequired = !strict;
                break;
            case "find": if (t != null) await Find(t, Get(m, "text"), Is(m, "back"), Is(m, "next")); break;
            case "cookies": Tell(new { ev = "cookies", id = Get(m, "id"), list = t == null ? new List<object>() : await Cookies(t, Get(m, "url"), Get(m, "site")) }); break;
            case "ads": ads = Is(m, "on"); break;
            case "clear": await Clear(); break;
            case "copy": try { Clipboard.SetText(Get(m, "text")); } catch (Exception) { } break;
            case "title": Text = Get(m, "text"); break;
        }
    }

    static bool IsWeb(string url) => url.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || url.StartsWith("https://", StringComparison.OrdinalIgnoreCase);

    void Show(Tab? t)
    {
        shown = t;
        Arrange();
        foreach (var x in tabs.Values) x.View.Visible = x == t;
        t?.View.BringToFront();
    }

    void Arrange()
    {
        if (shown == null) return;
        int y = full ? 0 : Padding.Top + LogicalToDeviceUnits(top), x = full ? 0 : LogicalToDeviceUnits(left), side = full ? 0 : LogicalToDeviceUnits(right);
        shown.View.Bounds = new Rectangle(x, y, Math.Max(50, ClientSize.Width - x - side), Math.Max(50, ClientSize.Height - y));
    }

    Tab Make(string id, bool secret)
    {
        var t = new Tab { Id = id, Private = secret, View = new WebView2 { Visible = false, DefaultBackgroundColor = Color.White } };
        tabs[id] = t;
        Controls.Add(t.View);
        t.View.BringToFront();
        t.Ready = Prepare(t);
        return t;
    }

    async Task Prepare(Tab t)
    {
        var o = pages!.CreateCoreWebView2ControllerOptions();
        o.ProfileName = t.Private ? "private" : "pages";
        o.IsInPrivateModeEnabled = t.Private;
        _ = t.View.Handle;  // a tab that is not visible yet has no window of its own, and would wait for one for ever
        Step("making " + t.Id);
        await t.View.EnsureCoreWebView2Async(pages, o);
        Step("made " + t.Id);
        var core = t.View.CoreWebView2;
        var s = core.Settings;
        s.IsWebMessageEnabled = s.AreHostObjectsAllowed = s.AreDevToolsEnabled = s.AreBrowserAcceleratorKeysEnabled = false;
        s.IsPasswordAutosaveEnabled = s.IsGeneralAutofillEnabled = false;
        core.Profile.PreferredTrackingPreventionLevel = CoreWebView2TrackingPreventionLevel.Strict;
        core.FrameCreated += (_, e) => { var f = e.Frame; if (t.Frames.Count < 60) t.Frames.Add(f); f.Destroyed += (_, _) => t.Frames.Remove(f); };
        s.IsReputationCheckingRequired = !strict;  // Microsoft's check tells Microsoft which pages you open
        await core.AddScriptToExecuteOnDocumentCreatedAsync(NoCalls);
        Step("script " + t.Id);
        var hosts = start.TryGetValue("ads", out var list) && list is System.Collections.IEnumerable all ? all.Cast<object>().Select(x => Convert.ToString(x) ?? "").ToList() : new List<string>();
        foreach (var host in hosts.Where(h => h != ""))
            foreach (var pattern in new[] { $"*://{host}/*", $"*://*.{host}/*" })
                core.AddWebResourceRequestedFilter(pattern, CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
        Step("filters " + t.Id);
        // Players ask for a video file without its answer being announced, so the request itself has to do.
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.Media, CoreWebView2WebResourceRequestSourceKinds.All);
        var wall = new HashSet<string>(hosts, StringComparer.OrdinalIgnoreCase);
        core.WebResourceRequested += (_, e) =>
        {
            if (!Uri.TryCreate(e.Request.Uri, UriKind.Absolute, out var u)) return;
            var host = u.Host;
            while (ads && e.ResourceContext != CoreWebView2WebResourceContext.Document && host.Contains("."))
            {
                if (wall.Contains(host)) { e.Response = pages.CreateWebResourceResponse(null, 403, "Blocked", ""); return; }
                host = host.Substring(host.IndexOf('.') + 1);
            }
            if (e.ResourceContext == CoreWebView2WebResourceContext.Media && IsWeb(e.Request.Uri))
                Tell(new { ev = "found", tab = t.Id, url = e.Request.Uri, type = "", size = 0, @ref = e.Request.Headers.Contains("Referer") ? e.Request.Headers.GetHeader("Referer") : "" });
        };
        core.BasicAuthenticationRequested += (_, e) =>
        {
            // Only the gate itself gets its password, never a website.
            if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var u) || u.Host != "127.0.0.1" || u.Port != gate) return;
            e.Response.UserName = "haul";
            e.Response.Password = key;
        };
        core.PermissionRequested += (_, e) => { e.State = CoreWebView2PermissionState.Deny; e.SavesInProfile = false; };
        core.NavigationStarting += (_, e) =>
        {
            if (!IsWeb(e.Uri) && !e.Uri.StartsWith("about:") && !e.Uri.StartsWith("blob:") && !e.Uri.StartsWith("data:")) { e.Cancel = true; return; }
            t.Fetching = false;
            if (IsWeb(e.Uri)) Tell(new { ev = "start", tab = t.Id });
        };
        core.LaunchingExternalUriScheme += (_, e) =>
        {
            e.Cancel = true;
            if (e.Uri.StartsWith("magnet:")) Tell(new { ev = "link", tab = t.Id, what = "download", url = e.Uri });
            else if (e.IsUserInitiated) Tell(new { ev = "say", tab = t.Id, text = "This link wants to open another program. Haul stays here." });
        };
        core.SourceChanged += (_, _) => { t.Url = core.Source; Page(t, null); };
        core.HistoryChanged += (_, _) => Page(t, null);
        core.DocumentTitleChanged += (_, _) => Page(t, null);
        core.NavigationCompleted += (_, e) =>
        {
            if (e.HttpStatusCode == 599) Tell(new { ev = "fail", tab = t.Id, text = "The site did not answer. Check the address for typing mistakes, and your connection." });
            else if (!e.IsSuccess && e.HttpStatusCode == 0 && !t.Fetching && e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled && e.WebErrorStatus != CoreWebView2WebErrorStatus.ConnectionAborted)
                Tell(new { ev = "fail", tab = t.Id, text = Why(e.WebErrorStatus) });
            else Page(t, false);
        };
        core.WebResourceResponseReceived += (_, e) => Seen(t, e);
        core.DownloadStarting += (_, e) =>
        {
            e.Handled = true;
            var d = e.DownloadOperation;
            if (!IsWeb(d.Uri)) { Tell(new { ev = "say", tab = t.Id, text = "Saved in your Downloads folder." }); return; }  // the page made this file itself
            e.Cancel = true;
            t.Fetching = true;
            Tell(new { ev = "file", tab = t.Id, url = d.Uri, name = Path.GetFileName(e.ResultFilePath), size = d.TotalBytesToReceive ?? 0, type = d.MimeType, alone = !IsWeb(core.Source) });
        };
        core.NewWindowRequested += async (_, e) =>
        {
            e.Handled = true;
            // Haul's own code in a page (translating, looking for the video) counts as a click there. Only a real one may open a window.
            Feel();
            if (!e.IsUserInitiated || (DateTime.UtcNow - felt).TotalSeconds > 4) return;
            var later = e.GetDeferral();
            try
            {
                var fresh = Make("n" + ++popups, t.Private);
                await fresh.Ready;
                e.NewWindow = fresh.View.CoreWebView2;
                Tell(new { ev = "opened", tab = fresh.Id, from = t.Id, url = e.Uri });
            }
            finally { later.Complete(); }
        };
        core.WindowCloseRequested += (_, _) => { Tell(new { ev = "closed", tab = t.Id }); Drop(t); };
        core.ContainsFullScreenElementChanged += (_, _) => Full(core.ContainsFullScreenElement);
        core.ProcessFailed += (_, e) => { if (e.ProcessFailedKind != CoreWebView2ProcessFailedKind.UtilityProcessExited && e.ProcessFailedKind != CoreWebView2ProcessFailedKind.GpuProcessExited) Tell(new { ev = "fail", tab = t.Id, text = "This page stopped working." }); };
        core.ContextMenuRequested += (_, e) => Menu(t, e);
        t.View.KeyDown += (_, e) => Keys_(e);
        Step("ready " + t.Id);
    }

    void Page(Tab t, bool? loading)
    {
        var c = t.View.CoreWebView2;
        if (c == null) return;
        var m = new Dictionary<string, object> { ["ev"] = "page", ["tab"] = t.Id, ["url"] = c.Source, ["title"] = IsWeb(c.Source) ? c.DocumentTitle : "", ["back"] = c.CanGoBack, ["forward"] = c.CanGoForward };
        if (loading != null) m["loading"] = loading;
        Tell(m);
    }

    void Seen(Tab t, CoreWebView2WebResourceResponseReceivedEventArgs e)
    {
        try
        {
            if (e.Response.StatusCode >= 300 || !IsWeb(e.Request.Uri)) return;
            string Of(CoreWebView2HttpResponseHeaders h, string n) => h.Contains(n) ? h.GetHeader(n) : "";
            var h = e.Response.Headers;
            var type = Of(h, "Content-Type").ToLowerInvariant();
            var path = new Uri(e.Request.Uri).AbsolutePath.ToLowerInvariant();
            var named = new[] { ".m3u8", ".mpd", ".mp4", ".webm", ".m4v", ".mov", ".mkv", ".mp3", ".m4a", ".flac", ".ogg" }.Any(path.EndsWith);
            if (!named && !type.StartsWith("video/") && !type.StartsWith("audio/") && !type.Contains("mpegurl") && !type.Contains("dash+xml")) return;
            var range = Of(h, "Content-Range");
            long.TryParse(range.IndexOf('/') >= 0 ? range.Substring(range.LastIndexOf('/') + 1) : Of(h, "Content-Length"), out var size);
            Tell(new { ev = "found", tab = t.Id, url = e.Request.Uri, type, size, @ref = e.Request.Headers.Contains("Referer") ? e.Request.Headers.GetHeader("Referer") : "" });
        }
        catch (Exception) { }  // a page may be gone before its answer is read
    }

    void Menu(Tab t, CoreWebView2ContextMenuRequestedEventArgs e)
    {
        var drop = new HashSet<string> { "saveImageAs", "saveLinkAs", "saveMediaAs", "saveAs", "openLinkInNewWindow", "share", "webCapture", "inspectElement", "print", "webSelect", "createQrCode" };
        for (var i = e.MenuItems.Count - 1; i >= 0; i--) if (drop.Contains(e.MenuItems[i].Name)) e.MenuItems.RemoveAt(i);
        var at = 0;
        void Add(string text, string what, string url)
        {
            var item = pages!.CreateContextMenuItem(text, null, CoreWebView2ContextMenuItemKind.Command);
            item.CustomItemSelected += (_, _) => Tell(new { ev = "link", tab = t.Id, what, url });
            e.MenuItems.Insert(at++, item);
        }
        var x = e.ContextMenuTarget;
        if (x.HasLinkUri && IsWeb(x.LinkUri)) { Add("Download link with Haul", "download", x.LinkUri); Add("Open in new tab", "open", x.LinkUri); }
        if (x.HasSourceUri && IsWeb(x.SourceUri) && x.Kind == CoreWebView2ContextMenuTargetKind.Image) Add("Download picture with Haul", "picture", x.SourceUri);
        if (at > 0) e.MenuItems.Insert(at, pages!.CreateContextMenuItem("", null, CoreWebView2ContextMenuItemKind.Separator));
    }

    void Keys_(KeyEventArgs e)
    {
        string k = "";
        if (e.KeyCode == Keys.F5) k = "r";
        else if (e.Control && !e.Alt)
            k = e.KeyCode switch
            {
                >= Keys.D0 and <= Keys.D9 => ((char)('0' + (e.KeyCode - Keys.D0))).ToString(),
                Keys.Oemplus or Keys.Add => "+", Keys.OemMinus or Keys.Subtract => "-", Keys.Tab => "Tab",
                Keys.T or Keys.N or Keys.W or Keys.L or Keys.F or Keys.R or Keys.D or Keys.H or Keys.J => e.KeyCode.ToString().ToLowerInvariant(),
                _ => ""
            };
        else if (e.Alt && e.KeyCode == Keys.Left) k = "[";
        else if (e.Alt && e.KeyCode == Keys.Right) k = "]";
        if (k == "") return;
        e.Handled = e.SuppressKeyPress = true;
        if (k is "l" or "f" or "t" or "n") shell.Focus();
        Tell(new { ev = "key", k, shift = e.Shift });
    }

    async Task Find(Tab t, string text, bool back, bool next)
    {
        var word = Json.Serialize(text);
        await t.View.CoreWebView2.ExecuteScriptAsync(text == "" ? "getSelection().removeAllRanges()" :
            (next ? "" : "getSelection().rangeCount && getSelection().collapseToStart();") + $"window.find({word}, false, {(back ? "true" : "false")}, true)");
    }

    /// <summary>The sign-in for one site, so that a video for members can be loaded.</summary>
    async Task<List<object>> Cookies(Tab t, string url, string site)
    {
        var all = new Dictionary<string, object>();
        foreach (var u in new[] { url, $"https://{site}/", $"https://www.{site}/" })
        {
            try
            {
                foreach (var c in await t.View.CoreWebView2.CookieManager.GetCookiesAsync(u))
                    all[c.Domain + c.Path + c.Name] = new { name = c.Name, value = c.Value, domain = c.Domain, path = c.Path, secure = c.IsSecure, httpOnly = c.IsHttpOnly, until = c.IsSession ? 0 : (long)(c.Expires.ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds };
            }
            catch (ArgumentException) { }
        }
        return all.Values.ToList();
    }

    async Task Forget(Tab t, string site)
    {
        if (site == "") return;
        var jar = t.View.CoreWebView2.CookieManager;
        foreach (var c in await jar.GetCookiesAsync("")) if (("." + c.Domain.TrimStart('.')).EndsWith("." + site, StringComparison.OrdinalIgnoreCase)) jar.DeleteCookie(c);
        t.View.CoreWebView2.Reload();
    }

    async Task Clear()
    {
        if (pages == null) return;
        var t = tabs.Values.FirstOrDefault(x => !x.Private) ?? Make("clear", false);
        await t.Ready;
        await t.View.CoreWebView2.Profile.ClearBrowsingDataAsync();
        if (t.Id == "clear") Drop(t);
    }

    void Drop(Tab t)
    {
        if (!tabs.Remove(t.Id)) return;
        if (shown == t) { shown = null; Full(false); }
        Controls.Remove(t.View);
        t.View.Dispose();
    }

    void Full(bool on)
    {
        if (on == full) return;
        full = on;
        if (on) { before = WindowState; WindowState = FormWindowState.Normal; FormBorderStyle = FormBorderStyle.None; WindowState = FormWindowState.Maximized; }
        else { FormBorderStyle = FormBorderStyle.Sizable; WindowState = before; }
        Arrange();
    }

    static string Why(CoreWebView2WebErrorStatus s) => s switch
    {
        CoreWebView2WebErrorStatus.HostNameNotResolved => "There is no site with this address. Check it for typing mistakes.",
        CoreWebView2WebErrorStatus.Timeout => "The site took too long to answer.",
        CoreWebView2WebErrorStatus.Disconnected => "You are offline.",
        CoreWebView2WebErrorStatus.CertificateCommonNameIsIncorrect or CoreWebView2WebErrorStatus.CertificateExpired or CoreWebView2WebErrorStatus.CertificateIsInvalid or CoreWebView2WebErrorStatus.CertificateRevoked
            => "The certificate of this site is not valid. Somebody could be listening, so Haul does not open it.",
        _ => "The site did not answer. Check the address and your connection."
    };
}
