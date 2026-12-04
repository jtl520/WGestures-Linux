using System;
using System.Collections;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using WGestures.Common.OsSpecific.Windows;
using WGestures.Core;
using WGestures.Core.Impl.Windows;

// Runs against the built assemblies. Configuration cases use a temporary
// directory; input cases never inject keys/clicks or modify the user's settings.
internal static class WindowsRegressionSmoke
{
    const BindingFlags Instance = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    const BindingFlags Static = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
    static int checks;
    static void Check(bool value, string message)
    { checks++; if (!value) throw new InvalidOperationException(message); }
    static object Get(object value, string field)
    { return value.GetType().GetField(field, Instance).GetValue(value); }
    static void Set(object value, string field, object fieldValue)
    { value.GetType().GetField(field, Instance).SetValue(value, fieldValue); }
    static object Call(object value, string method, params object[] args)
    {
        try { return value.GetType().GetMethod(method, Instance).Invoke(value, args); }
        catch (TargetInvocationException error) { throw error.InnerException ?? error; }
    }

    static void ConfigurationRecovery(Assembly application, string directory)
    {
        var program = application.GetType("WGestures.App.Program", true);
        var load = program.GetMethod("LoadConfiguration", Static).MakeGenericMethod(typeof(string));
        var defaults = Path.Combine(directory, "defaults");
        File.WriteAllText(defaults, "default");
        Func<string, string> read = path => {
            var text = File.ReadAllText(path);
            if (text == "broken") throw new FormatException("invalid fixture");
            if (text == "future") throw new NotSupportedException("newer schema");
            return path + "|" + text;
        };
        Func<string, Func<string, string>, string> run = (path, reader) => {
            try { return (string)load.Invoke(null, new object[] { path, defaults, reader }); }
            catch (TargetInvocationException error) { throw error.InnerException ?? error; }
        };
        var primary = Path.Combine(directory, "primary");
        File.WriteAllText(primary, "healthy");
        Check(run(primary, read) == primary + "|healthy", "Healthy config changed");
        Check(Directory.GetFiles(directory, "primary.recovery-*").Length == 0, "Healthy config created recovery files");

        File.WriteAllText(primary, "broken");
        File.WriteAllText(primary + ".bak", "personal-backup");
        Check(run(primary, read) == primary + "|personal-backup", "Valid backup was not restored/bound to primary");
        Check(File.ReadAllText(primary + ".bak") == "personal-backup", "Recovery consumed the backup");
        var originals = Directory.GetFiles(directory, "primary.recovery-*");
        Check(originals.Length == 1 && File.ReadAllText(originals[0]) == "broken", "Failed primary was not preserved exactly");

        File.WriteAllText(primary, "future");
        var rejected = false;
        try { run(primary, read); } catch (NotSupportedException) { rejected = true; }
        Check(rejected && File.ReadAllText(primary) == "future", "Unsupported format was overwritten");

        File.WriteAllText(primary, "healthy-but-unreadable");
        rejected = false;
        try { run(primary, path => { throw new IOException("temporary read failure"); }); }
        catch (IOException) { rejected = true; }
        Check(rejected && File.ReadAllText(primary) == "healthy-but-unreadable", "I/O failure overwrote configuration");

        File.WriteAllText(primary, "broken");
        File.WriteAllText(primary + ".bak", "broken");
        Check(run(primary, read) == primary + "|default", "Invalid primary/backup did not recover safely");
        Check(File.ReadAllText(primary + ".bak") == "broken", "Invalid backup was deleted");
        Check(Directory.GetFiles(directory, "primary.recovery-*").Length == 2, "Second failed primary was not preserved separately");

        File.Delete(primary);
        File.WriteAllText(primary + ".bak", "missing-primary-backup");
        Check(run(primary, read) == primary + "|missing-primary-backup", "Missing primary ignored valid backup");
        File.WriteAllText(primary, "broken");
        File.WriteAllText(primary + ".bak", "broken");
        File.WriteAllText(defaults, "broken");
        rejected = false;
        try { run(primary, read); } catch (FormatException) { rejected = true; }
        Check(rejected && File.ReadAllText(primary) == "broken", "Invalid recovery candidate replaced primary");
    }

    sealed class Context : GestureContext { public override void ActivateTargetWindow() { } }
    sealed class Tracker : IPathTracker
    {
        public bool Paused { get; set; }
        public bool IsSuspended { get { return false; } }
        public void Start() { }
        public void Stop() { }
        public void Dispose() { }
        public void SuspendTemprarily(GestureModifier modifiers) { }
        public event BeforePathStartEventHandler BeforePathStart;
        public event PathTrackEventHandler PathStart, PathGrow, EffectivePathGrow, PathEnd, PathCanceled, PathTimeout, PathModifier;
        public event Action<ScreenCorner> HotCornerTriggered;
        public event Action<ScreenEdge> EdgeRubbed;
    }
    static string ParseAt(Point start)
    {
        using (var parser = new GestureParser(new Tracker(), null))
        {
            parser.Enable8DirGesture = true;
            var context = new Context { StartPoint = start, GestureButton = GestureTriggerButton.Right };
            var args = new PathEventArgs(start, context);
            Call(parser, "PathTrackerOnPathStart", args);
            foreach (var delta in new[] { new Point(20, -20), new Point(50, -30) })
            {
                args.Location = new Point(start.X + delta.X, start.Y + delta.Y);
                Call(parser, "Parse", args);
            }
            var gesture = (Gesture)Get(parser, "_gesture");
            Check(gesture.Count() == 1, "A shallow change in a diagonal was split");
            return gesture.ToString();
        }
    }
    static void TranslationInvariantRecognition()
    {
        var expected = ParseAt(Point.Empty);
        foreach (var origin in new[] { new Point(100, 500), new Point(-900, 100), new Point(2000, -300) })
            Check(ParseAt(origin) == expected, "Translating a path changed its recognition");
    }

