using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using WGestures.Common.OsSpecific.Windows;
using WGestures.Core;
using WGestures.Core.Impl.Windows;

// Uses physical-key hook fixtures for recognition (SendInput is intentionally
// rejected by production), then real injected input and real WinForms controls
// to check native key/clipboard/mouse pass-through with the hook installed.
internal static class WindowsCtrlPanelSmoke
{
    const BindingFlags Members = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    static int checks, requests;
    static uint time = 1000;
    static readonly HashSet<Keys> fixtureHeld = new HashSet<Keys>();
    static Form panel;
    static Win32MousePathTracker2 tracker;
    static string output;
    static Exception uiError;
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr extra);
    [DllImport("user32.dll")] static extern IntPtr GetKeyboardLayout(uint thread);
    [DllImport("imm32.dll")] static extern IntPtr ImmGetContext(IntPtr window);
    [DllImport("imm32.dll")] static extern bool ImmReleaseContext(IntPtr window, IntPtr context);
    [DllImport("imm32.dll")] static extern bool ImmGetOpenStatus(IntPtr context);
    [DllImport("imm32.dll")] static extern bool ImmGetConversionStatus(IntPtr context,out int conversion,out int sentence);
    sealed class NativeInputTextBox:TextBox
    {
        public bool TraceKeyboard;
        public readonly List<object> NativeMessages=new List<object>();
        protected override void WndProc(ref Message m)
        {
            if(TraceKeyboard&&((m.Msg>=0x100&&m.Msg<=0x109)||(m.Msg>=0x10d&&m.Msg<=0x10f)||(m.Msg>=0x281&&m.Msg<=0x291)))
                NativeMessages.Add(new {message="0x"+m.Msg.ToString("x"),wParam=m.WParam.ToInt64(),lParam=m.LParam.ToInt64()});
            base.WndProc(ref m);
        }
    }
    static object ImeState(TextBox text)
    {
        var context=ImmGetContext(text.Handle); int conversion=0,sentence=0;
        try {
            bool status=context!=IntPtr.Zero&&ImmGetConversionStatus(context,out conversion,out sentence);
            return new {mode=text.ImeMode.ToString(),keyboardLayout=GetKeyboardLayout(0).ToInt64().ToString("x"),
                contextAssociated=context!=IntPtr.Zero,open=context!=IntPtr.Zero&&ImmGetOpenStatus(context),
                conversionAvailable=status,conversion,sentence};
        } finally { if(context!=IntPtr.Zero)ImmReleaseContext(text.Handle,context); }
    }
    static object Field(object obj, string name) { return obj.GetType().GetField(name, Members).GetValue(obj); }
    static void Set(object obj, string name, object value) { obj.GetType().GetField(name, Members).SetValue(obj, value); }
    static object Call(object obj, string name, params object[] args)
    {
        try { return obj.GetType().GetMethod(name, Members).Invoke(obj, args); }
        catch (TargetInvocationException e) { throw e.InnerException; }
    }
    static void Check(bool value, string message) { checks++; if (!value) throw new InvalidOperationException(message); }
    static void Pump(int ms = 80)
    {
        var timer = Stopwatch.StartNew();
        do { Application.DoEvents(); Thread.Sleep(2); } while (timer.ElapsedMilliseconds < ms);
        if (uiError != null) throw new InvalidOperationException("UI failure", uiError);
    }
    static void Worker(Action action)
    {
        Exception error = null;
        var worker = new Thread(() => { try { action(); } catch (Exception e) { error = e; } });
        worker.Start(); worker.Join(); if (error != null) throw error;
    }
    static void Key(Keys key, bool down, uint elapsed = 30, uint flags = 0, bool tagged = false, bool pump = true)
    {
        time += elapsed;
        Worker(() => {
            var type = typeof(Win32MousePathTracker2).Assembly.GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook").GetNestedType("KeyboardHookEventArgs");
            var data = new Native.KBDLLHOOKSTRUCT { vkCode = (uint)key, time = time, flags = flags, dwExtraInfo = new UIntPtr(tagged ? 19900620U : 0U) };
            var ev = Activator.CreateInstance(type, down ? KeyboardEventType.KeyDown : KeyboardEventType.KeyUp, key, IntPtr.Zero, data);
            // WH_KEYBOARD_LL runs before the current transition updates asynchronous
            // key state. Keep the fixture's hardware snapshot independent of what
            // the tracker has observed (a release callback can be missed).
            var reader = tracker.GetType().GetField("CtrlAsyncKeyState", Members);
            var previous = reader == null ? null : reader.GetValue(tracker);
            try {
                if (reader != null)
                    reader.SetValue(tracker, new Func<Keys, short>(k =>
                        fixtureHeld.Contains(k) ? short.MinValue : (short)0));
                Call(tracker, "KeyboardHookProc", ev);
            } finally {
                if (reader != null) reader.SetValue(tracker, previous);
            }
            if (down) fixtureHeld.Add(key); else fixtureHeld.Remove(key);
            Check(!(bool)Field(ev, "Handled"), "Ctrl observation swallowed " + key + (down ? " down" : " up"));
        });
        if (pump) Pump();
    }
    static void Tap(Keys key = Keys.LControlKey) { Key(key, true); Key(key, false); }
    static void Mouse(MouseMsg message, int x = 500, int y = 400, bool consumed = false)
    {
        Worker(() => {
            var type = typeof(Win32MousePathTracker2).Assembly.GetType("WGestures.Core.Impl.Windows.MouseKeyboardHook").GetNestedType("MouseHookEventArgs");
            var data = new Native.MSLLHOOKSTRUCT { mouseData = 120U << 16 };
            var memory = Marshal.AllocHGlobal(Marshal.SizeOf(data));
            try {
                Marshal.StructureToPtr(data, memory, false);
                var ev = Activator.CreateInstance(type, message, x, y, IntPtr.Zero, memory);
                Call(tracker, "MouseHookProc", ev);
                Check((bool)type.GetProperty("Handled").GetValue(ev) == consumed,
                    "Unexpected handling of " + message);
            } finally { Marshal.FreeHGlobal(memory); }
        });
        Pump();
    }
    static void Closed() { Call(panel, "ClosePanel"); Pump(); Check(!panel.Visible, "Panel failed to close"); }
    static void InputBoundaryCases()
    {
        int before = requests;
        Closed();
        Key(Keys.A, true);
        fixtureHeld.Remove(Keys.A); // Windows released A without delivering its callback.
        Tap(Keys.LControlKey);
        Check(requests == ++before && panel.Visible, "Lost key-up blocked the next left Ctrl tap");
        Key(Keys.RControlKey, true);
        fixtureHeld.Remove(Keys.RControlKey); // The same Ctrl can also have a stale down.
        Tap(Keys.RControlKey);
        Check(requests == ++before && !panel.Visible, "Lost right Ctrl up blocked the next right Ctrl tap");
        foreach (var held in new[] { Keys.LShiftKey, Keys.LButton, Keys.LControlKey }) {
            // Already held before observing input, including Ctrl's first repeat.
            fixtureHeld.Add(held);
            Tap(Keys.LControlKey);
            fixtureHeld.Remove(held);
            Check(requests == before && !panel.Visible, "Ctrl toggled with held input: " + held);
        }
        Key(Keys.RControlKey, true, flags:0x10);
        Key(Keys.RControlKey, false, flags:0x10);
        Check(requests == before && !panel.Visible, "Injected Ctrl recovered as a hardware tap");
        uint previousTime = time;
        try {
            foreach (var start in new uint[] { 1234567, 0xffffffd0 }) {
                foreach (uint duration in new uint[] { 100, 400, 401 }) {
                    time = start;
                    Key(Keys.LControlKey, true, 0);
                    Key(Keys.LControlKey, false, duration);
                    if (duration <= 400) before++;
                    Check(requests == before, "Wrong Ctrl result at " + start + " + " + duration);
                }
            }
        } finally { time = previousTime; }
        Closed();

        int toggles = 0;
        Action<Point> count = point => toggles++;
        tracker.MiddlePanelRequested += count;
        tracker.MiddlePanelEnabled = true;
        try {
            // One toggle on press. A drag must undo it exactly once, including
            // when the release is the first delivered position beyond DragSize.
            int dx = Math.Max(80, SystemInformation.DragSize.Width);
            int dy = Math.Max(30, SystemInformation.DragSize.Height);
            Mouse(MouseMsg.WM_MBUTTONDOWN, consumed:true);
            Mouse(MouseMsg.WM_MBUTTONUP, consumed:true);
            Check(toggles == 1, "Stationary middle click did not toggle exactly once");
            Mouse(MouseMsg.WM_MBUTTONDOWN, consumed:true);
            Mouse(MouseMsg.WM_MOUSEMOVE, 500 + dx, 400 + dy);
            Mouse(MouseMsg.WM_MOUSEMOVE, 500, 400);
            Mouse(MouseMsg.WM_MBUTTONUP, consumed:true);
            Check(toggles == 3, "Middle drag returning to start did not undo exactly once");
            Mouse(MouseMsg.WM_MBUTTONDOWN, consumed:true);
            Mouse(MouseMsg.WM_MOUSEMOVE, 500 + dx, 400 + dy);
            Mouse(MouseMsg.WM_MBUTTONUP, 500 + dx, 400 + dy, true);
            Check(toggles == 5, "Middle drag reverted twice");
            Mouse(MouseMsg.WM_MBUTTONDOWN, consumed:true);
            Mouse(MouseMsg.WM_MBUTTONUP, 500 + dx, 400 + dy, true);
            Check(toggles == 7, "Distant middle release without an intervening move left the press toggle active");
        } finally {
            tracker.MiddlePanelRequested -= count;
            tracker.MiddlePanelEnabled = false;
        }
    }
    static void RecognitionCases()
    {
        Closed(); requests = 0;
        Key(Keys.LControlKey, true); Check(!panel.Visible && requests == 0, "Panel opened on Ctrl press");
        Key(Keys.LControlKey, false, pump:false); Check(!panel.Visible && requests == 1, "Hook must post, not touch the UI");
        Pump(); Check(panel.Visible, "Ctrl tap did not open the native panel");
        Tap(); Check(!panel.Visible && requests == 2, "Second Ctrl tap did not close the panel");
        Tap(Keys.RControlKey); Check(panel.Visible && requests == 3, "Right Ctrl did not open the panel");
        Tap(Keys.RControlKey); Check(!panel.Visible && requests == 4, "Right Ctrl did not close the panel");
        int before = requests;
        foreach (var chord in new[] { Keys.C, Keys.V, Keys.ShiftKey, Keys.RMenu, Keys.A, Keys.LWin }) {
            Key(Keys.LControlKey,true); Key(chord,true); Key(chord,false); Key(Keys.LControlKey,false);
            Check(requests == before && !panel.Visible, "Ctrl chord opened a panel: " + chord);
        }
        Key(Keys.A,true); Tap(); Key(Keys.A,false);
        Check(requests == before, "A held before Ctrl was treated as a tap");
        Key(Keys.LControlKey,true); Key(Keys.RControlKey,true); Key(Keys.LControlKey,false); Key(Keys.RControlKey,false);
        Check(requests == before, "Both Ctrl keys were treated as a tap");
        Key(Keys.LControlKey,true); Key(Keys.LControlKey,true); Key(Keys.LControlKey,false);
        Check(requests == before, "Ctrl repeat opened a panel");
        Key(Keys.LControlKey,true); Key(Keys.LControlKey,false,401);
        Check(requests == before, "Long Ctrl hold opened a panel");
        Key(Keys.LControlKey,false);
        Check(requests == before, "Unmatched Ctrl release opened a panel");
        foreach (var flag in new[] { 0x10U, 0x12U }) {
            Key(Keys.LControlKey,true,flags:flag); Key(Keys.LControlKey,false,flags:flag);
            Check(requests == before, "Injected Ctrl opened a panel");
        }
        Key(Keys.LControlKey,true,tagged:true); Key(Keys.LControlKey,false,tagged:true);
        Check(requests == before, "Own injected Ctrl opened a panel");
        foreach (var message in new[] { MouseMsg.WM_LBUTTONDOWN, MouseMsg.WM_LBUTTONUP, MouseMsg.WM_RBUTTONDOWN, MouseMsg.WM_RBUTTONUP, MouseMsg.WM_MOUSEWHEEL, (MouseMsg)0x020E }) {
            Key(Keys.LControlKey,true); Mouse(message); Key(Keys.LControlKey,false);
            Check(requests == before, "Ctrl + mouse input opened a panel: " + message);
        }
        Key(Keys.LControlKey,true); tracker.CtrlPanelEnabled = false; tracker.CtrlPanelEnabled = true; Key(Keys.LControlKey,false);
        Check(requests == before, "Preference change retained a tap candidate");
        Key(Keys.LControlKey,true); Call(tracker,"OnPauseResume",true); Call(tracker,"OnPauseResume",false); Key(Keys.LControlKey,false);
        Check(requests == before, "Pause retained a tap candidate");
        tracker.CtrlPanelEnabled = false; Tap(); tracker.CtrlPanelEnabled = true;
        Check(requests == before, "Disabled Ctrl entry opened a panel");
        Call(tracker,"OnPauseResume",true); Tap(); Call(tracker,"OnPauseResume",false);
        Check(requests == before, "Paused tracker opened a panel");
        Key(Keys.LControlKey,true); Key(Keys.LControlKey,false,pump:false); tracker.CtrlPanelEnabled=false; Pump();
        Check(!panel.Visible, "Queued Ctrl request ignored a disabled setting"); tracker.CtrlPanelEnabled=true;
        foreach (var guard in new[] { "_editing", "_dragging", "_menuActionPending" }) {
            Set(panel,guard,true); Call(panel,"PublishInputState"); int count=requests; Tap();
            Check(!panel.Visible && requests==count,"Ctrl interrupted " + guard);
            Set(panel,guard,false); Call(panel,"PublishInputState");
        }
        Tap();
        var tile=((Button[])Field(panel,"_tiles"))[0];
        Call(panel,"ShowItemMenu",tile,0,null); Pump();
        var menu=(ContextMenuStrip)panel.GetType().GetProperty("ActiveItemMenu",Members).GetValue(panel);
        int menuBefore=requests; Tap();
        Check(menu.Visible && panel.Visible && requests==menuBefore,"Ctrl interrupted the open menu");
        menu.Close(); Pump(); Closed();
        Tap(); Check(panel.Visible,"Ctrl stopped working after guarded operations");
        using(var image=new Bitmap(panel.Width,panel.Height)) { panel.DrawToBitmap(image,new Rectangle(Point.Empty,image.Size)); image.Save(Path.Combine(output,"ctrl-open-panel.png"),ImageFormat.Png); }
        Tap(); Check(!panel.Visible,"Ctrl stopped closing after guarded operations");
    }
    static void Inject(Keys key, bool down) { keybd_event((byte)key,0,(down?0U:2U) | (key==Keys.RControlKey?1U:0U),UIntPtr.Zero); Pump(40); }
    static void QueueTap(Keys key = Keys.LControlKey)
    { Key(key,true,pump:false); Key(key,false,pump:false); }
    static void Session(SessionSwitchReason reason)
    { Worker(()=>Call(tracker,"OnCtrlSessionSwitch",null,new SessionSwitchEventArgs(reason))); }
    static void Power(PowerModes mode)
    { Worker(()=>Call(tracker,"OnCtrlPowerModeChanged",null,new PowerModeChangedEventArgs(mode))); }
    static void BoundaryCases()
    {
        Closed();
        int before=requests;
        var states=new List<bool>();
        var visibility=panel.GetType().GetEvent("PanelVisibilityChanged");
        Action<bool> changed=visible=>states.Add(visible);
        visibility.AddEventHandler(panel,changed);
        try {
            QueueTap(); QueueTap(Keys.RControlKey);
            Check(requests==before+2 && !panel.Visible,"Queued taps were not independent requests");
            Pump();
            Check(!panel.Visible && states.SequenceEqual(new[]{true,false}),"Queued taps lost open/close parity");
        } finally { visibility.RemoveEventHandler(panel,changed); }
        QueueTap(); int generation=tracker.CtrlPanelGeneration;
        tracker.CtrlPanelEnabled=false; tracker.CtrlPanelEnabled=true;
        Check(tracker.CtrlPanelGeneration!=generation,"Preference cycle did not invalidate queued requests");
        Pump(); Check(!panel.Visible,"Completed tap crossed an off/on cycle");
        QueueTap(); generation=tracker.CtrlPanelGeneration;
        tracker.Paused=true; tracker.Paused=false;
        Call(tracker,"OnPauseResume",true); Call(tracker,"OnPauseResume",false);
        Check(tracker.CtrlPanelGeneration!=generation,"Pause cycle did not invalidate queued requests");
        Pump(); Check(!panel.Visible,"Completed tap crossed a pause/resume cycle");
        foreach(var pair in new[]{
            new[]{SessionSwitchReason.SessionLock,SessionSwitchReason.SessionUnlock},
            new[]{SessionSwitchReason.ConsoleDisconnect,SessionSwitchReason.ConsoleConnect},
            new[]{SessionSwitchReason.RemoteDisconnect,SessionSwitchReason.RemoteConnect},
            new[]{SessionSwitchReason.SessionLogoff,SessionSwitchReason.SessionLogon}}) {
            Key(Keys.LControlKey,true,pump:false); before=requests;
            Session(pair[0]); Session(pair[1]); Key(Keys.LControlKey,false);
            Check(requests==before,"Held Ctrl crossed session boundary "+pair[0]);
            QueueTap(); Session(pair[0]); Session(pair[1]); Pump();
            Check(!panel.Visible,"Completed Ctrl crossed session boundary "+pair[0]);
            Session(pair[0]); before=requests; Tap();
            Check(requests==before&&!panel.Visible,"Session boundary allowed Ctrl "+pair[0]);
            Session(pair[1]); Tap(); Check(panel.Visible,"Fresh Ctrl failed after "+pair[1]);
            Tap(); Check(!panel.Visible,"Fresh closing Ctrl failed after "+pair[1]);
        }
        Session(SessionSwitchReason.SessionLock); Session(SessionSwitchReason.RemoteDisconnect);
        Session(SessionSwitchReason.RemoteConnect); before=requests; Tap();
        Check(requests==before&&!tracker.CtrlPanelInputActive,"Reconnect incorrectly unlocked Ctrl input");
        Session(SessionSwitchReason.SessionUnlock);
        Key(Keys.LControlKey,true,pump:false); before=requests;
        Power(PowerModes.Suspend); Power(PowerModes.Resume); Key(Keys.LControlKey,false);
        Check(requests==before,"Held Ctrl crossed suspend/resume");
        QueueTap(); Power(PowerModes.Suspend); Power(PowerModes.Resume); Pump();
        Check(!panel.Visible,"Completed Ctrl crossed suspend/resume");
        Power(PowerModes.Suspend); before=requests; Tap();
        Check(requests==before&&!panel.Visible,"Suspended tracker accepted Ctrl");
        Power(PowerModes.Resume); Tap(); Check(panel.Visible,"Fresh Ctrl failed after resume");
        Tap(); Check(!panel.Visible,"Fresh closing Ctrl failed after resume");
        foreach(var guard in new[]{"_editing","_dragging","_menuActionPending"}) {
            QueueTap(); Set(panel,guard,true); Call(panel,"PublishInputState"); Pump();
            Check(!panel.Visible,"Queued Ctrl interrupted "+guard);
            Set(panel,guard,false); Call(panel,"PublishInputState");
        }
        Tap(); QueueTap();
        var tile=((Button[])Field(panel,"_tiles"))[0];
        Call(panel,"ShowItemMenu",tile,0,null); Pump();
        var menu=(ContextMenuStrip)panel.GetType().GetProperty("ActiveItemMenu",Members).GetValue(panel);
        Check(panel.Visible&&menu.Visible,"Queued Ctrl interrupted native menu");
        menu.Close(); Pump(); Closed();
    }
    static void StopBoundaryCase()
    {
        Closed(); QueueTap(); int generation=tracker.CtrlPanelGeneration;
        tracker.Stop(); Pump();
        Check(!panel.Visible && tracker.CtrlPanelGeneration!=generation && !tracker.CtrlPanelInputActive,
            "Stopping retained a queued Ctrl request");
        int before=requests; Tap(); Check(requests==before,"Stopping tracker accepted Ctrl");
    }
    static void Chord(Keys key) { Inject(Keys.LControlKey,true); Inject(key,true); Inject(key,false); Inject(Keys.LControlKey,false); Pump(); }
    static void NativePassThroughCases()
    {
        Closed(); int before=requests;
        using(var target=new Form { Text="CrossGestures Ctrl passthrough fixture", Size=new Size(440,240), StartPosition=FormStartPosition.CenterScreen })
        using(var text=new NativeInputTextBox { Multiline=true, Dock=DockStyle.Fill, Text="CrossGestures clipboard fixture" }) {
            int downs=0,ups=0,clicks=0,wheels=0,letterDowns=0,letterUps=0;
            var characters=new List<char>();
            var evidence=new List<object>();
            var managedKeys=new List<object>();
            text.KeyDown+=(s,e)=>{if(e.KeyCode==Keys.ControlKey||e.KeyCode==Keys.LControlKey||e.KeyCode==Keys.RControlKey)downs++;if(e.KeyCode==Keys.A)letterDowns++;managedKeys.Add(new {type="down",key=e.KeyCode.ToString(),code=(int)e.KeyCode});};
            text.KeyUp+=(s,e)=>{if(e.KeyCode==Keys.ControlKey||e.KeyCode==Keys.LControlKey||e.KeyCode==Keys.RControlKey)ups++;if(e.KeyCode==Keys.A)letterUps++;managedKeys.Add(new {type="up",key=e.KeyCode.ToString(),code=(int)e.KeyCode});};
            text.KeyPress+=(s,e)=>characters.Add(e.KeyChar);
            text.MouseDown+=(s,e)=>{if((Control.ModifierKeys&Keys.Control)!=0)clicks++;};
            text.MouseWheel+=(s,e)=>{if((Control.ModifierKeys&Keys.Control)!=0)wheels++;};
            target.Controls.Add(text); target.Show(); target.Activate(); SetForegroundWindow(target.Handle); text.Focus(); Pump();
            var imeEvidence=new List<object>();
            Action<string> diagnose=phase=>{
                text.Text="CrossGestures clipboard fixture";text.Select(text.TextLength,0);
                characters.Clear();managedKeys.Clear();text.NativeMessages.Clear();
                var prior=ImeState(text);text.TraceKeyboard=true;
                Inject(Keys.A,true);Inject(Keys.LControlKey,true);Inject(Keys.LControlKey,false);Inject(Keys.A,false);
                text.TraceKeyboard=false;
                imeEvidence.Add(new {phase,imeBefore=prior,imeAfter=ImeState(text),text=text.Text,focused=text.Focused,
                    keyPressCharacters=new string(characters.ToArray()),managedKeys=managedKeys.ToArray(),nativeMessages=text.NativeMessages.ToArray()});
                File.WriteAllText(Path.Combine(output,"ime-diagnostic.json"),JsonConvert.SerializeObject(imeEvidence,Formatting.Indented));
                // Cancel this diagnostic's uncommitted IME composition before
                // repeating the identical sequence with the other hook state.
                Inject(Keys.Escape,true);Inject(Keys.Escape,false);
            };
            diagnose("current-ime-hook-uninstalled");
            Call(Field(tracker,"_mouseKbdHook"),"Install"); Pump(200);
            try {
                diagnose("current-ime-hook-installed");
                // The following assertions test literal character delivery.
                // Disable IME only on this isolated test control, so a Chinese
                // composition cannot legitimately consume A before WM_CHAR.
                text.ImeMode=ImeMode.Disable;Pump();
                text.Text="CrossGestures clipboard fixture";text.Select(text.TextLength,0);
                Check(text.ImeMode==ImeMode.Disable,"Literal-text fixture did not disable IME");
                downs=ups=letterDowns=letterUps=0;characters.Clear();managedKeys.Clear();
                Check(text.Focused,"Native target was not focused");
                text.SelectAll(); Chord(Keys.C);
                Check(Clipboard.ContainsText()&&Clipboard.GetText()==text.Text,"Ctrl+C did not reach the focused native control");
                text.Clear(); Chord(Keys.V);
                Check(text.Text=="CrossGestures clipboard fixture","Ctrl+V did not reach the focused native control");
                Inject(Keys.LControlKey,true); Inject(Keys.LControlKey,false);
                Inject(Keys.RControlKey,true); Inject(Keys.RControlKey,false);
                Check(requests==before&&!panel.Visible,"Synthetic keyboard input triggered a Ctrl panel request");
                var point=text.PointToScreen(new Point(80,60)); SetCursorPos(point.X,point.Y); Pump();
                Inject(Keys.LControlKey,true); mouse_event(2,0,0,0,UIntPtr.Zero); Pump(); mouse_event(4,0,0,0,UIntPtr.Zero); Pump();
                mouse_event(0x0800,0,0,120,UIntPtr.Zero); Pump(); Inject(Keys.LControlKey,false);
                Check(clicks>0 && wheels>0,"Ctrl+mouse click/wheel did not reach target");
                Action<string> letterBeforeCtrl=phase=>{
                    string original=text.Text; int start=text.SelectionStart, length=text.SelectionLength;
                    bool focused=text.Focused; int charsBefore=characters.Count, downsBefore=letterDowns, upsBefore=letterUps;
                    managedKeys.Clear();text.NativeMessages.Clear();text.TraceKeyboard=true;
                    Inject(Keys.A,true); Inject(Keys.LControlKey,true); Inject(Keys.LControlKey,false); Inject(Keys.A,false);
                    text.TraceKeyboard=false;
                    var received=characters.Skip(charsBefore).ToArray();
                    evidence.Add(new {phase,before=new {text=original,selectionStart=start,selectionLength=length,focused},
                        after=new {text=text.Text,selectionStart=text.SelectionStart,selectionLength=text.SelectionLength,focused=text.Focused},
                        ime=ImeState(text),keyPressCharacters=new string(received),letterDowns=letterDowns-downsBefore,letterUps=letterUps-upsBefore,
                        managedKeys=managedKeys.ToArray(),nativeMessages=text.NativeMessages.ToArray()});
                    File.WriteAllText(Path.Combine(output,"native-input-evidence.json"),JsonConvert.SerializeObject(evidence,Formatting.Indented));
                    Check(focused&&text.Focused,"Native target lost focus during A-before-Ctrl");
                    Check(letterDowns-downsBefore==1&&letterUps-upsBefore==1,"A down/up did not reach the native target");
                    Check(received.Length==1&&(received[0]=='a'||received[0]=='A'),"A KeyPress did not reach the native target");
                    Check(text.Text==original.Remove(start,length).Insert(start,new string(received)),"A before Ctrl did not replace the target selection exactly");
                };
                // Ctrl+click may select a word/paragraph in the native edit control.
                // First verify that exact edit, then retain the original append
                // assertion with its necessary no-selection precondition.
                letterBeforeCtrl("after-ctrl-mouse");
                text.Select(text.TextLength,0);
                Check(text.SelectionStart==text.TextLength&&text.SelectionLength==0,"Append fixture retained a selection");
                int beforeLetter=text.Text.Length;
                letterBeforeCtrl("empty-selection-at-end");
                Check(text.Text.Length==beforeLetter+1,"A pressed before Ctrl did not reach the native target");
                Check(requests==before&&!panel.Visible,"Native combinations unexpectedly opened panel");
                Check(downs==ups && downs>=6,"Ctrl presses/releases were not balanced at target");
                Check((Native.GetAsyncKeyState(Keys.LControlKey)&0x8000)==0 && (Native.GetAsyncKeyState(Keys.RControlKey)&0x8000)==0,
                    "Native Ctrl remained pressed");
            } finally { Call(Field(tracker,"_mouseKbdHook"),"Uninstall"); }
        }
    }
    static int manualControl;
    static readonly List<object> manualStates = new List<object>();
    static string Sha256(byte[] bytes)
    { using(var hash=SHA256.Create())return BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-","").ToLowerInvariant(); }
    static bool ReuseHardwareEvidence(string appPath)
    {
        string directory=Path.GetDirectoryName(Path.GetFullPath(appPath));
        string receiptPath=Path.Combine(directory,"hardware-evidence-receipt.json");
        if(!File.Exists(receiptPath))return false;
        var receipt=JObject.Parse(File.ReadAllText(receiptPath));
        Check((int?)receipt["schemaVersion"]==1,"Unsupported hardware evidence receipt");
        string runId=(string)receipt["runId"], reportJson=(string)receipt["reportJson"];
        Check(!String.IsNullOrWhiteSpace(runId)&&!String.IsNullOrWhiteSpace(reportJson),"Hardware evidence receipt is incomplete");
        Check(Sha256(Encoding.UTF8.GetBytes(reportJson))==(string)receipt["reportSha256"],"Hardware evidence report checksum mismatch");
        var report=JObject.Parse(reportJson);
        Check((bool?)report["passed"]==true&&(bool?)report["nativeHardwareCtrl"]==true&&
            (string)report["mode"]=="manual-hardware"&&(int?)report["checks"]>=14,"Receipt is not a successful real hardware run");
        var states=(JArray)report["states"];
        Check(states!=null&&states.Count==4,"Hardware evidence must contain all four physical taps");
        for(int i=0;i<4;i++)
            Check((int?)states[i]["step"]==i+1&&(string)states[i]["key"]==(i<2?"LControlKey":"RControlKey")&&
                (bool?)states[i]["panelVisible"]==(i%2==0)&&(bool?)states[i]["physical"]==true,"Hardware evidence tap mismatch");
        var files=receipt["productionFiles"] as JObject;
        Check(files!=null,"Hardware evidence has no production binary manifest");
        foreach(string required in new[]{"WGestures.exe","WGestures.Core.dll","WGestures.Common.dll","WindowsInput.dll"})
            Check(files[required]!=null,"Hardware evidence omits "+required);
        foreach(var file in files.Properties()) {
            string path=Path.GetFullPath(Path.Combine(directory,file.Name));
            Check(path.StartsWith(directory+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)&&
                File.Exists(path)&&Sha256(File.ReadAllBytes(path))==(string)file.Value,
                "Production changed since physical Ctrl verification: "+file.Name);
        }
        File.WriteAllText(Path.Combine(output,"result.json"),JsonConvert.SerializeObject(new {passed=true,checks,
            mode="verified-hardware-evidence-reuse",nativeHardwareCtrl=false,hardwareInputPerformedThisRun=false,
            originalRunId=runId,originalReportSha256=(string)receipt["reportSha256"],originalChecks=(int)report["checks"],
            originalStates=states,verifiedProductionFiles=files.Count,receiptSha256=Sha256(File.ReadAllBytes(receiptPath)),
            note="Reused the identified successful physical Ctrl run after verifying identical production files. No hardware taps or input injection occurred in this invocation."},Formatting.Indented));
        Console.WriteLine("Verified unchanged production files; reused physical Ctrl evidence from "+runId+". No new hardware input requested.");
        return true;
    }
    static void ObserveHardwareKey(object args)
    {
        var data=(Native.KBDLLHOOKSTRUCT)Field(args,"lParam");
        if((data.flags&0x10)!=0 || data.dwExtraInfo.ToUInt64()==19900620U)return;
        var key=(Keys)Field(args,"key");
        if(key==Keys.ControlKey)key=(data.flags&1)!=0?Keys.RControlKey:Keys.LControlKey;
        if(key!=Keys.LControlKey && key!=Keys.RControlKey)return;
        if((KeyboardEventType)Field(args,"Type")==KeyboardEventType.KeyDown)
            Volatile.Write(ref manualControl,(int)key);
        else Volatile.Write(ref manualControl,0);
    }
    static void ManualCases(WindowsFormsSynchronizationContext context)
    {
        var hook=Field(tracker,"_mouseKbdHook");
        var eventInfo=hook.GetType().GetEvent("KeyboardHookEvent");
        var handler=Delegate.CreateDelegate(eventInfo.EventHandlerType,
            typeof(WindowsCtrlPanelSmoke).GetMethod("ObserveHardwareKey",BindingFlags.NonPublic|BindingFlags.Static));
        Exception manualError=null;
        int completed=0;
        using(var prompt=new Form { Text="CrossGestures · Ctrl 实键测试",Size=new Size(540,210),StartPosition=FormStartPosition.CenterScreen })
        using(var label=new Label { Dock=DockStyle.Fill,Font=new Font("Microsoft YaHei",13),Padding=new Padding(20),Text="正在准备键盘测试…" }) {
            prompt.Controls.Add(label);prompt.Show();prompt.Activate();SetForegroundWindow(prompt.Handle);Pump();
            Action<Point> requested=point=>{
                int key=Volatile.Read(ref manualControl);
                context.Post(state=>{
                    try {
                        int index=completed;
                        Check(index<4,"Unexpected extra Ctrl request");
                        var expected=index<2?Keys.LControlKey:Keys.RControlKey;
                        Check(key==(int)expected,"Please use "+expected+" at step "+(index+1));
                        bool expectedVisible=(index%2)==0;
                        Check(panel.Visible==expectedVisible,"Physical Ctrl did not produce the expected open/close state");
                        manualStates.Add(new {step=index+1,key=expected.ToString(),panelVisible=panel.Visible,physical=true});
                        completed++;
                        label.Text=completed<4 ? "已通过 "+completed+" / 4 步\n\n"+(completed<2?"再单击一次左 Ctrl，关闭面板。":completed==2?"单击右 Ctrl，打开面板。":"再单击一次右 Ctrl，关闭面板。") : "4 / 4 通过：左右 Ctrl 均可打开、关闭面板。";
                    } catch(Exception e){manualError=e;}
                },null);
            };
            tracker.CtrlPanelRequested+=requested;
            eventInfo.AddEventHandler(hook,handler);
            try {
                Call(hook,"Install");Pump(250);
                label.Text="请依次单击左 Ctrl 两次，再单击右 Ctrl 两次。\n\n每次按下后松开；面板应依次打开、关闭。\n请不要同时按其它键，60 秒内完成。";
                var timer=Stopwatch.StartNew();
                while(completed<4 && manualError==null && !prompt.IsDisposed && timer.ElapsedMilliseconds<60000)Pump(20);
                if(manualError!=null)throw manualError;
                Check(completed==4,"Physical Ctrl test did not finish four taps before timeout/cancel");
                Check(!panel.Visible,"Physical Ctrl sequence left panel open");
                Pump(300);
            } finally {
                tracker.CtrlPanelRequested-=requested;
                eventInfo.RemoveEventHandler(hook,handler);
                Call(hook,"Uninstall");
            }
        }
    }
    [STAThread] static int Main(string[] args)
    {
        bool manual=args.Length==3 && args[2]=="--manual";
        bool boundaryOnly=args.Length==3 && args[2]=="--input-boundaries";
        if(args.Length!=2 && !manual && !boundaryOnly)return 2;
        output=Path.GetFullPath(args[1]);Directory.CreateDirectory(output);
        Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY",Path.Combine(output,"profile"));
        Environment.SetEnvironmentVariable("CROSSGESTURES_SKIP_AUTOSTART","1");
        try {
            if(manual&&ReuseHardwareEvidence(args[0]))return 0;
            SetProcessDPIAware(); Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            Control.CheckForIllegalCrossThreadCalls=true; Application.ThreadException+=(s,e)=>uiError=e.Exception;
            var app=Assembly.LoadFrom(Path.GetFullPath(args[0]));
            using(panel=(Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.QuickPanelForm"),new object[]{new Func<string>(()=>"frost")}))
            using(tracker=new Win32MousePathTracker2 { TriggerButton=GestureTriggerButton.None, MiddlePanelEnabled=false }) {
                var program=app.GetType("WGestures.App.Program");
                var context=new WindowsFormsSynchronizationContext();
                program.GetMethod("ConnectPanelDismissal",BindingFlags.Static|BindingFlags.NonPublic).Invoke(null,new object[]{tracker,panel,context});
                program.GetMethod("ConnectCtrlPanel",BindingFlags.Static|BindingFlags.NonPublic).Invoke(null,new object[]{tracker,panel,context});
                tracker.CtrlPanelRequested+=point=>requests++;
                if(manual)ManualCases(context);
                else if(boundaryOnly) InputBoundaryCases();
                else { InputBoundaryCases(); RecognitionCases(); BoundaryCases(); NativePassThroughCases(); StopBoundaryCase(); }
                Call(panel,"ClosePanel");Pump();
            }
            File.WriteAllText(Path.Combine(output,"result.json"),JsonConvert.SerializeObject(new {passed=true,checks,nativePanel=true,mode=manual?"manual-hardware":boundaryOnly?"input-boundaries":"automated",nativeHardwareCtrl=manual,states=manualStates,
                physicalRecognition=manual?"Real non-injected Ctrl hardware events":"worker-thread low-level hook fixtures (unhandled)",nativeInjectedPassThrough=!manual && !boundaryOnly,
                note=manual?"No input was injected during the four hardware Ctrl taps.":"Injected Ctrl is deliberately rejected; automatic positive recognition uses physical-event fixtures."},Formatting.Indented));
            Console.WriteLine("Ctrl panel checks passed: "+checks);return 0;
        } catch(Exception e) {
            File.WriteAllText(Path.Combine(output,"result.json"),JsonConvert.SerializeObject(new {passed=false,checks,error=e.ToString()},Formatting.Indented));
            Console.Error.WriteLine(e);return 1;
        } finally {
            if(!manual) {
                keybd_event((byte)Keys.LControlKey,0,2,UIntPtr.Zero);keybd_event((byte)Keys.RControlKey,0,3,UIntPtr.Zero);
                keybd_event((byte)Keys.A,0,2,UIntPtr.Zero);mouse_event(4,0,0,0,UIntPtr.Zero);
            }
        }
    }
}
