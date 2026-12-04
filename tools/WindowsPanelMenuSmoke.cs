using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

// Runs only on Windows, with a private profile. Real ToolStrip layout, painting,
// mouse selection and Enter activation are deliberately exercised together.
internal static class WindowsPanelMenuSmoke
{
    const BindingFlags Members = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    static Form panel;
    static string output, profilePath;
    static int checks, scalePercent = 100;
    static string skin = "frost";
    static Exception uiError;
    static readonly Color Surface = Color.FromArgb(48, 55, 65);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
    static object Field(string name) { return panel.GetType().GetField(name, Members).GetValue(panel); }
    static void Set(string name, object value) { panel.GetType().GetField(name, Members).SetValue(panel, value); }
    static object Call(string name, params object[] args)
    {
        try { return panel.GetType().GetMethod(name, Members).Invoke(panel, args); }
        catch (TargetInvocationException e) { throw e.InnerException ?? e; }
    }
    static void Check(bool condition, string message)
    {
        checks++;
        if (!condition) throw new InvalidOperationException(message);
    }
    static void Pump(int milliseconds = 70)
    {
        var timer = Stopwatch.StartNew();
        do { Application.DoEvents(); Thread.Sleep(2); } while (timer.ElapsedMilliseconds < milliseconds);
        if (uiError != null) throw new InvalidOperationException("UI error", uiError);
    }
    static ContextMenuStrip Menu { get { return (ContextMenuStrip)panel.GetType().GetProperty("ActiveItemMenu", Members).GetValue(panel); } }
    static Button[] Tiles { get { return (Button[])Field("_tiles"); } }
    static void Show()
    {
        Call("ClosePanel");
        var area = Screen.PrimaryScreen.WorkingArea;
        Call("ShowAt", new Point(area.Left + area.Width / 2, area.Top + area.Height / 2));
        Pump();
    }
    static void Open(int index, MouseButtons button = MouseButtons.Right)
    {
        var tile = Tiles[index];
        var point = tile.PointToScreen(new Point(tile.Width / 2, tile.Height / 2));
        SetCursorPos(point.X, point.Y);
        Call("TileMouseUp", tile, new MouseEventArgs(button, 1, tile.Width / 2, tile.Height / 2, 0));
        Pump();
        Check(Menu != null && Menu.Visible, "Menu did not open for slot " + index);
        SetCursorPos(panel.Left + 2, panel.Top + 2); Pump();
    }
    static ToolStripMenuItem Action(string text) { return Menu.Items.OfType<ToolStripMenuItem>().Single(item => item.Text == text); }
    static void Click(string text)
    {
        var menu = Menu; var item = Action(text);
        var point = menu.PointToScreen(new Point(item.Bounds.Left + item.Width / 2, item.Bounds.Top + item.Height / 2));
        SetCursorPos(point.X, point.Y); Pump();
        mouse_event(2, 0, 0, 0, UIntPtr.Zero); Pump();
        mouse_event(4, 0, 0, 0, UIntPtr.Zero); Pump(180);
    }
    static void Enter(string text)
    {
        Action(text).Select(); Pump();
        keybd_event((byte)Keys.Enter, 0, 0, UIntPtr.Zero); Pump();
        keybd_event((byte)Keys.Enter, 0, 2, UIntPtr.Zero); Pump(180);
    }
    static JArray Slots() { return (JArray)JObject.Parse(File.ReadAllText(profilePath))["pages"][0]["slots"]; }
    static void VerifyAppearance(string name, bool empty, bool clipboard)
    {
        var menu = Menu; var scale = (float)Field("_scale");
        var expected = empty ? "启动软件,打开文件,打开文件夹,打开网址,运行命令" : "编辑,复制,剪切";
        if (clipboard) expected += ",粘贴";
        if (!empty) expected += ",删除";
        var actions = menu.Items.OfType<ToolStripMenuItem>().ToArray();
        Check(string.Join(",", actions.Select(item => item.Text)) == expected, "Wrong action order: " + name);
        Check(Math.Abs(menu.Width - Math.Round(198 * scale)) <= 2, "Menu is wider than the compact design: " + name);
        Check(Screen.FromControl(menu).WorkingArea.Contains(menu.Bounds), "Menu leaves the working area: " + name);
        var padding = Math.Max(1, (int)Math.Round(6 * scale));
        Check(menu.Padding == new Padding(padding), "Native layout replaced the graphite menu padding: " + name);
        Check(Math.Abs(actions[0].Bounds.Top - padding) <= 1 &&
            Math.Abs(menu.Height - actions[actions.Length - 1].Bounds.Bottom - padding) <= 1,
            "First or last row encroaches on the rounded menu edge: " + name);
        foreach (var item in actions) {
            Check(menu.ClientRectangle.Contains(item.Bounds), "Clipped menu row: " + name + "/" + item.Text);
            Check(Math.Abs(item.Height - Math.Round(32 * scale)) <= 2, "Incorrect row height: " + name);
            var textSize = TextRenderer.MeasureText(item.Text, menu.Font, Size.Empty,
                TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
            Check(textSize.Width <= item.Width - (int)Math.Round(46 * scale) && textSize.Height <= item.Height,
                "Menu label does not fit: " + name + "/" + item.Text);
        }
        using (var bitmap = new Bitmap(menu.Width, menu.Height)) {
            using (var graphics = Graphics.FromImage(bitmap)) graphics.CopyFromScreen(menu.Location, Point.Empty, bitmap.Size);
            var first = actions[0];
            // Sample the opaque menu padding independently of the menu's native
            // selected row, then verify that row using its actual selection.
            var background = bitmap.GetPixel(menu.Width / 2, Math.Max(1, menu.Padding.Top / 2));
            Check(background.ToArgb() == Surface.ToArgb(), "Graphite background was not painted: " + name);
            var rowColor = bitmap.GetPixel(first.Bounds.Right - Math.Max(3, (int)(8 * scale)), first.Bounds.Top + first.Height / 2);
            var expectedRowColor = first.Selected ? Color.FromArgb(68, 79, 94) : Surface;
            Check(rowColor.ToArgb() == expectedRowColor.ToArgb(), "Menu selection background is incorrect: " + name);
            var ink = 0;
            var left = first.Bounds.Left + (int)(8 * scale); var right = first.Bounds.Left + (int)(28 * scale);
            for (var y = first.Bounds.Top + 1; y < first.Bounds.Bottom - 1; y++)
                for (var x = left; x < right; x++)
                    if (bitmap.GetPixel(x, y).GetBrightness() > .6F) ink++;
            Check(ink > Math.Max(1, (int)(8 * scale * scale)), "Menu icon is missing: " + name);
            bitmap.Save(Path.Combine(output, name + ".png"), ImageFormat.Png);
        }
        menu.Close(); Pump();
    }
    static void AppearanceCases()
    {
        var original = File.ReadAllBytes(profilePath);
        foreach (var percent in new[] { 50, 75, 100, 125, 150, 200 }) {
            scalePercent = percent;
            foreach (var clipboard in new[] { false, true }) {
                Set("_clipboard", null); Show();
                if (clipboard) { Open(0); Click("复制"); Check(Field("_clipboard") != null, "Native Copy failed"); }
                foreach (var empty in new[] { false, true }) {
                    Show(); Open(empty ? 3 : 0, empty ? MouseButtons.Left : MouseButtons.Right);
                    VerifyAppearance("menu-" + percent + "-" + (empty ? "empty" : "filled") + "-" + (clipboard ? "paste" : "plain"), empty, clipboard);
                }
            }
        }
        scalePercent = 100; Set("_clipboard", null);
        foreach (var value in new[] { "frost", "graphite", "navy", "cream", "celadon", "violet" }) {
            skin = value; Show(); Open(0); VerifyAppearance("menu-skin-" + value, false, false);
        }
        Check(original.SequenceEqual(File.ReadAllBytes(profilePath)), "Appearance checks changed the profile");
        skin = "frost";
    }
    static void OperationCases()
    {
        Set("_clipboard", null); Show(); Open(0); Click("复制");
        Show(); Open(3, MouseButtons.Left); Click("粘贴");
        Check((string)Slots()[3]["label"] == "测试文件夹" && (string)Slots()[3]["id"] != (string)Slots()[0]["id"],
            "Native menu Copy/Paste did not duplicate the shortcut");
        Show(); Open(3); Enter("剪切");
        Check(Field("_clipboard") != null, "Enter did not activate Cut");
        Show(); Open(2, MouseButtons.Left); Enter("粘贴");
        Check(Slots()[3].Type == JTokenType.Null && (string)Slots()[2]["label"] == "测试文件夹" && Field("_clipboard") == null,
            "Enter Cut/Paste did not move the shortcut");
        Show(); Open(2); Click("删除");
        Check(Slots()[2].Type == JTokenType.Null && (string)Slots()[0]["label"] == "测试文件夹", "Delete affected the wrong slot");
        Show(); Open(0);
        bool editorSeen = false;
        using (var timer = new System.Windows.Forms.Timer { Interval = 35 }) {
            timer.Tick += delegate {
                var editor = Application.OpenForms.Cast<Form>().FirstOrDefault(f => f.GetType().Name == "PanelItemDialog");
                if (editor == null) return;
                editorSeen = true; timer.Stop(); editor.Close();
            };
            timer.Start(); Action("编辑").PerformClick(); Pump(180);
        }
        Check(editorSeen && (string)Slots()[0]["label"] == "测试文件夹", "Edit/cancel did not preserve the shortcut");
        Show(); Open(0);
        keybd_event((byte)Keys.Escape, 0, 0, UIntPtr.Zero); Pump();
        keybd_event((byte)Keys.Escape, 0, 2, UIntPtr.Zero); Pump();
        Check(Menu == null || !Menu.Visible, "Escape left the menu open");
    }
    [STAThread] static int Main(string[] args)
    {
        if (args.Length != 2) return 2;
        output = Path.GetFullPath(args[1]); Directory.CreateDirectory(output);
        try {
            SetProcessDPIAware(); Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            Control.CheckForIllegalCrossThreadCalls = true;
            Application.ThreadException += (sender, e) => uiError = e.Exception;
            var profile = Path.Combine(output, "profile"); Directory.CreateDirectory(profile);
            profilePath = Path.Combine(profile, "panel-v1.json");
            Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", profile);
            var slots = new JArray(Enumerable.Range(0, 16).Select(_ => JValue.CreateNull()));
            slots[0] = new JObject { ["id"] = "original", ["type"] = "folder", ["label"] = "测试文件夹", ["target"] = profile };
            File.WriteAllText(profilePath, new JObject { ["schemaVersion"] = 2, ["activePageId"] = "menu-page",
                ["pages"] = new JArray(new JObject { ["id"] = "menu-page", ["name"] = "菜单测试", ["slots"] = slots }) }.ToString());
            var app = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            using (panel = (Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.QuickPanelForm"),
                new object[] { new Func<string>(() => skin), new Func<int>(() => scalePercent), new Func<bool>(() => false) })) {
                panel.GetType().GetProperty("NotifyError").SetValue(panel, new Action<string>(text => { throw new InvalidOperationException(text); }));
                AppearanceCases(); OperationCases();
                Call("ClosePanel"); Pump();
            }
            var result = JsonConvert.SerializeObject(new { passed = true, checks, nativeForms = true,
                nativeMenuInput = true, screenshots = Directory.GetFiles(output, "*.png").Length });
            File.WriteAllText(Path.Combine(output, "result.json"), result); Console.WriteLine(result); return 0;
        } catch (Exception error) {
            var result = JsonConvert.SerializeObject(new { passed = false, checks, error = error.ToString() }, Formatting.Indented);
            File.WriteAllText(Path.Combine(output, "result.json"), result); Console.Error.WriteLine(result); return 1;
        } finally {
            mouse_event(4, 0, 0, 0, UIntPtr.Zero);
            keybd_event((byte)Keys.Enter, 0, 2, UIntPtr.Zero);
            keybd_event((byte)Keys.Escape, 0, 2, UIntPtr.Zero);
        }
    }
}
