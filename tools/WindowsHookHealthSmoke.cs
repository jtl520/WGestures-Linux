// Deterministic lifecycle test: compile the production MouseHook.cs with these
// fake Win32 entry points. No physical input, desktop or hook is accessed.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using WGestures.Core.Impl.Windows;
using Native = WGestures.Common.OsSpecific.Windows.Native;

internal static class WindowsHookHealthSmoke
{
    private static int checks;
    private static void Check(bool value, string message)
    {
        checks++;
        if (!value) throw new Exception(message);
    }
    private static void Wait(MouseKeyboardHook hook)
    {
        Check(hook.WaitForInitialization(2000), "Initialization did not complete");
    }
    public static int Main()
    {
        Native.Reset();
        using (var hook = new MouseKeyboardHook())
        {
            int changes = 0;
            hook.StatusChanged += () => Interlocked.Increment(ref changes);
            hook.Install(); Wait(hook);
            Check(hook.Status.MouseInstalled && hook.Status.KeyboardInstalled, "Successful hooks not reported");
            Check(hook.Status.MouseError == null && hook.Status.KeyboardError == null, "Successful hooks have errors");
            hook.Uninstall();
            Check(!hook.Status.KeyboardInstalled && !hook.Status.MouseInstalled, "Stopped hooks retained installed status");
            Check(Native.Unhooked.Count == 2 && changes >= 2, "Cleanup/status update missing");
            hook.Install(); Wait(hook); hook.Uninstall();
            Check(Native.Unhooked.Count == 4, "Restart after stop failed");
        }
        Native.Reset(); Native.FailKeyboard = true;
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook);
            Check(hook.Status.MouseInstalled && !hook.Status.KeyboardInstalled, "Keyboard failure disabled mouse");
            Check(hook.Status.KeyboardError.Contains("键盘") && hook.Status.KeyboardError.Contains("23"), "Keyboard failure code/cause lost");
            Check(hook.Status.KeyboardError.Contains("重新启动") && hook.Status.KeyboardError.Contains("组织策略"), "Repair advice missing");
            hook.Uninstall();
            Check(Native.Unhooked.Count == 1, "Partial registration leaked mouse hook");
        }
        Native.Reset(); Native.FailMouse = true;
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook);
            Check(!hook.Status.MouseInstalled && hook.Status.KeyboardInstalled, "Mouse failure discarded keyboard");
            Check(hook.Status.MouseError.Contains("5") && hook.Status.KeyboardError == null, "Mouse last-error overwritten by keyboard install");
            hook.Uninstall();
            Check(Native.Unhooked.Count == 1, "Mouse failure leaked keyboard hook");
        }
        Native.Reset(); Native.FailMouse = Native.FailKeyboard = true;
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook); hook.Uninstall();
            Check(!hook.Status.MouseInstalled && !hook.Status.KeyboardInstalled, "Both failed hooks reported installed");
            Check(hook.Status.InitializationCompleted, "Failed initialization stayed pending");
            Check(hook.Status.MouseError.Contains("5") && hook.Status.KeyboardError.Contains("23"), "Distinct install errors lost");
        }
        Native.Reset(); Native.ThrowKeyboard = true;
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook);
            Check(hook.Status.MouseInstalled && hook.Status.KeyboardError.Contains("fixture exception"), "Exception killed working mouse");
            hook.Uninstall();
            Check(Native.Unhooked.Count == 1, "Exception leaked successful hook");
        }
        Native.Reset(); Native.FailFirstUnhook = true;
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook); hook.Uninstall();
            Check(Native.Unhooked.Count == 2, "First failed unhook short-circuited keyboard cleanup");
        }
        Native.Reset();
        using (var hook = new MouseKeyboardHook())
        {
            hook.Install(); Wait(hook);
            Native.FailKeyboard = true;
            Native.PostThreadMessage(Native.LastThread, 0x401, UIntPtr.Zero, IntPtr.Zero);
            Check(SpinWait.SpinUntil(() => hook.Status.KeyboardError != null, 2000), "Reinstall failure not reported");
            Check(hook.Status.MouseInstalled && !hook.Status.KeyboardInstalled, "Reinstall lost valid mouse");
            hook.Uninstall();
            Check(Native.Unhooked.Count == 3, "Reinstall cleanup leaked hook");
        }
        Native.Reset();
        using (var hook = new MouseKeyboardHook())
        {
            hook.GotMessage += message => false;
            hook.Install(); Wait(hook);
            Native.PostThreadMessage(Native.LastThread, 0x499, UIntPtr.Zero, IntPtr.Zero);
            Check(SpinWait.SpinUntil(() => !hook.Status.KeyboardInstalled, 2000), "Unexpected loop exit kept installed status");
            Check(hook.Status.KeyboardError.Contains("意外停止"), "Unexpected loop exit lost failure notice");
            hook.Uninstall();
            Check(Native.Unhooked.Count == 2, "Unexpected loop exit leaked a hook");
        }
        Native.Reset();
        using (var hook = new MouseKeyboardHook())
        {
            Native.PeekGate = new ManualResetEventSlim(false);
            hook.Install();
            Check(Native.PeekEntered.Wait(2000), "Hook did not enter queue creation");
            var stopped = new ManualResetEventSlim(false);
            Exception failure = null;
            var stop = new Thread(() => { try { hook.Uninstall(); } catch (Exception e) { failure = e; } finally { stopped.Set(); } });
            stop.Start();
            // Wait until Uninstall is blocked joining this deliberately delayed
            // startup thread, then let it finish creating its queue.
            Check(SpinWait.SpinUntil(() => (stop.ThreadState & ThreadState.WaitSleepJoin) != 0, 2000), "Stop did not wait for startup");
            Native.PeekGate.Set();
            Check(stopped.Wait(2000) && failure == null, "Immediate stop raced startup");
            Check(Native.InstallCalls == 0 && Native.Unhooked.Count == 0, "Stopped startup still installed hooks");
        }
        Check(!Native.PostBeforeQueue, "Posted to a thread without a message queue");
        Console.WriteLine("Windows hook lifecycle: " + checks + " checks passed (fake Win32; no physical input)");
        return 0;
    }
}

