using System;
using System.Diagnostics;
using System.Drawing;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using WGestures.Core;
using WGestures.Core.Commands.Impl;
using WGestures.Core.Impl.Windows;

// Controls only its own temporary forms; it never injects mouse/keyboard input.
internal static class WindowsWindowActionSmoke
{
    private const int GwlExStyle = -20;
    private const long WsExTopmost = 0x00000008L;
    private const BindingFlags Instance = BindingFlags.Instance | BindingFlags.NonPublic;
    private static int checks;

    private sealed class TestContext : GestureContext
    {
        public int ActivationCalls;
        public override void ActivateTargetWindow() { ActivationCalls++; }
    }

    private static void Check(bool value, string message)
    {
        checks++;
        if (!value) throw new InvalidOperationException(message);
    }

    [STAThread]
    private static int Main()
    {
        var originalForeground = GetForegroundWindow();
        try
        {
            Application.EnableVisualStyles();
            LegacyFrozenTarget();
            PointerTargetWithDifferentFocus();
            OtherWindowOperationsKeepTarget();
            Console.WriteLine("{\"passed\":true,\"windowTargetChecks\":" + checks + "}");
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        finally
        {
            if (originalForeground != IntPtr.Zero) SetForegroundWindow(originalForeground);
        }
    }

    private static void LegacyFrozenTarget()
    {
        var origin = Screen.PrimaryScreen.WorkingArea.Location + new Size(80, 80);
        using (var target = CreateForm("target", origin, false))
        using (var overlay = CreateForm("overlay", origin, true))
        {
            target.Show();
            overlay.Show();
            Application.DoEvents();
            var point = target.PointToScreen(new Point(40, 60));
            Check(WindowFromPoint(point) == overlay.Handle, "The overlay must obscure the gesture start point.");
            var context = new TestContext { WinId = target.Handle, StartPoint = point };
            ExecuteWindow(context);
            Application.DoEvents();
            Check(IsTopMost(target.Handle) && IsTopMost(overlay.Handle),
                "Legacy captured context must change its target without changing the overlay.");
            ExecuteWindow(context);
            Application.DoEvents();
            Check(context.ActivationCalls == 2, "Legacy contexts must preserve their original activation behavior.");
            Check(!IsTopMost(target.Handle) && IsTopMost(overlay.Handle),
                "The second toggle must remove topmost from the captured target only.");
        }
    }

    private static void PointerTargetWithDifferentFocus()
    {
        var origin = Screen.PrimaryScreen.WorkingArea.Location + new Size(80, 80);
        using (var target = CreateForm("pointer target", origin, true))
        using (var other = CreateForm("keyboard focus", origin + new Size(360, 30), false))
        using (var overlay = CreateForm("trail overlay", origin, true))
        using (var tracker = new Win32MousePathTracker2())
        {
            target.Show();
            other.Show();
            Focus(other);
            var point = target.PointToScreen(new Point(40, 60));
            Check(WindowFromPoint(point) == target.Handle, "Pointer point must belong to target A.");
            tracker.PreferWindowUnderCursorAsTarget = false;
            var context = Capture(tracker, point, true);
            Check(context.WinId == other.Handle, "Foreground preference for shortcuts must remain unchanged.");
            Check(context.WindowControlTarget == target.Handle, "Window control must capture A while B has keyboard focus.");
            Check(context.WindowControlTargetProcessId == (uint)Process.GetCurrentProcess().Id,
                "Window control must remember the captured target process.");

            // During the gesture a topmost trail covers its start point and focus
            // remains on B. Neither surface/focus change may retarget the action.
            overlay.Show();
            Focus(other);
            Check(WindowFromPoint(point) == overlay.Handle, "Trail fixture must cover A before the action.");
            Capture(tracker, other.PointToScreen(new Point(40, 60)), false);
            Check(context.WindowControlTarget == target.Handle, "Mouse movement must not replace the frozen target.");
            Focus(target);
            ExecuteWindow(context);
            Application.DoEvents();
            Check(GetForegroundWindow() == target.Handle, "Window action must not activate the unrelated shortcut target B.");
            Check(!IsTopMost(target.Handle) && !IsTopMost(other.Handle) && IsTopMost(overlay.Handle),
                "A must lose topmost; B and the trail must retain their states.");

            overlay.Hide();
            Focus(other);
            context = Capture(tracker, point, true);
            ExecuteWindow(context);
            Application.DoEvents();
            Check(IsTopMost(target.Handle) && !IsTopMost(other.Handle), "Next gesture must restore A topmost without changing B.");

            tracker.PreferWindowUnderCursorAsTarget = true;
            Focus(other);
            context = Capture(tracker, point, true);
            Check(context.WinId == target.Handle && context.WindowControlTarget == target.Handle,
                "Pointer preference must still select A for shortcuts/app matching.");

            var recordedProcess = context.WindowControlTargetProcessId;
            context.WindowControlTargetProcessId = 0;
            ExecuteWindow(context);
            Check(IsTopMost(target.Handle) && !IsTopMost(other.Handle), "Unknown target ownership must cancel without fallback.");
            context.WindowControlTargetProcessId = recordedProcess;

            var empty = new TestContext {
                WinId = other.Handle, WindowControlTarget = IntPtr.Zero,
                WindowControlTargetProcessId = 0, StartPoint = point,
            };
            ExecuteWindow(empty);
            Check(!IsTopMost(other.Handle), "An empty captured pointer target must not fall back to keyboard focus.");

            // Closing the original target leaves a live window at the old point.
            // A late action must do nothing, not re-pick the overlay or focus B.
            target.Close();
            overlay.Show();
            Focus(other);
            ExecuteWindow(context);
            Application.DoEvents();
            Check(!IsTopMost(other.Handle) && IsTopMost(overlay.Handle), "Closed target must never redirect topmost to another window.");
        }
    }

    private static void OtherWindowOperationsKeepTarget()
    {
        var origin = Screen.PrimaryScreen.WorkingArea.Location + new Size(80, 80);
        using (var target = CreateForm("window operation target", origin, false))
        using (var other = CreateForm("unrelated window", origin + new Size(360, 30), false))
        using (var tracker = new Win32MousePathTracker2())
        {
            target.Show(); other.Show();
            tracker.PreferWindowUnderCursorAsTarget = false;
            Func<GestureContext> capture = () => {
                Focus(other);
                var context = Capture(tracker, target.PointToScreen(new Point(40, 60)), true);
                Check(context.WinId == other.Handle && context.WindowControlTarget == target.Handle,
                    "Window operation must freeze A independently from focus B.");
                return context;
            };
            ExecuteWindow(capture(), WindowControlCommand.WindowOperation.MAXIMIZE_RESTORE);
            WaitFor(() => target.WindowState == FormWindowState.Maximized, "A did not maximize");
            Check(other.WindowState == FormWindowState.Normal, "Maximize changed B.");
            ExecuteWindow(capture(), WindowControlCommand.WindowOperation.MAXIMIZE_RESTORE);
            WaitFor(() => target.WindowState == FormWindowState.Normal, "A did not restore");
            Check(other.WindowState == FormWindowState.Normal, "Restore changed B.");
            ExecuteWindow(capture(), WindowControlCommand.WindowOperation.MINIMIZE);
            WaitFor(() => target.WindowState == FormWindowState.Minimized, "A did not minimize");
            Check(other.WindowState == FormWindowState.Normal, "Minimize changed B.");
            target.WindowState = FormWindowState.Normal;
            Application.DoEvents();
            ExecuteWindow(capture(), WindowControlCommand.WindowOperation.CLOSE);
            WaitFor(() => target.IsDisposed, "A did not close");
            Check(!other.IsDisposed && other.WindowState == FormWindowState.Normal, "Close changed B.");
        }
    }

    private static void WaitFor(Func<bool> condition, string message)
    {
        var wait = Stopwatch.StartNew();
        while (!condition() && wait.ElapsedMilliseconds < 2000)
        {
            Application.DoEvents();
            Thread.Sleep(20);
        }
        Check(condition(), message);
    }

    private static GestureContext Capture(Win32MousePathTracker2 tracker, Point point, bool begin)
    {
        var type = typeof(Win32MousePathTracker2);
        type.GetField("_curPos", Instance).SetValue(tracker, point);
        type.GetMethod("UpdateContextAndEventArgs", Instance).Invoke(tracker, new object[] { begin });
        return (GestureContext)type.GetField("_currentContext", Instance).GetValue(tracker);
    }

    private static void ExecuteWindow(GestureContext context,
        WindowControlCommand.WindowOperation operation = WindowControlCommand.WindowOperation.TOP_MOST)
    {
        var intent = new GestureIntent {
            Command = new WindowControlCommand {
                ChangeWindowStateTo = operation,
            },
        };
        intent.Execute(context, null);
    }

    private static void Focus(Form window)
    {
        var wait = Stopwatch.StartNew();
        do
        {
            window.Activate();
            SetForegroundWindow(window.Handle);
            Application.DoEvents();
            if (GetForegroundWindow() == window.Handle) return;
            Thread.Sleep(20);
        } while (wait.ElapsedMilliseconds < 2000);
        throw new InvalidOperationException("Windows refused to focus the isolated test window.");
    }

    private static Form CreateForm(string name, Point location, bool topMost)
    {
        return new Form {
            Text = "CrossGestures window test: " + name,
            StartPosition = FormStartPosition.Manual,
            Location = location,
            Size = new Size(320, 240),
            TopMost = topMost,
            ShowInTaskbar = false,
        };
    }

    private static bool IsTopMost(IntPtr window)
    {
        return (GetWindowLongPtr(window, GwlExStyle).ToInt64() & WsExTopmost) != 0;
    }

    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    private static IntPtr GetWindowLongPtr(IntPtr window, int index)
    {
        return IntPtr.Size == 8 ? GetWindowLongPtr64(window, index)
            : new IntPtr(GetWindowLong32(window, index));
    }
    [DllImport("user32.dll", EntryPoint = "GetWindowLong")] private static extern int GetWindowLong32(IntPtr window, int index);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtr")] private static extern IntPtr GetWindowLongPtr64(IntPtr window, int index);
}
