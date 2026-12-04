using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using WGestures.Core.Impl.Windows;

// Native Windows-only integration: real production panel and input hooks,
// actual Snipaste process, physical-style keys and region-selection mouse input.
internal static class WindowsPanelScreenshotSmoke
{
    const BindingFlags Members = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
    static Form panel;
    static Win32MousePathTracker2 tracker;
    static string output, snipaste;
    static int snipastePid, checks;
    static string accidentalLaunch;
    static readonly JArray groups = new JArray();
    static Exception uiError;
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr info);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr info);
    static object Field(object target, string name) { return target.GetType().GetField(name, Members).GetValue(target); }
    static object Call(object target, string name, params object[] args)
    {
        try { return target.GetType().GetMethod(name, Members).Invoke(target, args); }
        catch (TargetInvocationException error) { throw error.InnerException ?? error; }
    }
    static void Check(bool value, string reason) { checks++; if (!value) throw new Exception(reason); }
    static void Pump(int ms = 150)
    {
        var time = Stopwatch.StartNew();
        do { Application.DoEvents(); Thread.Sleep(2); } while (time.ElapsedMilliseconds < ms);
        if (uiError != null) throw new Exception("UI exception", uiError);
    }
    static void Until(Func<bool> condition, string reason, int timeout = 8000)
    {
        var time = Stopwatch.StartNew();
        while (!condition() && time.ElapsedMilliseconds < timeout) Pump(50);
        Check(condition(), reason);
    }
    static string WindowText(IntPtr window, bool className = false)
    {
        var text = new StringBuilder(512);
        if (className) GetClassName(window, text, text.Capacity); else GetWindowText(window, text, text.Capacity);
        return text.ToString();
    }
    static bool SnipFocused()
    {
        uint pid; GetWindowThreadProcessId(GetForegroundWindow(), out pid); return pid == snipastePid;
    }
    static void Key(Keys key)
    {
        keybd_event((byte)key, 0, 0, UIntPtr.Zero); Pump(60);
        keybd_event((byte)key, 0, 2, UIntPtr.Zero); Pump(200);
    }
    static void Capture(string name)
    {
        var bounds = Screen.PrimaryScreen.Bounds;
        using (var image = new Bitmap(bounds.Width, bounds.Height)) {
            using (var graphics = Graphics.FromImage(image)) graphics.CopyFromScreen(bounds.Location, Point.Empty, bounds.Size);
            image.Save(Path.Combine(output, name + ".png"), ImageFormat.Png);
        }
    }
    static void Command(string arguments)
    {
        using (var process = Process.Start(new ProcessStartInfo(snipaste, arguments) { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(snipaste) })) {
            Until(() => process.HasExited, "Snipaste command did not return");
            Check(process.ExitCode == 0, "Snipaste command failed: " + process.ExitCode);
        }
    }
    static void Show(int wait = 200)
    {
        Call(panel, "ClosePanel");
        var area = Screen.PrimaryScreen.WorkingArea;
        SetCursorPos(area.Left + 20, area.Bottom - 20);
        Call(panel, "ShowAt", new Point(area.Left + area.Width / 2, area.Top + area.Height / 2));
        Pump(wait); Check(panel.Visible && tracker.PanelInteractionActive, "Panel did not open");
    }
    static void CancelSnip(string name)
    {
        Key(Keys.Escape); Pump(250);
        // Fresh profiles may show Snipaste's confirmation before aborting.
        if (SnipFocused() && (WindowText(GetForegroundWindow(), true) == "#32770" || WindowText(GetForegroundWindow()) == "Snipaste")) {
            Capture(name + "-cancel-dialog"); Key(Keys.Enter); Pump(300);
        }
        Capture(name + "-after-escape");
        Check(!File.Exists(accidentalLaunch), "Screenshot confirmation accidentally launched the selected panel item");
        Until(() => !SnipFocused(), "Escape did not exit Snipaste; CrossGestures may have consumed it", 3000);
        Show(); Key(Keys.Escape); Pump(); Check(!panel.Visible, "Panel Escape did not recover after screenshot");
    }
    static void Case(string name, Action run)
    {
        try { run(); groups.Add(new JObject { ["name"] = name, ["passed"] = true }); }
        catch (Exception error) {
            Capture(name + "-failure");
            groups.Add(new JObject { ["name"] = name, ["passed"] = false, ["error"] = error.ToString(),
                ["panelVisible"] = panel.Visible, ["foregroundTitle"] = WindowText(GetForegroundWindow()) });
            // Dismiss only our panel before sending cleanup keys to our Snipaste.
            Call(panel, "ClosePanel");
            if (SnipFocused()) { Key(Keys.Escape); if (SnipFocused()) Key(Keys.Enter); }
        }
        File.WriteAllText(Path.Combine(output, "checkpoints.json"), groups.ToString());
    }
    static double PanelDifference(string actual, Point origin)
    {
        using (var before = new Bitmap(Path.Combine(output, "reference.png")))
        using (var after = new Bitmap(actual)) {
            var desktop = Screen.PrimaryScreen.Bounds;
            var rect = panel.Bounds; double difference = 0; long samples = 0;
            for (int y = rect.Top + 12; y < rect.Bottom - 12; y += 2)
                for (int x = rect.Left + 12; x < rect.Right - 12; x += 2) {
                    var a = before.GetPixel(x - desktop.Left, y - desktop.Top);
                    var b = after.GetPixel(x - origin.X, y - origin.Y);
                    difference += Math.Abs(a.R - b.R) + Math.Abs(a.G - b.G) + Math.Abs(a.B - b.B); samples += 3;
                }
            return difference / samples;
        }
    }
    [STAThread] static int Main(string[] args)
    {
        if (args.Length != 4) return 2;
        output = Path.GetFullPath(args[1]); Directory.CreateDirectory(output);
        snipaste = Path.GetFullPath(args[2]); snipastePid = int.Parse(args[3]);
        var previous = GetForegroundWindow(); string fatal = null;
        try {
            SetProcessDPIAware(); Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            Application.ThreadException += (sender, e) => uiError = e.Exception;
            var profile = Path.Combine(output, "profile"); Directory.CreateDirectory(profile);
            Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", profile);
            accidentalLaunch = Path.Combine(output, "accidental-launch.txt");
            var slots = new object[16]; slots[0] = new { id = "screenshot-test", label = "Screenshot Test", type = "application", target = Path.Combine(Environment.SystemDirectory, "cmd.exe"), arguments = "/c echo unexpected>\"" + accidentalLaunch + "\"" };
            var config = Path.Combine(profile, "panel-v1.json");
            File.WriteAllText(config, JsonConvert.SerializeObject(new { schemaVersion = 1, slots }));
            var saved = File.ReadAllBytes(config);
            var app = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            using (panel = (Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.QuickPanelForm"),
                new object[] { new Func<string>(() => "frost"), new Func<int>(() => 100), new Func<bool>(() => false) }))
            using (tracker = new Win32MousePathTracker2 { TriggerButton = 0 }) {
                app.GetType("WGestures.App.Program").GetMethod("ConnectPanelDismissal", BindingFlags.Static | BindingFlags.NonPublic)
                    .Invoke(null, new object[] { tracker, panel, new WindowsFormsSynchronizationContext() });
                Call(Field(tracker, "_mouseKbdHook"), "Install"); Pump(200);
                Call(panel, "Prime", Screen.PrimaryScreen.WorkingArea.Location);
                Case("full-screen-content", () => {
                    Show(); Capture("reference"); var file = Path.Combine(output, "snipaste-full.png");
                    Command("snip --full -o \"" + file + "\""); Until(() => File.Exists(file), "Full screenshot not saved");
                    Pump(); var difference = PanelDifference(file, Screen.PrimaryScreen.Bounds.Location);
                    File.WriteAllText(Path.Combine(output, "full-pixel-error.txt"), difference.ToString(System.Globalization.CultureInfo.InvariantCulture));
                    Check(difference < 3, "Panel missing or changed in full screenshot: " + difference);
                });
                foreach (int delay in new[] { 200, 3500 }) {
                    var name = "f1-escape-" + delay;
                    Case(name, () => {
                        Show(delay); Key(Keys.F1); Until(SnipFocused, "F1 did not activate Snipaste");
                        Pump(300); Capture(name + "-active"); CancelSnip(name);
                    });
                }
                Case("region-content-and-input", () => {
                    Show(); Capture("reference"); var rect = panel.Bounds; var file = Path.Combine(output, "snipaste-region.png");
                    Command("snip -o \"" + file + "\""); Until(SnipFocused, "Region capture did not activate"); Pump(300);
                    var start = new Point(rect.Left - 16, rect.Top - 16); var end = new Point(rect.Right + 16, rect.Bottom + 16);
                    SetCursorPos(start.X, start.Y); Pump(100); mouse_event(2, 0, 0, 0, UIntPtr.Zero); Pump(100);
                    for (int step = 1; step <= 12; step++) {
                        SetCursorPos(start.X + (end.X - start.X) * step / 12, start.Y + (end.Y - start.Y) * step / 12); Pump(25);
                    }
                    mouse_event(4, 0, 0, 0, UIntPtr.Zero); Pump(200);
                    Until(() => File.Exists(file), "Selection did not save; pointer input may have been blocked");
                    var difference = PanelDifference(file, start);
                    File.WriteAllText(Path.Combine(output, "region-pixel-error.txt"), difference.ToString(System.Globalization.CultureInfo.InvariantCulture));
                    Check(difference < 3, "Panel missing or changed in selected image: " + difference);
                });
                Case("menu-f1-and-escape", () => {
                    Show(); var first = ((Button[])Field(panel, "_tiles"))[0];
                    Call(panel, "TileMouseUp", first, new MouseEventArgs(MouseButtons.Right, 1, 8, 8, 0)); Pump();
                    Key(Keys.F1); Until(SnipFocused, "F1 did not activate Snipaste from the tile menu");
                    Pump(300); Capture("menu-f1-active"); CancelSnip("menu-f1");
                });
                Case("paired-keyboard-activation", () => {
                    Check(!File.Exists(accidentalLaunch), "Screenshot cases unexpectedly launched an item");
                    foreach (var key in new[] { Keys.Enter, Keys.Space }) {
                        Show(); ((Button[])Field(panel, "_tiles"))[0].Focus(); Pump();
                        Key(key); Until(() => File.Exists(accidentalLaunch), "Normal " + key + " no longer activates the tile");
                        Check(!panel.Visible, "Keyboard launch did not dismiss the panel");
                        File.Delete(accidentalLaunch);
                    }
                    Show(); var first = ((Button[])Field(panel, "_tiles"))[0]; first.Focus(); Pump();
                    // An orphan release from another application's dialog must be harmless.
                    keybd_event((byte)Keys.Enter, 0, 2, UIntPtr.Zero); Pump(250);
                    Check(panel.Visible && !File.Exists(accidentalLaunch), "Orphan Enter release launched the focused tile");
                });
                Check(saved.SequenceEqual(File.ReadAllBytes(config)), "Screenshot test modified panel configuration");
                Call(panel, "ClosePanel");
            }
        } catch (Exception error) { fatal = error.ToString(); }
        finally { if (previous != IntPtr.Zero) SetForegroundWindow(previous); }
        var passed = fatal == null && groups.Count == 6 && groups.All(g => (bool)g["passed"]);
        var result = new { passed, checks, groups, fatal, nativeInputHooks = true, realSnipaste = true, productionProfileModified = false };
        File.WriteAllText(Path.Combine(output, "result.json"), JsonConvert.SerializeObject(result, Formatting.Indented));
        Console.WriteLine(JsonConvert.SerializeObject(result)); return passed ? 0 : 1;
    }
}