    static object MouseUp(Win32MousePathTracker2 tracker, int sideButton)
    {
        var hookType = typeof(Win32MousePathTracker2).Assembly.GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook", true);
        var eventType = hookType.GetNestedType("MouseHookEventArgs", BindingFlags.Public);
        var data = new Native.MSLLHOOKSTRUCT { mouseData = (uint)(sideButton << 16) };
        var memory = Marshal.AllocHGlobal(Marshal.SizeOf(data));
        try
        {
            Marshal.StructureToPtr(data, memory, false);
            var args = Activator.CreateInstance(eventType, new object[] { MouseMsg.WM_XBUTTONUP, 10, 10, IntPtr.Zero, memory });
            Call(tracker, "MouseHookProc", args);
            return args;
        }
        finally { Marshal.FreeHGlobal(memory); }
    }
    static void MatchingSideButtonRelease()
    {
        foreach (var button in new[] { GestureTriggerButton.X1, GestureTriggerButton.X2 })
        using (var tracker = new Win32MousePathTracker2())
        {
            Set(tracker, "_captured", true);
            Set(tracker, "_gestureBtn", button);
            var queue = (ICollection)Get(tracker, "_msgQueue");
            var same = button == GestureTriggerButton.X1 ? 1 : 2;
            MouseUp(tracker, same == 1 ? 2 : 1);
            Check((bool)Get(tracker, "_captured") && queue.Count == 0, "Other side button ended the gesture");
            MouseUp(tracker, same);
            Check(!(bool)Get(tracker, "_captured") && queue.Count == 1, "Matching release did not end the gesture exactly once");
        }
    }
    static void PauseCancelsCapture()
    {
        using (var tracker = new Win32MousePathTracker2())
        {
            var canceled = 0;
            var ended = 0;
            tracker.PathCanceled += args => canceled++;
            tracker.PathEnd += args => ended++;
            Set(tracker, "_captured", true);
            Set(tracker, "_gestureBtn", GestureTriggerButton.X1);
            Set(tracker, "_initialMoveValid", true);
            Set(tracker, "_isVirtualGesturing", true);
            Set(tracker, "_middlePanelCandidate", true);
            tracker.StayTimeout = true;
            var timer = (System.Timers.Timer)Get(tracker, "_stayTimer");
            timer.Start();
            tracker.Paused = true;
            Check(tracker.Paused, "Pause did not immediately stop capture");
            Call(tracker, "OnPauseResume", true);
            Check(canceled == 1 && ended == 0, "Pause executed/completed the active gesture");
            Check(!(bool)Get(tracker, "_captured") && !(bool)Get(tracker, "_isVirtualGesturing") &&
                !(bool)Get(tracker, "_initialMoveValid") && !(bool)Get(tracker, "_middlePanelCandidate"), "Pause kept stale input state");
            Check(!timer.Enabled, "Pause kept the timeout timer running");
            MouseUp(tracker, 1); // physical release while paused must not finish it
            tracker.Paused = false;
            Check(tracker.Paused, "Resume accepted input before queued cancellation completed");
            Call(tracker, "OnPauseResume", false);
            Check(!tracker.Paused && !(bool)Get(tracker, "_captured") && ended == 0, "Resume resurrected the old gesture");
            Call(tracker, "StayTimeoutProc", null, null); // queued Elapsed after Stop
            Check(!(bool)Get(tracker, "_isTimeout"), "Late timer callback restored canceled gesture state");
        }
    }
    static void HookShutdown()
    {
        var type = typeof(Win32MousePathTracker2).Assembly.GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook", true);
        foreach (var subscribe in new[] { false, true })
        {
            var hook = Activator.CreateInstance(type, true);
            if (subscribe) type.GetEvent("GotMessage", Instance).AddEventHandler(hook, new Func<Native.MSG, bool>(msg => true));
            try
            {
                Call(hook, "Install");
                var wait = Stopwatch.StartNew();
                while ((uint)Get(hook, "_hookThreadNativeId") == 0 && wait.ElapsedMilliseconds < 3000) Thread.Sleep(10);
                Check((uint)Get(hook, "_hookThreadNativeId") != 0, "Hook thread did not initialize");
                Call(hook, "Uninstall");
                Check(Get(hook, "_hookThread") == null, "Close message did not stop the hook thread");
            }
            finally { ((IDisposable)hook).Dispose(); }
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        var directory = Path.Combine(Path.GetTempPath(), "CrossGesturesRegression-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        try
        {
            var app = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            var settings = app.GetType("WGestures.App.AppSettings", true);
            var envProfile = Environment.GetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY");
            try
            {
                Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", null);
                var path = (string)settings.GetProperty("UserDataDirectory", Static).GetValue(null, null);
                Check(path == Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "YingDev.com", "WGestures", "2.2.3.0"), "Product update would switch the user's profile");
            }
            finally { Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", envProfile); }
            ConfigurationRecovery(app, directory);
            TranslationInvariantRecognition();
            MatchingSideButtonRelease();
            PauseCancelsCapture();
            HookShutdown();
            Console.WriteLine("{\"passed\":true,\"checks\":" + checks + "}");
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        finally { Directory.Delete(directory, true); }
    }
}