namespace System.Windows.Forms { public enum Keys { None = 0 } }
namespace WGestures.Common { internal sealed class FixtureNamespace { } }
namespace Win32
{
    internal static class User32
    {
        internal enum WM { WM_USER = 0x400, WM_CLOSE = 0x10, WM_KEYDOWN = 0x100,
            WM_KEYUP = 0x101, WM_SYSKEYDOWN = 0x104, WM_SYSKEYUP = 0x105 }
    }
}
namespace WGestures.Common.OsSpecific.Windows
{
    internal static class Native
    {
        public delegate IntPtr LowLevelMouseHookProc(int code, IntPtr wParam, IntPtr lParam);
        public delegate IntPtr LowLevelKeyboardHookProc(int code, IntPtr wParam, IntPtr lParam);
        public struct MSG { public uint message; }
        public struct POINT { public int x, y; }
        public struct KBDLLHOOKSTRUCT { public uint vkCode, scanCode, flags, time; public UIntPtr dwExtraInfo; }
        internal static bool FailMouse, FailKeyboard, ThrowKeyboard, FailFirstUnhook, PostBeforeQueue;
        internal static int InstallCalls;
        internal static uint LastThread;
        internal static readonly List<IntPtr> Unhooked = new List<IntPtr>();
        internal static ManualResetEventSlim PeekGate, PeekEntered;
        private static readonly ConcurrentDictionary<uint, BlockingCollection<MSG>> queues = new ConcurrentDictionary<uint, BlockingCollection<MSG>>();
        internal static void Reset()
        {
            FailMouse = FailKeyboard = ThrowKeyboard = FailFirstUnhook = PostBeforeQueue = false;
            InstallCalls = 0; Unhooked.Clear(); queues.Clear(); PeekGate = null;
            PeekEntered = new ManualResetEventSlim(false);
        }
        public static uint GetCurrentThreadId() { return (uint)Thread.CurrentThread.ManagedThreadId; }
        public static bool PeekMessage(out MSG message, IntPtr hwnd, uint min, uint max, uint flags)
        {
            PeekEntered.Set();
            if (PeekGate != null) PeekGate.Wait();
            LastThread = GetCurrentThreadId();
            queues.TryAdd(LastThread, new BlockingCollection<MSG>());
            message = new MSG(); return false;
        }
        public static int GetMessage(out MSG message, IntPtr hwnd, uint min, uint max)
        { message = queues[GetCurrentThreadId()].Take(); return 1; }
        public static bool PostThreadMessage(uint id, uint msg, UIntPtr wp, IntPtr lp)
        {
            BlockingCollection<MSG> queue;
            if (!queues.TryGetValue(id, out queue)) { PostBeforeQueue = true; return false; }
            queue.Add(new MSG { message = msg }); return true;
        }
        public static IntPtr SetMouseHook(LowLevelMouseHookProc callback, out int error)
        {
            Interlocked.Increment(ref InstallCalls);
            error = FailMouse ? 5 : 0;
            return FailMouse ? IntPtr.Zero : new IntPtr(1);
        }
        public static IntPtr SetKeyboardHook(LowLevelKeyboardHookProc callback, out int error)
        {
            Interlocked.Increment(ref InstallCalls);
            if (ThrowKeyboard) throw new InvalidOperationException("fixture exception");
            error = FailKeyboard ? 23 : 0;
            return FailKeyboard ? IntPtr.Zero : new IntPtr(2);
        }
        public static bool UnhookWindowsHookEx(IntPtr handle)
        {
            lock (Unhooked) { Unhooked.Add(handle); return !FailFirstUnhook || Unhooked.Count != 1; }
        }
        public static IntPtr CallNextHookEx(IntPtr hook, int code, IntPtr wp, IntPtr lp) { return IntPtr.Zero; }
        public static bool GetCursorPos(out POINT point) { point = new POINT(); return true; }
    }
}
