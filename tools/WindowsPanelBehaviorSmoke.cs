using System;
using System.Collections;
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
using WGestures.Common.OsSpecific.Windows;
using WGestures.Core;
using WGestures.Core.Impl.Windows;
using Screen = System.Windows.Forms.Screen;

// Loads the real App assembly and its production input wiring. Hook callbacks
// receive fixtures on a worker thread; no keys/clicks are injected globally.
// Native forms, focus, menus, modal editors, GDI text and PNGs require Windows.
// Transfer cases inject real mouse/keyboard input only into the isolated test panel.
internal static class WindowsPanelBehaviorSmoke
{
    const BindingFlags Members = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
    static Form panel;
    static Win32MousePathTracker2 tracker;
    static string output;
    static int checks;
    static Exception uiError;
    static int selectedScalePercent = 100;
    static string selectedSkin = "frost";
    static bool selectedDefaultExpanded;
    static readonly System.Collections.Generic.List<string> completedGroups = new System.Collections.Generic.List<string>();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    static object Field(object obj, string name) { return obj.GetType().GetField(name, Members).GetValue(obj); }
    static void Set(object obj, string name, object value) { obj.GetType().GetField(name, Members).SetValue(obj, value); }
    static object Call(object obj, string name, params object[] args)
    {
        try { return obj.GetType().GetMethod(name, Members).Invoke(obj, args); }
        catch (TargetInvocationException error) { throw error.InnerException ?? error; }
    }
    static void Check(bool ok, string text) { checks++; if (!ok) throw new InvalidOperationException(text); }
    static void Checkpoint(string group)
    {
        completedGroups.Add(group);
        File.AppendAllText(Path.Combine(output, "checkpoints.jsonl"), JsonConvert.SerializeObject(
            new { group, passed = true, checks, utc = DateTime.UtcNow.ToString("o") }) + Environment.NewLine);
        Console.WriteLine("CHECKPOINT PASSED: " + group + " (checks=" + checks + ")");
    }
    static bool Visible { get { return IsWindowVisible(panel.Handle); } }
    static void Pump(int milliseconds = 35)
    {
        var watch = Stopwatch.StartNew();
        do { Application.DoEvents(); Thread.Sleep(2); } while (watch.ElapsedMilliseconds < milliseconds);
        if (uiError != null) throw new InvalidOperationException("UI thread error", uiError);
    }
    static void HookThread(Action work)
    {
        Exception failure = null;
        var thread = new Thread(() => { try { work(); } catch (Exception error) { failure = error; } });
        thread.Start(); Check(thread.Join(2000), "Hook callback blocked on UI thread");
        if (failure != null) throw failure;
    }
    static bool Mouse(MouseMsg message, Point point)
    {
        bool handled = false;
        HookThread(() => {
            var eventType = typeof(Win32MousePathTracker2).Assembly
                .GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook").GetNestedType("MouseHookEventArgs");
            var data = new Native.MSLLHOOKSTRUCT { mouseData = 1U << 16 };
            var memory = Marshal.AllocHGlobal(Marshal.SizeOf(data));
            try {
                Marshal.StructureToPtr(data, memory, false);
                var args = Activator.CreateInstance(eventType, message, point.X, point.Y, IntPtr.Zero, memory);
                Call(tracker, "MouseHookProc", args); handled = (bool)eventType.GetProperty("Handled").GetValue(args);
            } finally { Marshal.FreeHGlobal(memory); }
        });
        return handled;
    }
    static bool Escape(KeyboardEventType type, bool tagged = false)
    {
        bool handled = false;
        HookThread(() => {
            var eventType = typeof(Win32MousePathTracker2).Assembly
                .GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook").GetNestedType("KeyboardHookEventArgs");
            var data = new Native.KBDLLHOOKSTRUCT { dwExtraInfo = new UIntPtr(tagged ? 19900620U : 0U) };
            var args = Activator.CreateInstance(eventType, type, Keys.Escape, IntPtr.Zero, data);
            Call(tracker, "KeyboardHookProc", args); handled = (bool)Field(args, "Handled");
        });
        return handled;
    }
    static void Show()
    {
        Call(panel, "ClosePanel");
        var area = Screen.PrimaryScreen.WorkingArea;
        Call(panel, "ShowAt", new Point(area.Left + area.Width / 2, area.Top + area.Height / 2));
        Pump(); Check(Visible && tracker.PanelInteractionActive, "Panel did not open/publish visibility");
    }
    static Point Inside { get { return new Point(panel.Left + panel.Width / 2, panel.Top + 20); } }
    static Point Outside { get { return new Point(panel.Right + 40, panel.Bottom + 40); } }
    static ContextMenuStrip Menu { get { return (ContextMenuStrip)panel.GetType().GetProperty("ActiveItemMenu", Members).GetValue(panel); } }
    static void OpenMenu()
    {
        var first = ((Button[])Field(panel, "_tiles"))[0];
        Call(panel, "TileMouseUp", first, new MouseEventArgs(MouseButtons.Right, 1, 8, 8, 0));
        Pump(); Check(Menu != null && Menu.Visible, "Item menu did not open");
    }
    static void DismissalCases()
    {
        Show();
        foreach (var message in new[] { MouseMsg.WM_LBUTTONDOWN, MouseMsg.WM_LBUTTONUP })
            Check(!Mouse(message, Inside), "Internal left click was swallowed");
        Pump(); Check(Visible, "Internal click closed panel");
        var expand = (Button)Field(panel, "_expand");
        expand.PerformClick(); Pump();
        var last = ((Button[])Field(panel, "_tiles"))[15];
        var point = last.PointToScreen(new Point(last.Width / 2, last.Height / 2));
        Check(tracker.PanelDismissalHitTest(point) && tracker.PanelSurfaceHitTest(point), "Expanded bounds not published");
        Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, point), "Expanded internal click swallowed");
        Pump(); Check(Visible, "Expanded internal click closed panel");
        Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, Outside), "Outside press swallowed");
        Check(Visible, "Hook thread directly hid UI instead of posting");
        Pump(); Check(!Visible && !tracker.PanelInteractionActive, "Outside press did not close panel");
        Check(!Mouse(MouseMsg.WM_LBUTTONUP, Outside), "Outside matching release swallowed");
        foreach (var button in new[] { MouseMsg.WM_RBUTTONDOWN, MouseMsg.WM_XBUTTONDOWN }) {
            Show(); Check(!Mouse(button, Outside), "Unconfigured outside gesture button swallowed");
            Pump(); Check(!Visible, "Outside right/side press did not close panel");
        }
        Show(); Mouse(MouseMsg.WM_MOUSEMOVE, Outside); Mouse(MouseMsg.WM_MOUSEMOVE, Inside);
        Pump(); Check(Visible, "Pointer motion alone closed panel");
        Check(Escape(KeyboardEventType.KeyDown), "Escape after leave/reenter not handled");
        Pump(); Check(!Visible, "Escape after leave/reenter did not close");
        Check(Escape(KeyboardEventType.KeyUp), "Escape release not paired after hide");
        Check(!Escape(KeyboardEventType.KeyDown) && !Escape(KeyboardEventType.KeyUp), "Closed panel swallowed Escape");
        Show();
        Check(Escape(KeyboardEventType.KeyDown), "Escape press not captured");
        Set(tracker, "_isPaused", true);
        Check(!Escape(KeyboardEventType.KeyUp, true), "Tagged release was consumed");
        Check(Escape(KeyboardEventType.KeyUp), "Pause lost captured Escape release");
        Set(tracker, "_isPaused", false); Pump();
        Check(!Escape(KeyboardEventType.KeyDown) && !Escape(KeyboardEventType.KeyUp), "Pause left stale Escape capture");
        Show(); Check(Escape(KeyboardEventType.KeyDown), "Second Escape press not captured");
        Set(tracker, "_simulatingInput", true);
        Check(Escape(KeyboardEventType.KeyUp), "Simulation phase lost physical release");
        Set(tracker, "_simulatingInput", false); Pump();
        Show(); Set(tracker, "_captured", true);
        Check(Escape(KeyboardEventType.KeyDown), "Gesture cancellation lost Escape");
        Pump(); Check(Visible && (bool)Field(tracker, "_gestureCanceled"), "Escape canceled panel instead of gesture");
        Escape(KeyboardEventType.KeyUp); Set(tracker, "_captured", false); Set(tracker, "_gestureCanceled", false);
        // Exercise the lost-Deactivate case with real native focus elsewhere.
        Set(panel, "_editing", true); Call(panel, "PublishInputState");
        using (var other = new Form { Text = "CrossGestures isolated focus target", Size = new Size(220, 120) }) {
            other.Show(); other.Activate(); SetForegroundWindow(other.Handle); Pump();
            Set(panel, "_editing", false); Call(panel, "PublishInputState");
            Check(Visible && !panel.ContainsFocus, "Could not establish unfocused visible popup fixture");
            Check(Escape(KeyboardEventType.KeyDown), "Unfocused popup did not capture Escape"); Pump();
            Check(!Visible, "Unfocused popup ignored Escape"); Escape(KeyboardEventType.KeyUp);
        }
    }
    static void MenuAndEditorCases()
    {
        Show(); OpenMenu();
        var menu = Menu;
        var point = new Point(menu.Left + 4, menu.Top + 4);
        Check(tracker.PanelDismissalHitTest(point), "Menu bounds missing from hit test");
        Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, point), "Menu click swallowed");
        Pump(); Check(Visible && menu.Visible, "Menu internal click dismissed parent");
        Check(Escape(KeyboardEventType.KeyDown), "Menu Escape not handled"); Pump();
        Check(!Visible && !menu.Visible, "Menu Escape did not close parent and menu");
        Escape(KeyboardEventType.KeyUp);
        Show(); OpenMenu(); menu = Menu;
        var outside = new Point(Math.Max(panel.Right, menu.Right) + 40, Math.Max(panel.Bottom, menu.Bottom) + 40);
        Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, outside), "Menu outside click swallowed"); Pump();
        Check(!Visible && !menu.Visible, "Outside click left popup or menu open");
        Show();
        // Queue an outside close, then open the actual modal editor before its
        // callback runs. The posted close must re-check the editor state.
        Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, Outside), "Queued outside click swallowed");
        bool editorChecked = false;
        using (var timer = new System.Windows.Forms.Timer { Interval = 30 }) {
            timer.Tick += delegate {
                var editor = Application.OpenForms.Cast<Form>().FirstOrDefault(f => f.GetType().Name == "PanelItemDialog");
                if (editor == null) return;
                timer.Stop();
                try {
                    Check(Visible, "Queued close hid owner after editor opened");
                    Check(!tracker.PanelDismissalAllowed(), "Editor did not protect its input");
                    Check(!Escape(KeyboardEventType.KeyDown) && !Escape(KeyboardEventType.KeyUp), "Panel stole editor Escape");
                    Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, Outside), "Editor outside click swallowed");
                    var key = Message.Create(editor.Handle, 0x100, (IntPtr)Keys.Escape, IntPtr.Zero);
                    Check(editor.PreProcessMessage(ref key), "Editor did not handle its Escape");
                    editorChecked = true;
                } catch (Exception error) { uiError = error; }
                finally { if (!editor.IsDisposed) editor.Close(); }
            };
            timer.Start(); Call(panel, "EditItem", 0, null);
        }
        Pump(); Check(editorChecked && Visible, "Editor cancellation closed parent");
        Check(tracker.PanelDismissalAllowed(), "Editor left dismissal disabled");
        int toggles = 0;
        tracker.MiddlePanelRequested += point => { toggles++; panel.BeginInvoke(new Action(() => Call(panel, "ToggleAt", point))); };
        tracker.MiddlePanelEnabled = true; tracker.DisableInFullscreen = false;
        Check(Mouse(MouseMsg.WM_MBUTTONDOWN, Inside), "Middle toggle press not owned"); Pump();
        Check(!Visible && toggles == 1, "Middle toggle no longer closed panel");
        Check(Mouse(MouseMsg.WM_MBUTTONUP, Outside), "Middle toggle release not owned");
    }
    static void LayoutCases()
    {
        Show();
        var bytes = File.ReadAllBytes(Path.Combine(output, "profile", "panel-v1.json"));
        foreach (var scale in new[] { .85F, 1F, 1.25F, 1.5F, 2F }) {
            Set(panel, "_scale", scale); Call(panel, "UpdateTiles"); Pump();
            var tiles = (Button[])Field(panel, "_tiles");
            Check(tiles[0].Font.Size < panel.Font.Size, "Item font is not smaller");
            foreach (var tile in tiles.Take(2)) {
                var bounds = (RectangleF)tile.GetType().GetProperty("LabelBounds", Members).GetValue(tile);
                using (var graphics = tile.CreateGraphics())
                using (var format = new StringFormat { Alignment = StringAlignment.Center,
                    LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter,
                    FormatFlags = StringFormatFlags.LineLimit }) {
                    int fitted, lines;
                    graphics.MeasureString(tile.Text, tile.Font, bounds.Size, format, out fitted, out lines);
                    Check(fitted == tile.Text.Length && lines <= 2, "Ordinary/unspaced name clipped at scale " + scale + ": " + tile.Text);
                }
            }
            var tooltip = (ToolTip)Field(panel, "_tooltip");
            Check(tooltip.GetToolTip(tiles[2]).Contains(tiles[2].Text), "Long name lost full tooltip");
            Check(tooltip.GetToolTip(tiles[2]) == tiles[2].Text + Environment.NewLine + "Fixture description",
                "Full name tooltip lost its custom description");
            Check(tooltip.GetToolTip(tiles[0]) == tiles[0].Text + Environment.NewLine + "打开文件夹：" + Path.Combine(output, "profile"),
                "Full name tooltip lost its type/target fallback");
            using (var bitmap = new Bitmap(panel.Width, panel.Height)) {
                panel.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                bitmap.Save(Path.Combine(output, "panel-labels-" + (int)(scale * 100) + ".png"), ImageFormat.Png);
            }
            Checkpoint("layout-scale-" + (int)(scale * 100));
        }
        Check(bytes.SequenceEqual(File.ReadAllBytes(Path.Combine(output, "profile", "panel-v1.json"))), "UI checks changed shortcut configuration");
    }
    static void PanelDefaultStateCases()
    {
        foreach (var expanded in new[] { false, true, false }) {
            selectedDefaultExpanded = expanded;
            Show();
            Check((bool)Field(panel, "_expanded") == expanded && (int)Field(panel, "_visibleRows") == (expanded ? 4 : 1),
                "Opening panel did not apply the configured default state");
            ((Button)Field(panel, "_expand")).PerformClick(); Pump();
            Check((bool)Field(panel, "_expanded") != expanded, "Manual expansion toggle did not work");
            Call(panel, "RefreshAppearance"); Pump();
            Check((bool)Field(panel, "_expanded") != expanded, "Appearance refresh reset manual expansion");
            Call(panel, "ShowAt", Inside); Pump();
            Check((bool)Field(panel, "_expanded") != expanded, "Visible reposition reset manual expansion");
            Show();
            Check((bool)Field(panel, "_expanded") == expanded && (int)Field(panel, "_visibleRows") == (expanded ? 4 : 1),
                "Reopening panel did not restore the configured default state");
        }
        selectedDefaultExpanded = true;
        Call(panel, "RefreshAppearance"); Pump();
        Check(!(bool)Field(panel, "_expanded"), "Changing the default changed the visible panel");
        Show(); Check((bool)Field(panel, "_expanded"), "Changed default was not applied on the next opening");
        selectedDefaultExpanded = false;
        Show();
    }
    static void PanelScaleCases()
    {
        var type = panel.GetType();
        var calculate = type.GetMethod("CalculatePanelScale", BindingFlags.Static | BindingFlags.NonPublic);
        var normalize = type.GetMethod("NormalizeScalePercent", BindingFlags.Static | BindingFlags.NonPublic);
        foreach (var invalid in new object[] { null, "100", true, 49, 201, 75.5, 100.0, long.MaxValue })
            Check((int)normalize.Invoke(null, new object[] { invalid }) == 100, "Malformed stored scale did not default safely");
        foreach (var area in new[] { new Size(800, 600), new Size(1280, 720), new Size(3840, 2160) })
        foreach (var dpi in new uint[] { 96, 144, 192 }) {
            var previous = 0F;
            foreach (var percent in new[] { 50, 75, 100, 125, 150, 200 }) {
                var scale = (float)calculate.Invoke(null, new object[] { area, dpi, percent });
                Check(scale >= previous && Math.Round(380 * scale) <= area.Width && Math.Round(490 * scale) <= area.Height,
                    "Scale was not monotonic or exceeded the monitor at " + area + "/" + dpi + "/" + percent);
                previous = scale;
            }
        }
        selectedScalePercent = 100; Set(panel, "_appliedDpi", 0U); Show();
        var baseScale = (float)Field(panel, "_baseScale");
        Check(Math.Abs((float)Field(panel, "_scale") - baseScale) < .0001F, "100 percent changed baseline monitor adaptation");
        Check(panel.Width == Math.Max(1, (int)Math.Round(380 * baseScale)) &&
            Math.Abs(panel.Font.Size - Math.Max(11, (int)Math.Round(12 * baseScale))) < .01F,
            "100 percent changed baseline panel dimensions/font");
        var nativeDpi = (uint)Field(panel, "_appliedDpi");
        var workingArea = Screen.FromControl(panel).WorkingArea;
        var originalSystemFont = SystemFonts.MessageBoxFont.Size;
        foreach (var percent in new[] { 50, 75, 100, 125, 150, 200 }) {
            selectedScalePercent = percent;
            Call(panel, "RefreshAppearance"); Pump();
            var expectedScale = (float)calculate.Invoke(null, new object[] { workingArea.Size, nativeDpi, percent });
            var effectiveFactor = expectedScale / baseScale;
            var tiles = (Button[])Field(panel, "_tiles");
            Check(Visible && panel.Width == (int)Math.Round(380 * expectedScale), "Live panel scale did not resize at " + percent);
            Check(Math.Abs(tiles[0].Font.Size - Math.Max(9F, 10.5F * baseScale) * effectiveFactor) < .01F,
                "Tile font did not scale with the panel at " + percent);
            Check(tiles[0].Image.Width == Math.Max(1, (int)Math.Round(36 * expectedScale)) &&
                tiles[0].Margin.Left == Math.Max(1, (int)Math.Round(2 * expectedScale)), "Icon or spacing did not scale at " + percent);
            var expand = (Button)Field(panel, "_expand"); expand.PerformClick(); Pump();
            Check(workingArea.Contains(panel.Bounds) && panel.Height == (int)Math.Round(490 * expectedScale),
                "Expanded panel exceeded work area at " + percent);
            var last = tiles[15].PointToScreen(new Point(tiles[15].Width / 2, tiles[15].Height / 2));
            Check(tracker.PanelDismissalHitTest(last) && tracker.PanelSurfaceHitTest(last), "Scaled bounds snapshot stale at " + percent);
            using (var bitmap = new Bitmap(panel.Width, panel.Height)) {
                panel.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                bitmap.Save(Path.Combine(output, "panel-user-scale-" + percent + ".png"), ImageFormat.Png);
            }
            Check(!Mouse(MouseMsg.WM_LBUTTONDOWN, Outside), "Scaled outside click was swallowed"); Pump();
            Check(!Visible, "Scaled outside click did not dismiss at " + percent);
            Check(!Mouse(MouseMsg.WM_LBUTTONUP, Outside), "Scaled outside release was swallowed");
            Show(); Mouse(MouseMsg.WM_MOUSEMOVE, Outside); Mouse(MouseMsg.WM_MOUSEMOVE, Inside);
            Check(Escape(KeyboardEventType.KeyDown), "Scaled Escape not captured at " + percent); Pump();
            Check(!Visible && Escape(KeyboardEventType.KeyUp), "Scaled Escape did not dismiss/pair at " + percent);
            Show();
            Checkpoint("user-scale-" + percent);
        }
        Check(SystemFonts.MessageBoxFont.Size == originalSystemFont, "Panel scale changed system font");
        selectedScalePercent = 100; Call(panel, "RefreshAppearance");
    }
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    delegate bool EnumWindowCallback(IntPtr window, IntPtr parameter);
    [DllImport("user32.dll")] static extern bool EnumThreadWindows(uint thread, EnumWindowCallback callback, IntPtr parameter);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, System.Text.StringBuilder name, int count);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr window, uint command);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wparam, IntPtr lparam);
    static void DeletePageWithResponse(bool yes)
    {
        bool answered = false;
        using (var timer = new System.Windows.Forms.Timer { Interval = 30 }) {
            timer.Tick += delegate {
                EnumThreadWindows(GetCurrentThreadId(), (window, unused) => {
                    var name = new System.Text.StringBuilder(80); GetClassName(window, name, name.Capacity);
                    if (name.ToString() != "#32770" || GetWindow(window, 4) != panel.Handle) return true;
                    timer.Stop(); answered = true;
                    SendMessage(window, 0x111, (IntPtr)(yes ? 6 : 7), IntPtr.Zero);
                    return false;
                }, IntPtr.Zero);
            };
            timer.Start(); Call(panel, "DeletePage");
        }
        Pump(); Check(answered, "Page deletion did not request confirmation");
    }
    static JObject PanelDocument(string path) { return JObject.Parse(File.ReadAllText(path)); }
    static void PageCases()
    {
        var path = Path.Combine(output, "profile", "panel-v1.json");
        var original = File.ReadAllBytes(path);
        var errors = new System.Collections.Generic.List<string>();
        panel.GetType().GetProperty("NotifyError").SetValue(panel, new Action<string>(errors.Add));
        try {
            Show();
            var firstSlots = PanelDocument(path)["slots"].DeepClone();
            ((Button)Field(panel, "_expand")).PerformClick(); Pump();
            Call(panel, "AddPage"); Pump();
            var document = PanelDocument(path);
            Check((int)document["schemaVersion"] == 2 && document["slots"] == null && ((JArray)document["pages"]).Count == 2,
                "Adding a page did not migrate the legacy document to v2");
            var secondId = (string)document["activePageId"];
            Check(secondId != "page-1" && document["pages"][1]["slots"].All(slot => slot.Type == JTokenType.Null),
                "New page is not empty and active");
            Check((bool)Field(panel, "_expanded"), "Adding a page reset manual expansion");
            var firstSaved = document["pages"][0]["slots"].DeepClone();
            Check(firstSaved[0]["label"].ToString() == firstSlots[0]["label"].ToString(), "Legacy first page changed during migration");
            // Another window changes only the active page. A drop still belongs
            // to the page displayed when this event started.
            document["activePageId"] = "page-1"; File.WriteAllText(path, document.ToString());
            var folder = Path.Combine(output, "page-drop"); Directory.CreateDirectory(folder);
            Call(panel, "HandleTileDrop", 0, new[] { folder }); Pump();
            document = PanelDocument(path);
            Check((string)document["pages"][1]["slots"][0]["target"] == folder && JToken.DeepEquals(firstSaved, document["pages"][0]["slots"]),
                "A page-specific drop modified another page");
            Show(); Check((string)PanelDocument(path)["activePageId"] == secondId, "Reopening lost active page");
            OpenMenu(); Call(panel, "ChangePage", -1);
            Check((string)PanelDocument(path)["activePageId"] == secondId, "Navigation changed pages while item menu was open");
            Menu.Close(); Pump(); Show();
            Set(panel, "_editing", true); Call(panel, "ChangePage", -1); Set(panel, "_editing", false); Call(panel, "PublishInputState");
            Check((string)PanelDocument(path)["activePageId"] == secondId, "Navigation changed pages during editing");
            var wheelTile = ((Button[])Field(panel, "_tiles"))[0];
            SendMessage(wheelTile.Handle, 0x020A, new IntPtr(120 << 16), IntPtr.Zero); Pump();
            Check((string)PanelDocument(path)["activePageId"] == "page-1", "Native tile wheel did not select the previous page");
            Call(panel, "ChangePage", -1); Check((string)PanelDocument(path)["activePageId"] == "page-1", "Previous page wrapped at the start");
            var pageNumbers = (System.Collections.IList)Field(panel, "_pageNumbers");
            ((Button)pageNumbers[1]).PerformClick(); Pump();
            Check((string)PanelDocument(path)["activePageId"] == secondId, "Direct page button did not select the second page");
            ((Button)pageNumbers[0]).PerformClick(); Pump();
            SendMessage(((Control)pageNumbers[0]).Handle, 0x020A, new IntPtr(-120 << 16), IntPtr.Zero); Pump();
            Check((string)PanelDocument(path)["activePageId"] == secondId, "Native page-number wheel did not select the next page");
            SendMessage(((Button)Field(panel, "_previousPage")).Handle, 0x020A, new IntPtr(120 << 16), IntPtr.Zero); Pump();
            Check((string)PanelDocument(path)["activePageId"] == "page-1", "Native navigation-button wheel did not select the previous page");
            SendMessage(wheelTile.Handle, 0x020A, new IntPtr(-120 << 16), IntPtr.Zero); Pump();
            Call(panel, "ChangePage", 1); Check((string)PanelDocument(path)["activePageId"] == secondId, "Next page wrapped at the end");
            DeletePageWithResponse(false); Check(((JArray)PanelDocument(path)["pages"]).Count == 2, "Canceled deletion removed a page");
            DeletePageWithResponse(true); Check(((JArray)PanelDocument(path)["pages"]).Count == 1 && (string)PanelDocument(path)["activePageId"] == "page-1",
                "Confirmed deletion did not select the remaining page");
            Call(panel, "DeletePage"); Check(((JArray)PanelDocument(path)["pages"]).Count == 1, "Last page was removed");
            Call(panel, "AddPage"); Pump();
            var replacementId = (string)PanelDocument(path)["activePageId"];
            Check(replacementId != secondId, "Adding a page reused a deleted page ID");
            var replacementBytes = File.ReadAllBytes(path);
            Call(panel, "EditPageItem", secondId, 0, null);
            Check(errors.Count == 1 && replacementBytes.SequenceEqual(File.ReadAllBytes(path)), "A stale editor targeted the replacement page");
            Call(panel, "AddPage"); var thirdId = (string)PanelDocument(path)["activePageId"];
            Call(panel, "ChangePage", -1);
            document = PanelDocument(path); document["activePageId"] = thirdId; File.WriteAllText(path, document.ToString());
            DeletePageWithResponse(true);
            Check((string)PanelDocument(path)["activePageId"] == thirdId, "Deleting a different page changed a concurrently selected active page");
            DeletePageWithResponse(true);
            Call(panel, "AddPage"); Call(panel, "AddPage"); Call(panel, "ChangePage", -1);
            DeletePageWithResponse(true);
            Check((string)PanelDocument(path)["activePageId"] == "page-1", "Deleting a middle active page did not select its previous page");
            Call(panel, "ChangePage", 1); DeletePageWithResponse(true);
            errors.Clear();
            for (var i = 0; i < 12; i++) Call(panel, "AddPage");
            Check(((JArray)PanelDocument(path)["pages"]).Count == 13, "Adding pages imposed a fixed small page limit");
            pageNumbers = (System.Collections.IList)Field(panel, "_pageNumbers");
            Check(pageNumbers.Count <= 5, "Direct page strip grew beyond five tokens");
            ((Button)pageNumbers[0]).PerformClick(); Pump();
            Check((string)PanelDocument(path)["activePageId"] == "page-1", "Direct first-page selection failed");
            ((Button)pageNumbers[pageNumbers.Count - 1]).PerformClick(); Pump();
            Check((string)PanelDocument(path)["activePageId"] == (string)PanelDocument(path)["pages"][12]["id"],
                "Direct last-page selection failed");
            var navigation = new[] { (Control)Field(panel, "_previousPage") }
                .Concat(pageNumbers.Cast<Control>()).Concat(new[] { (Control)Field(panel, "_nextPage"),
                    (Control)Field(panel, "_addPage"), (Control)Field(panel, "_deletePage") }).ToArray();
            for (var n = 0; n < navigation.Length; n++)
                Check(panel.ClientRectangle.Contains(navigation[n].Bounds) &&
                    (n == 0 || navigation[n - 1].Right <= navigation[n].Left), "Page controls overlap or leave the panel");
            Check(Screen.FromControl(panel).WorkingArea.Contains(panel.Bounds), "Pagination controls broke screen-edge fitting");
            using (var bitmap = new Bitmap(panel.Width, panel.Height)) {
                panel.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                bitmap.Save(Path.Combine(output, "panel-pages.png"), ImageFormat.Png);
            }
            document = PanelDocument(path); ((JArray)document["pages"]).RemoveAt(12); document["activePageId"] = "page-1";
            File.WriteAllText(path, document.ToString()); var deletedPageBytes = File.ReadAllBytes(path);
            Call(panel, "HandleTileDrop", 1, new[] { folder });
            Check(errors.Count == 1 && deletedPageBytes.SequenceEqual(File.ReadAllBytes(path)), "A stale action recreated or edited a deleted page");
            File.WriteAllText(path, "{\"schemaVersion\":999,\"pages\":[]}"); var future = File.ReadAllBytes(path);
            Call(panel, "HandleTileDrop", 1, new[] { folder });
            Check(errors.Count == 2 && future.SequenceEqual(File.ReadAllBytes(path)), "A stale action overwrote a future schema");
        } finally {
            File.WriteAllBytes(path, original); Set(panel, "_configStamp", DateTime.MinValue);
            panel.GetType().GetProperty("NotifyError").SetValue(panel, null);
            Show();
        }
    }
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool GetUserObjectInformation(IntPtr handle, int index, System.Text.StringBuilder information, uint length, out uint needed);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, System.Text.StringBuilder text, int count);
    static object WindowDetails(IntPtr window)
    {
        var chain = new System.Collections.Generic.List<object>();
        var seen = new System.Collections.Generic.HashSet<IntPtr>();
        while (window != IntPtr.Zero && chain.Count < 12 && seen.Add(window)) {
            var name = new System.Text.StringBuilder(256); GetClassName(window, name, name.Capacity);
            var title = new System.Text.StringBuilder(512); GetWindowText(window, title, title.Capacity);
            uint pid; var thread = Native.GetWindowThreadProcessId(window, out pid);
            string processPath;
            try { using (var process = Process.GetProcessById((int)pid)) processPath = process.MainModule.FileName; }
            catch (Exception error) { processPath = error.GetType().Name + ": " + error.Message; }
            var parent = Native.GetParent(window); var owner = GetWindow(window, 4);
            chain.Add(new { handle = window.ToInt64(), windowClass = name.ToString(), title = title.ToString(),
                pid, thread, processPath, parent = parent.ToInt64(), owner = owner.ToInt64() });
            window = parent != IntPtr.Zero ? parent : owner;
        }
        return chain;
    }
    static string InputDesktopName()
    {
        var desktop = OpenInputDesktop(0, false, 1);
        if (desktop == IntPtr.Zero) return "OpenInputDesktop error " + Marshal.GetLastWin32Error();
        try {
            var name = new System.Text.StringBuilder(256); uint needed;
            return GetUserObjectInformation(desktop, 2, name, 512, out needed)
                ? name.ToString() : "GetUserObjectInformation error " + Marshal.GetLastWin32Error();
        } finally { CloseDesktop(desktop); }
    }
    static void NativeClick(Control control)
    {
        Check(Visible && control.Enabled && !control.IsDisposed, "Native click target is unavailable");
        // Layout cases leave the pointer over changing controls; leave the panel
        // first so the native tooltip receives mouse-leave before the next click.
        var away = Outside;
        Check(SetCursorPos(away.X, away.Y), "Could not clear previous native hover position");
        Pump(250);
        panel.Activate();
        var activationRequested = SetForegroundWindow(panel.Handle);
        control.Focus(); Pump(70);
        var center = control.PointToScreen(new Point(control.Width / 2, control.Height / 2));
        var cursorSet = SetCursorPos(center.X, center.Y); Pump(70);
        var cursor = Cursor.Position;
        var foreground = GetForegroundWindow();
        var hit = Native.WindowFromPoint(new Native.POINT { x = cursor.X, y = cursor.Y });
        var inputDesktop = InputDesktopName();
        File.AppendAllText(Path.Combine(output, "native-click-events.jsonl"), JsonConvert.SerializeObject(new {
            utc = DateTime.UtcNow.ToString("o"), target = control.Text, scale = selectedScalePercent,
            activationRequested, cursorSet, inputDesktop, center, cursor, panelBounds = panel.Bounds,
            panelVisible = Visible, containsFocus = panel.ContainsFocus, panelHandle = panel.Handle.ToInt64(),
            targetHandle = control.Handle.ToInt64(), foreground = foreground.ToInt64(), hit = hit.ToInt64(),
            hitWindowChain = WindowDetails(hit), targetWindowChain = WindowDetails(control.Handle)
        }) + Environment.NewLine);
        Check(foreground == panel.Handle, "Native click panel is not foreground; input desktop: " + inputDesktop);
        Check(cursorSet && cursor == center, "Native click cursor did not reach target; input desktop: " + inputDesktop);
        Check(hit == control.Handle, "Native click hit a different window; see native-click-events.jsonl");
        try { mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero); Pump(70); }
        finally { mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero); }
        Pump(150);
    }
    static void NavigationScreenshot(string name)
    {
        Pump(100);
        using (var bitmap = new Bitmap(panel.Width, panel.Height)) {
            using (var graphics = Graphics.FromImage(bitmap))
                graphics.CopyFromScreen(panel.Location, Point.Empty, bitmap.Size);
            bitmap.Save(Path.Combine(output, name + ".png"), ImageFormat.Png);
        }
    }
    static void DirectNavigationCases()
    {
        var path = Path.Combine(output, "profile", "panel-v1.json");
        var original = File.ReadAllBytes(path);
        var oldCursor = Cursor.Position;
        var errors = new System.Collections.Generic.List<string>();
        Action<int, int> seed = (count, current) => {
            var pages = new JArray(Enumerable.Range(1, count).Select(number => new JObject {
                ["id"] = "direct-" + number, ["name"] = "第 " + number + " 页",
                ["slots"] = new JArray(Enumerable.Range(0, 16).Select(_ => JValue.CreateNull())) }));
            File.WriteAllText(path, new JObject { ["schemaVersion"] = 2, ["activePageId"] = "direct-" + current,
                ["pages"] = pages }.ToString());
            Set(panel, "_configStamp", DateTime.MinValue); Show();
        };
        Func<int, Button> numbered = number => ((IEnumerable)Field(panel, "_pageNumbers"))
            .Cast<Control>().OfType<Button>().Single(button => button.Text == number.ToString());
        Action<int> verify = number => {
            Check((string)PanelDocument(path)["activePageId"] == "direct-" + number, "Numbered click did not persist page " + number);
            var buttons = ((IEnumerable)Field(panel, "_pageNumbers")).Cast<Control>().OfType<Button>().ToArray();
            Check(buttons.Count(button => (bool)Field(button, "CurrentPage")) == 1 &&
                (bool)Field(numbered(number), "CurrentPage"), "Current page highlight is incorrect");
            Check(Visible && uiError == null, "Numbered navigation closed the panel or raised a UI error");
        };
        try {
            selectedDefaultExpanded = false;
            panel.GetType().GetProperty("NotifyError").SetValue(panel, new Action<string>(errors.Add));
            seed(5, 3);
            foreach (var percent in new[] { 50, 75, 100, 125, 150, 200 }) {
                selectedScalePercent = percent; Call(panel, "RefreshAppearance"); Pump();
                var controls = new[] { (Control)Field(panel, "_previousPage") }
                    .Concat(((IEnumerable)Field(panel, "_pageNumbers")).Cast<Control>())
                    .Concat(new[] { (Control)Field(panel, "_nextPage"), (Control)Field(panel, "_addPage"),
                        (Control)Field(panel, "_deletePage") }).ToArray();
                for (var i = 0; i < controls.Length; i++)
                    Check(panel.ClientRectangle.Contains(controls[i].Bounds) &&
                        (i == 0 || controls[i - 1].Right <= controls[i].Left), "Navigation clipped at scale " + percent);
                NativeClick(numbered(5)); verify(5);
                Check(!((Button)Field(panel, "_nextPage")).Enabled, "Last-page arrow enabled");
                NativeClick(numbered(1)); verify(1);
                Check(!((Button)Field(panel, "_previousPage")).Enabled, "First-page arrow enabled");
                NativeClick(numbered(3)); verify(3);
                NavigationScreenshot("direct-pages-scale-" + percent);
                Checkpoint("direct-pages-scale-" + percent);
            }
            selectedScalePercent = 100; Call(panel, "RefreshAppearance"); Pump();
            foreach (var skin in new[] { "frost", "graphite", "navy", "cream", "celadon", "violet" }) {
                selectedSkin = skin; Call(panel, "RefreshAppearance"); Pump();
                verify(3); NavigationScreenshot("direct-pages-skin-" + skin);
            }
            selectedSkin = "frost"; Call(panel, "RefreshAppearance"); Pump();
            seed(100, 50);
            var visibleNumbers = ((IEnumerable)Field(panel, "_pageNumbers")).Cast<Control>().OfType<Button>().Select(b => b.Text);
            Check(string.Join(",", visibleNumbers) == "1,50,100", "Hundred-page strip lost its endpoints/current page");
            NavigationScreenshot("direct-pages-100");
            NativeClick(numbered(100)); verify(100);
            NativeClick(numbered(1)); verify(1);
            numbered(3).Focus(); Pump();
            keybd_event((byte)Keys.Space, 0, 0, UIntPtr.Zero); Pump(70);
            keybd_event((byte)Keys.Space, 0, 2, UIntPtr.Zero); Pump(); verify(3);
            numbered(100).Focus(); Pump();
            keybd_event((byte)Keys.Enter, 0, 0, UIntPtr.Zero); Pump(70);
            keybd_event((byte)Keys.Enter, 0, 2, UIntPtr.Zero); Pump(); verify(100);
            var unchanged = File.ReadAllBytes(path);
            Set(panel, "_editing", true); Call(panel, "SelectPage", "direct-1"); Set(panel, "_editing", false);
            Set(panel, "_dragging", true); Call(panel, "SelectPage", "direct-1"); Set(panel, "_dragging", false);
            Call(panel, "PublishInputState");
            Check(unchanged.SequenceEqual(File.ReadAllBytes(path)), "Numbered navigation bypassed editor/drag guard");
            NativeClick((Button)Field(panel, "_addPage"));
            Check(((JArray)PanelDocument(path)["pages"]).Count == 101, "Large add button did not create a page");
            Check((string)PanelDocument(path)["activePageId"] == (string)PanelDocument(path)["pages"][100]["id"],
                "Add button did not activate the new page");
            Call(panel, "SelectPage", "direct-100"); Pump();
            var concurrent = PanelDocument(path);
            ((JArray)concurrent["pages"]).RemoveAt(0);
            File.WriteAllText(path, concurrent.ToString());
            unchanged = File.ReadAllBytes(path);
            Call(panel, "SelectPage", "direct-1");
            Check(errors.Count == 1 && unchanged.SequenceEqual(File.ReadAllBytes(path)), "Stale page ID recreated a deleted page");
            Checkpoint("direct-pages-keyboard-100-pages-and-guards");
        } catch {
            NavigationScreenshot("direct-pages-failure");
            throw;
        } finally {
            keybd_event((byte)Keys.Space, 0, 2, UIntPtr.Zero); keybd_event((byte)Keys.Enter, 0, 2, UIntPtr.Zero);
            mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
            selectedSkin = "frost"; selectedScalePercent = 100; selectedDefaultExpanded = false;
            Set(panel, "_editing", false); Set(panel, "_dragging", false);
            File.WriteAllBytes(path, original); Set(panel, "_configStamp", DateTime.MinValue);
            panel.GetType().GetProperty("NotifyError").SetValue(panel, null); Show();
            Cursor.Position = oldCursor;
        }
    }
    static void Shortcut(Keys key)
    {
        keybd_event(0x11, 0, 0, UIntPtr.Zero);
        keybd_event((byte)key, 0, 0, UIntPtr.Zero);
        Pump(50);
        keybd_event((byte)key, 0, 2, UIntPtr.Zero);
        keybd_event(0x11, 0, 2, UIntPtr.Zero);
        Pump(80);
    }
    static void NativeDrag(int sourceIndex, int targetIndex, bool cancel, bool outside)
    {
        var tiles = (Button[])Field(panel, "_tiles");
        var from = tiles[sourceIndex].PointToScreen(new Point(tiles[sourceIndex].Width / 2, tiles[sourceIndex].Height / 2));
        var to = outside ? new Point(panel.Right + 30, panel.Top + 30)
            : tiles[targetIndex].PointToScreen(new Point(tiles[targetIndex].Width / 2, tiles[targetIndex].Height / 2));
        var previousCursor = Cursor.Position;
        bool observedDrag = false;
        Exception workerError = null;
        using (var timer = new System.Windows.Forms.Timer { Interval = 25 }) {
            timer.Tick += delegate {
                if (!(bool)Field(panel, "_dragging")) return;
                observedDrag = true;
                try {
                    Check(!tracker.PanelDismissalAllowed(), "Drag did not suspend popup dismissal");
                    var before = panel.Size;
                    Call(panel, "RefreshAppearance"); Call(panel, "ChangePage", 1);
                    Check(panel.Size == before, "Drag rebuilt the panel layout");
                } catch (Exception error) { uiError = error; }
            };
            var worker = new Thread(() => {
                try {
                    Thread.Sleep(60); SetCursorPos(from.X, from.Y); Thread.Sleep(60);
                    mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(100);
                    SetCursorPos(from.X + SystemInformation.DragSize.Width + 12, from.Y + 2); Thread.Sleep(150);
                    SetCursorPos(to.X, to.Y); Thread.Sleep(180);
                    if (cancel) { keybd_event(0x1B, 0, 0, UIntPtr.Zero); Thread.Sleep(80); keybd_event(0x1B, 0, 2, UIntPtr.Zero); }
                } catch (Exception error) { workerError = error; }
                finally { mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero); }
            });
            timer.Start(); worker.Start();
            var timeout = Stopwatch.StartNew();
            while (worker.IsAlive && timeout.ElapsedMilliseconds < 8000) Pump(20);
            Check(worker.Join(500), "Native mouse worker did not finish");
            timer.Stop(); Pump(150);
        }
        SetCursorPos(previousCursor.X, previousCursor.Y);
        if (workerError != null) throw workerError;
        Check(observedDrag, "Native mouse motion did not enter the production OLE drag loop");
        Check(Visible && !(bool)Field(panel, "_dragging"), "Drag ended by closing or leaving the panel stuck");
    }
    static void ConfirmTransfer(bool yes, Action action, Action beforeResponse = null)
    {
        bool answered = false;
        using (var timer = new System.Windows.Forms.Timer { Interval = 25 }) {
            timer.Tick += delegate {
                EnumThreadWindows(GetCurrentThreadId(), (window, unused) => {
                    var name = new System.Text.StringBuilder(80); GetClassName(window, name, name.Capacity);
                    if (name.ToString() != "#32770" || GetWindow(window, 4) != panel.Handle) return true;
                    timer.Stop(); answered = true;
                    if (beforeResponse != null) beforeResponse();
                    SendMessage(window, 0x111, (IntPtr)(yes ? 6 : 7), IntPtr.Zero);
                    return false;
                }, IntPtr.Zero);
            };
            timer.Start(); action();
        }
        Pump(); Check(answered, "Occupied paste did not request confirmation");
    }
    static JObject WithoutId(JToken item) { var result = (JObject)item.DeepClone(); result.Remove("id"); return result; }
    static void TransferCases()
    {
        var path = Path.Combine(output, "profile", "panel-v1.json");
        var originalBytes = File.ReadAllBytes(path);
        var errors = new System.Collections.Generic.List<string>();
        panel.GetType().GetProperty("NotifyError").SetValue(panel, new Action<string>(errors.Add));
        try {
            var profile = Path.Combine(output, "profile");
            var first = new JObject { ["id"] = "all-fields", ["label"] = "完整属性", ["type"] = "application",
                ["target"] = Path.Combine(profile, "must-not-launch.exe"), ["description"] = "Keep description",
                ["arguments"] = "--value \"含空格\"", ["workingDirectory"] = profile,
                ["runAsAdministrator"] = true, ["activateIfRunning"] = true, ["browser"] = Path.Combine(profile, "browser.exe") };
            var second = (JObject)first.DeepClone(); second["id"] = "second"; second["label"] = "Second";
            var slots = new JArray(Enumerable.Range(0, 16).Select(i => i == 0 ? (JToken)first : i == 1 ? second : JValue.CreateNull()));
            File.WriteAllText(path, new JObject { ["schemaVersion"] = 2, ["activePageId"] = "page-1",
                ["pages"] = new JArray(new JObject { ["id"] = "page-1", ["name"] = "First", ["slots"] = slots }) }.ToString());
            Set(panel, "_configStamp", DateTime.MinValue); Show();
            NativeDrag(0, 2, false, false);
            var document = PanelDocument(path);
            Check(document["pages"][0]["slots"][0].Type == JTokenType.Null && JToken.DeepEquals(first, document["pages"][0]["slots"][2]), "Native drag to empty slot lost fields");
            NativeDrag(2, 1, false, false); document = PanelDocument(path);
            Check(JToken.DeepEquals(first, document["pages"][0]["slots"][1]) && JToken.DeepEquals(second, document["pages"][0]["slots"][2]), "Native occupied drag did not swap complete items");
            var stable = File.ReadAllBytes(path);
            NativeDrag(1, 1, false, false); Check(stable.SequenceEqual(File.ReadAllBytes(path)), "Same-position native drag wrote data");
            NativeDrag(1, 0, false, true); Check(stable.SequenceEqual(File.ReadAllBytes(path)), "Dropping outside the panel wrote data");
            NativeDrag(1, 0, true, false); Check(stable.SequenceEqual(File.ReadAllBytes(path)), "Escape-canceled native drag wrote data");
            Check(errors.Count == 0 && Visible, "Finishing a native drag accidentally launched the item");
            var tiles = (Button[])Field(panel, "_tiles");
            tiles[1].Focus(); Shortcut(Keys.C);
            Check(Field(panel, "_clipboard") != null, "Native Ctrl+C did not copy the selected tile");
            Call(panel, "AddPage"); Pump(); tiles[0].Focus(); Shortcut(Keys.V);
            document = PanelDocument(path);
            Check(JToken.DeepEquals(WithoutId(first), WithoutId(document["pages"][1]["slots"][0])) &&
                (string)document["pages"][1]["slots"][0]["id"] != "all-fields", "Cross-page Ctrl+V lost attributes or reused an ID");
            var copyId = (string)document["pages"][1]["slots"][0]["id"];
            Show(); tiles[1].Focus(); Shortcut(Keys.V); document = PanelDocument(path);
            Check((string)document["pages"][1]["slots"][1]["id"] != copyId, "Clipboard did not survive closing or repeated paste reused an ID");
            tiles[0].Focus(); stable = File.ReadAllBytes(path); Shortcut(Keys.X);
            Check(stable.SequenceEqual(File.ReadAllBytes(path)) && (bool)Field(tiles[0], "CutPending"), "Cut must only mark the source before paste");
            using (var bitmap = new Bitmap(panel.Width, panel.Height)) { panel.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size)); bitmap.Save(Path.Combine(output, "panel-cut.png"), ImageFormat.Png); }
            Call(panel, "ChangePage", -1); Pump(); tiles[0].Focus(); Shortcut(Keys.V); document = PanelDocument(path);
            Check(document["pages"][1]["slots"][0].Type == JTokenType.Null && (string)document["pages"][0]["slots"][0]["id"] == copyId && Field(panel, "_clipboard") == null,
                "Cross-page cut did not commit atomically and clear the clipboard");
            tiles[0].Focus(); Shortcut(Keys.X); stable = File.ReadAllBytes(path); Shortcut(Keys.V);
            Check(stable.SequenceEqual(File.ReadAllBytes(path)) && Field(panel, "_clipboard") != null, "Cut-paste onto itself changed data or consumed the cut");
            Shortcut(Keys.C); tiles[2].Focus(); stable = File.ReadAllBytes(path);
            ConfirmTransfer(false, () => Shortcut(Keys.V)); Check(stable.SequenceEqual(File.ReadAllBytes(path)), "Canceled replacement wrote data");
            ConfirmTransfer(true, () => Shortcut(Keys.V)); document = PanelDocument(path);
            Check(JToken.DeepEquals(WithoutId(first), WithoutId(document["pages"][0]["slots"][2])), "Confirmed replacement lost fields");
            byte[] concurrent = null;
            ConfirmTransfer(true, () => Shortcut(Keys.V), () => {
                var changed = PanelDocument(path); changed["pages"][0]["slots"][2]["label"] = "Concurrent target edit";
                File.WriteAllText(path, changed.ToString()); concurrent = File.ReadAllBytes(path);
            });
            Check(errors.Count == 1 && concurrent.SequenceEqual(File.ReadAllBytes(path)), "Paste overwrote a target changed during confirmation");
            Show(); tiles[0].Focus(); Shortcut(Keys.X); tiles[3].Focus(); stable = File.ReadAllBytes(path);
            using (var locked = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)) Shortcut(Keys.V);
            Check(errors.Count == 2 && stable.SequenceEqual(File.ReadAllBytes(path)) && Field(panel, "_clipboard") != null, "Failed cut commit lost its source or clipboard");
            Shortcut(Keys.V); Check(Field(panel, "_clipboard") == null, "Cut retry did not succeed after releasing the file");
            var foreign = new DataObject(); foreign.SetData("CrossGestures.PanelItem.Move.v1", false, "foreign-instance");
            foreign.SetData(DataFormats.FileDrop, new[] { profile });
            var dragArgs = new DragEventArgs(foreign, 0, 0, 0, DragDropEffects.All, DragDropEffects.Copy);
            Call(panel, "TileDragEnter", tiles[0], dragArgs);
            Check(dragArgs.Effect == DragDropEffects.None, "Foreign internal payload fell through to external file import");
            Checkpoint("native-drag-and-clipboard");
        } finally {
            // Deliver cleanup releases outside the panel before restoring its items;
            // a delayed mouse-up over a restored tile is a real launch gesture.
            var away = Outside; SetCursorPos(away.X, away.Y);
            keybd_event(0x11, 0, 2, UIntPtr.Zero); mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
            Pump(120);
            Set(panel, "_clipboard", null); File.WriteAllBytes(path, originalBytes); Set(panel, "_configStamp", DateTime.MinValue);
            panel.GetType().GetProperty("NotifyError").SetValue(panel, null); Show();
        }
    }
    [STAThread] static int Main(string[] args)
    {
        if (args.Length != 2) return 2;
        output = Path.GetFullPath(args[1]); Directory.CreateDirectory(output);
        var previousForeground = GetForegroundWindow();
        try {
            SetProcessDPIAware(); Control.CheckForIllegalCrossThreadCalls = true;
            Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            Application.ThreadException += (sender, e) => uiError = e.Exception;
            var profile = Path.Combine(output, "profile"); Directory.CreateDirectory(profile);
            Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", profile);
            var names = new[] { "Antigravity", "ABCDEFGHIJKLMNOPQRST", "非常长的软件名称 LongApplicationWithoutSpacesAndWithMoreCharacters" };
            var items = Enumerable.Range(0, 16).Select(index => index < names.Length
                ? new { id = "test-" + index, label = names[index], type = "folder", target = profile,
                    description = index == 2 ? "Fixture description" : null } : null).ToArray();
            File.WriteAllText(Path.Combine(profile, "panel-v1.json"), JsonConvert.SerializeObject(new { schemaVersion = 1, slots = items }));
            var app = Assembly.LoadFrom(Path.GetFullPath(args[0]));
            using (panel = (Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.QuickPanelForm"),
                new object[] { new Func<string>(() => selectedSkin), new Func<int>(() => selectedScalePercent),
                    new Func<bool>(() => selectedDefaultExpanded) }))
            using (tracker = new Win32MousePathTracker2 { TriggerButton = 0 }) {
                var context = new WindowsFormsSynchronizationContext();
                app.GetType("WGestures.App.Program").GetMethod("ConnectPanelDismissal", BindingFlags.Static | BindingFlags.NonPublic)
                    .Invoke(null, new object[] { tracker, panel, context });
                Call(panel, "Prime", Screen.PrimaryScreen.WorkingArea.Location);
                DismissalCases(); Checkpoint("dismissal");
                MenuAndEditorCases(); Checkpoint("menu-editor-middle-toggle");
                LayoutCases(); Checkpoint("layout-and-config-preservation");
                PanelDefaultStateCases(); Checkpoint("panel-default-state");
                PanelScaleCases(); Checkpoint("independent-panel-scale");
                PageCases(); Checkpoint("multiple-panel-pages");
                DirectNavigationCases(); Checkpoint("direct-page-navigation");
                TransferCases(); Checkpoint("panel-item-transfer");
                Call(panel, "ClosePanel"); Pump(); Check(uiError == null, "Unhandled UI error");
            }
            var result = JsonConvert.SerializeObject(new { passed = true, checks, nativeForms = true,
                hookCallbacks = "worker-thread fixtures; native mouse/keyboard input for direct pages and transfer", screenshots = Directory.GetFiles(output, "*.png").Length, completedGroups });
            File.WriteAllText(Path.Combine(output, "result.json"), result); Console.WriteLine(result); return 0;
        } catch (Exception error) {
            File.WriteAllText(Path.Combine(output, "result.json"), JsonConvert.SerializeObject(
                new { passed = false, checks, completedGroups, error = error.ToString() }, Formatting.Indented));
            File.WriteAllText(Path.Combine(output, "failure.txt"), error.ToString()); Console.Error.WriteLine(error); return 1;
        } finally { if (previousForeground != IntPtr.Zero) SetForegroundWindow(previousForeground); }
    }
}
